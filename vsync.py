"""KickFrame Noob — the screen's refresh moments on Windows.

A small thread waits for each refresh of the monitor (its vertical blank) and reports it, so playback
can pick each next frame exactly once per refresh. Windows' own vblank wait (D3DKMTWaitForVerticalBlankEvent,
what web browsers use) first; if that's not there, the desktop compositor's next update (DwmFlush).
The moment a picture finishes drawing is no good for this on Windows: the compositor queues pictures,
so those moments come in irregular bunches."""
import ctypes
import os
import sys
import threading
import time


def monitor_device(hwnd):
    """The Windows device name (like \\\\.\\DISPLAY1) of the monitor a window is on, or None."""
    try:
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
        mon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFOEXW(); mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if mon and user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return mi.szDevice
    except Exception:
        pass
    return None


def compositor_clock():
    """Windows: a function giving (seconds since the compositor's last refresh, its refresh interval in seconds,
    when in each refresh it composes (s after the refresh, or None)), or None. The compositor (DWM) puts every window on screen in step with the *main* monitor; with the window on
    another monitor, that monitor's refreshes come at other moments, and drawing timed to them can be caught
    half done (a tear at a fixed height, e.g. the middle)."""
    if sys.platform != "win32" or os.environ.get("KFN_DWM_CLOCK") == "0":
        return None
    try:
        U32, U64 = ctypes.c_uint32, ctypes.c_uint64

        class RATIO(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("num", U32), ("den", U32)]

        class TIMING(ctypes.Structure):  # DWM_TIMING_INFO (dwmapi.h, 1-byte packing)
            _pack_ = 1
            _fields_ = [("cbSize", U32), ("rateRefresh", RATIO), ("qpcRefreshPeriod", U64), ("rateCompose", RATIO),
                        ("qpcVBlank", U64), ("cRefresh", U64), ("cDXRefresh", U32), ("qpcCompose", U64), ("cFrame", U64),
                        ("cDXPresent", U32), ("cRefreshFrame", U64), ("cFrameSubmitted", U64), ("cDXPresentSubmitted", U32),
                        ("cFrameConfirmed", U64), ("cDXPresentConfirmed", U32), ("cRefreshConfirmed", U64),
                        ("cDXRefreshConfirmed", U32), ("cFramesLate", U64), ("cFramesOutstanding", U32),
                        ("cFrameDisplayed", U64), ("qpcFrameDisplayed", U64), ("cRefreshFrameDisplayed", U64),
                        ("cFrameComplete", U64), ("qpcFrameComplete", U64), ("cFramePending", U64), ("qpcFramePending", U64),
                        ("cFramesDisplayed", U64), ("cFramesComplete", U64), ("cFramesPending", U64),
                        ("cFramesAvailable", U64), ("cFramesDropped", U64), ("cFramesMissed", U64),
                        ("cRefreshNextDisplayed", U64), ("cRefreshNextPresented", U64), ("cRefreshesDisplayed", U64),
                        ("cRefreshesPresented", U64), ("cRefreshStarted", U64), ("cPixelsReceived", U64),
                        ("cPixelsDrawn", U64), ("cBuffersEmpty", U64)]
        dwm, k32 = ctypes.WinDLL("dwmapi"), ctypes.WinDLL("kernel32")
        get = dwm.DwmGetCompositionTimingInfo
        get.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        freq, now = ctypes.c_int64(), ctypes.c_int64()
        k32.QueryPerformanceFrequency(ctypes.byref(freq))
        f = float(freq.value)
        info = TIMING()

        def clock():
            info.cbSize = ctypes.sizeof(TIMING)
            if get(None, ctypes.byref(info)) != 0 or not info.qpcRefreshPeriod or not info.qpcVBlank:
                return None
            k32.QueryPerformanceCounter(ctypes.byref(now))
            period = info.qpcRefreshPeriod / f
            if not 0.002 < period < 0.05:
                return None
            # when, in each refresh, the compositor takes its copy of the windows (None if it won't say)
            compose = ((info.qpcCompose - info.qpcVBlank) / f) % period if info.qpcCompose else None
            return ((now.value - info.qpcVBlank) / f) % period, period, compose
        return clock if clock() else None
    except Exception:
        return None


class VBlank:
    def __init__(self, on_tick, device=None):
        """on_tick(t): called from the thread at each refresh, t = time.perf_counter() just after it."""
        self.on_tick, self.how, self.active, self.ok = on_tick, None, False, False
        # How long after each refresh the window draws: Windows' compositor takes its copy of every window just
        # after the refresh, and a window drawn at that same moment can be caught half done (tearing).
        # 6 ms at 60 Hz; a third of the refresh on faster screens (120 Hz: ~3 ms), so there's still time to draw.
        # (--phase N or KFN_PHASE_MS=N: always N ms after the refresh, for trying by hand)
        arg = next((sys.argv[i + 1] for i, x in enumerate(sys.argv[:-1]) if x == "--phase"), None)
        self.phase_max = float(arg or os.environ.get("KFN_PHASE_MS", "6")) / 1000
        self.phase = self.phase_max
        self.period = None  # the refresh interval, measured
        self.dwm = compositor_clock()  # the compositor's refresh moments (Windows), to draw in step with them
        self.dwm_offset = None  # how long after the compositor's refresh this monitor's refreshes come (ms, smoothed)
        self.compose = None  # when in each refresh the compositor takes its copy of the windows (s after it, smoothed)
        self.fixed_phase = bool(arg) or "KFN_PHASE_MS" in os.environ  # set by hand: always that long after the refresh
        if os.environ.get("KFN_FAKE_VBLANK"):  # for tests without Windows: a steady 60 Hz
            self.how, period = "pretend 60 Hz", 1 / 60
            self.wait = lambda: (time.sleep(max(0.0, period - (time.perf_counter() % period))), True)[1]
        else:
            self.wait = self.open(device) if sys.platform == "win32" else None
        if self.wait:
            self.ok = True
            self.thread = threading.Thread(target=self.run, daemon=True, name="vblank"); self.thread.start()

    def open(self, device):
        from ctypes import wintypes
        try:
            gdi32, user32 = ctypes.WinDLL("gdi32"), ctypes.WinDLL("user32")

            class LUID(ctypes.Structure):
                _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

            class OPEN(ctypes.Structure):
                _fields_ = [("hDc", wintypes.HDC), ("hAdapter", ctypes.c_uint), ("AdapterLuid", LUID), ("VidPnSourceId", ctypes.c_uint)]

            class WAIT(ctypes.Structure):
                _fields_ = [("hAdapter", ctypes.c_uint), ("hDevice", ctypes.c_uint), ("VidPnSourceId", ctypes.c_uint)]
            gdi32.CreateDCW.restype = wintypes.HDC
            gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
            user32.GetDC.restype = wintypes.HDC
            user32.GetDC.argtypes = [wintypes.HWND]
            hdc = gdi32.CreateDCW(device, None, None, None) if device else None
            if not hdc:
                device = None
                hdc = user32.GetDC(None)
            o = OPEN(); o.hDc = hdc
            if gdi32.D3DKMTOpenAdapterFromHdc(ctypes.byref(o)) != 0:
                raise OSError("D3DKMTOpenAdapterFromHdc failed")
            w = WAIT(); w.hAdapter, w.hDevice, w.VidPnSourceId = o.hAdapter, 0, o.VidPnSourceId
            fn = gdi32.D3DKMTWaitForVerticalBlankEvent
            fn.argtypes = [ctypes.c_void_p]
            self.how = f"vblank wait ({device or 'main display'})"
            return lambda: fn(ctypes.byref(w)) == 0
        except Exception as e:
            print("vsync: no vblank wait:", e, flush=True)
        try:
            f = ctypes.WinDLL("dwmapi").DwmFlush
            self.how = "compositor flush"
            return lambda: f() == 0
        except Exception as e:
            print("vsync: no compositor flush either:", e, flush=True)
        return None

    def run(self):
        if sys.platform == "win32":  # first in line for Python's lock when a refresh comes
            try:
                k = ctypes.windll.kernel32
                k.SetThreadPriority(k.GetCurrentThread(), 2)  # THREAD_PRIORITY_HIGHEST
            except Exception:
                pass
        last, quick, fails = time.perf_counter(), 0, 0
        while self.ok:
            good = self.wait()
            t = time.perf_counter()
            if not good:
                fails += 1
                if fails > 30:
                    print("vsync: the refresh wait keeps failing; playback uses its own timer", flush=True)
                    self.ok = False; return
                time.sleep(0.016); continue
            fails = 0
            quick = quick + 1 if t - last < 0.002 else 0  # returned at once: it isn't waiting for anything
            d = t - last
            if 0.002 < d < 0.05:
                self.period = d if self.period is None else self.period * 0.95 + d * 0.05
                self.phase = min(self.phase_max, self.period * 0.36)
            last = t
            if quick > 30:
                print(f"vsync: {self.how} doesn't wait for the screen here; playback uses its own timer", flush=True)
                self.ok = False; return
            if self.active:
                delay = self.phase
                if self.dwm:
                    # Draw a fixed time after the *compositor's* refresh (when it has taken its picture of every window),
                    # however far this monitor's refresh is from it: the same as before on the main monitor, shifted
                    # on another one. Never so late that this monitor's next refresh would be missed.
                    c = self.dwm()
                    if c:
                        since, cperiod, compose = c
                        self.dwm_offset = since if self.dwm_offset is None else self.dwm_offset * 0.9 + since * 0.1
                        target = min(self.phase_max, cperiod * 0.36)
                        if compose is not None:
                            # follow the moment it copies the windows around the circle of the refresh (smoothed)
                            if self.compose is None:
                                self.compose = compose
                            else:
                                d = (compose - self.compose + cperiod / 2) % cperiod - cperiod / 2
                                self.compose = (self.compose + 0.1 * d) % cperiod
                            if not self.fixed_phase:
                                # draw just after the compositor has copied the windows: the most time before its next copy,
                                # wherever in the refresh it does it (newer Windows copies late, to cut lag, which caught
                                # drawing done 6 ms after the refresh half finished: a tear)
                                target = (self.compose + 0.0015) % cperiod
                        delay = min((target - since) % cperiod, (self.period or cperiod) - 0.002)
                        self.phase = self.phase * 0.9 + delay * 0.1  # (for the playback report)
                if delay > 0:  # draw a little after the refresh, once the compositor has taken its picture
                    time.sleep(delay)
                self.on_tick(t)

    def stop(self, wait=0.2):
        """Stop the thread, and wait (up to `wait` s) for it to finish its refresh: the app is closing."""
        self.ok = False
        t = getattr(self, "thread", None)
        if t is not None and t is not threading.current_thread():
            t.join(wait)

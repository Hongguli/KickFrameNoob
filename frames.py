"""KickFrame Noob — the frame engine: reads any frame of any video exactly, and keeps
decoded frames in a RAM cache so stepping, scrubbing and playback come from memory.

One reader thread per video. The window asks for frames (`want`); a reader decodes
straight to them (seeking only when it must), keeps everything it decoded on the way,
and while playing also reads ahead of the playhead."""
import os
import sys
import threading
import time
from collections import OrderedDict
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from PySide6.QtGui import QImage


def probe(path):
    """What a video is: frame rate, frame count, size, sound. Raises if it can't be read."""
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        rate = v.average_rate or v.guessed_rate or Fraction(24)
        fps = snap_fps(float(rate))
        if fps not in COMMON_FPS and v.guessed_rate:  # an average a little off (old files): the declared rate, if standard
            g = snap_fps(float(v.guessed_rate))
            if g in COMMON_FPS and abs(g - float(rate)) < 0.02 * g:
                fps = g
        dur = float(v.duration * v.time_base) if v.duration else (c.duration / 1e6 if c.duration else 0)
        frames = v.frames or round(dur * fps)
        # Do the frames' timestamps go up one by one? Old Xvid / DivX files with B-frames come out of the decoder
        # in the right order but with their timestamps mixed up (0, 4, 5, 3, 7, ...): those are counted instead.
        pts, ok, lead = [], True, 0
        try:
            v.thread_type = "AUTO"; v.thread_count = decoder_threads(v)
            for fr in c.decode(v):
                if not pts:  # the first picture's own time: in some AVIs it's stamped a frame after the start
                    t = frame_seconds(fr, v.time_base)
                    if t is not None:
                        k = round((t - float((v.start_time or 0) * v.time_base)) * fps)
                        lead = k if 0 < k <= 4 else 0
                pts.append(fr.pts)
                if len(pts) >= 16:
                    break
            ok = all(p is not None for p in pts) and all(b > a for a, b in zip(pts, pts[1:]))
        except Exception:
            pass
        # Non-square pixels (DVD / VOB: 720x480 shown as 16:9 or 4:3): the size is the size it's shown at, and frames
        # are stretched to it as they're read, so the picture, previews, timelines and Export all get the right shape
        cw, ch = v.codec_context.width, v.codec_context.height
        sar = v.codec_context.sample_aspect_ratio or v.sample_aspect_ratio
        sar = float(sar) if sar else 1.0
        if not 0.5 < sar < 2 or abs(sar - 1) < 0.01:
            sar = 1.0
        return {"path": str(Path(path).resolve()), "name": Path(path).name, "fps": fps, "frames": max(1, int(frames)),
                "duration": dur, "width": max(2, round(cw * sar / 2) * 2) if sar != 1 else cw, "height": ch, "sar": sar,
                "audio": bool(c.streams.audio), "codec": v.codec_context.name, "pts_ok": ok,
                "lead": lead}  # frames by which the first picture's timestamp is late: frame 0 is that picture


COMMON_FPS = [6, 8, 10, 12, 15, 23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60, 120]


def snap_fps(f):
    """The standard rate this is (24, 23.976, 29.97...): the closest one, if it's very close."""
    c = min(COMMON_FPS, key=lambda c: abs(f - c))
    return c if abs(f - c) < 0.0005 * c else round(f, 3)


def memory():
    """(free, total) RAM of this PC in bytes, or None if it can't tell. "Free" is what programs can
    still get without pushing others out to disk (Windows: available physical memory)."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")]
            m = MS(); m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.avail, m.total
            return None
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0]) * 1024
        return info["MemAvailable"], info["MemTotal"]
    except Exception:
        return None


def decoder_threads(stream):
    """How many threads one video's decoder gets: 2 up to 1080p, 4 above. More doesn't read faster (2 threads
    read 1200x502 at ~870 fps, all cores ~490), and a decoder spread over every core can hold up the screen
    for hundreds of ms while it opens, jumps or closes (measured: up to 600 ms with all cores, none with 2)."""
    cc = stream.codec_context
    return 4 if (cc.width or 0) * (cc.height or 0) > 1920 * 1088 else 2


def reader_threads(stream):
    """Threads for a frame reader's decoder: half the processor's cores (2 to 12). Jumping to a frame (letting go
    of a drag) waits for the decoder to go from the keyframe before it, and more threads get there faster: on a
    16-core PC, a 720p H.264 film took 199 ms per jump with 2 threads, 91 ms with 8, 67 ms with 16 (SpeedTest.bat;
    decoding on the graphics card took 333 ms, so the app doesn't). Half the cores leaves the rest for the screen and the sound
    (measured on 4 cores with 8 threads: the window's thread delayed 9 ms at worst)."""
    return max(decoder_threads(stream), min(12, (os.cpu_count() or 4) // 2))


def frame_seconds(frame, tb):
    """When a decoded frame is shown, in seconds: its timestamp in its own time unit (some files' decoders don't
    use the stream's), or the decoding time if it has none. None if it has neither."""
    p = frame.pts if frame.pts is not None else frame.dts
    if p is None:
        return None
    return float(p * (frame.time_base or tb))


def open_video(path):
    """Open a video for reading on the processor, with reader_threads threads: (container, stream, how)."""
    c = av.open(str(path))
    v = c.streams.video[0]
    v.thread_type = "AUTO"
    v.thread_count = reader_threads(v)
    return c, v, f"processor ({v.thread_count} threads)"


def background_priority():
    """Call from a worker thread (frame reader, preview maker): it gives way to the screen. Linux / Mac: a
    higher nice value, which the decoder's own threads, started from here, inherit. Not on Windows: there
    the decoder's threads would stay normal, and a lowered reader holding Python's lock could keep the
    screen waiting behind them; there the screen's thread is raised instead (screen_priority)."""
    try:
        if sys.platform == "win32":
            return
        else:
            import os
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 5)
    except Exception:
        pass


def screen_priority():
    """Call from the window's thread: it goes first, so a busy reader never makes it miss a screen refresh."""
    try:
        if sys.platform == "win32":
            import ctypes
            k = ctypes.windll.kernel32
            k.SetThreadPriority(k.GetCurrentThread(), 1)  # THREAD_PRIORITY_ABOVE_NORMAL
    except Exception:
        pass


class Cache:
    """Decoded frames in RAM, least recently used thrown out first, within a byte budget."""

    def __init__(self, budget):
        self.budget, self.used = budget, 0
        self.frames = OrderedDict()  # (source id, frame) -> QImage
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            img = self.frames.get(key)
            if img is not None:
                self.frames.move_to_end(key)
            return img

    def has(self, key):
        with self.lock:
            return key in self.frames

    def put(self, key, img, keep=()):
        """keep: keys not to throw out now (around the playhead)."""
        with self.lock:
            if key in self.frames:
                return
            self.frames[key] = img
            self.used += img.sizeInBytes()
            for k in list(self.frames):
                if self.used <= self.budget:
                    break
                if k in keep or k == key:
                    continue
                self.used -= self.frames.pop(k).sizeInBytes()

    def held(self, src_ids):
        """{source id: set of frame numbers in RAM}, for these sources, in one quick look."""
        out = {i: set() for i in src_ids}
        with self.lock:
            for sid, f in self.frames:
                if sid in out:
                    out[sid].add(f)
        return out

    def set_budget(self, budget):
        """A new limit; if it's lower than what's held, the least recently used frames go now."""
        with self.lock:
            self.budget = budget
            while self.used > budget and self.frames:
                self.used -= self.frames.pop(next(iter(self.frames))).sizeInBytes()

    def nearest(self, src, f, reach=48):
        """The closest cached frame of a video to f (to show while f is on its way)."""
        with self.lock:
            for d in range(reach + 1):
                for k in ((src, f - d), (src, f + d)):
                    img = self.frames.get(k)
                    if img is not None:
                        return img
        return None

    def drop_source(self, src):
        with self.lock:
            for k in [k for k in self.frames if k[0] == src]:
                self.used -= self.frames.pop(k).sizeInBytes()

    def count(self, src):
        with self.lock:
            return sum(1 for k in self.frames if k[0] == src)


LONG_GOP = {"h264", "hevc", "mpeg4", "mpeg2video", "mpeg1video", "vp8", "vp9", "av1", "vc1", "wmv3", "msmpeg4v3"}

EVENTS = []  # (when, how long, what): background happenings, for the playback report
# While playing: {"fps": frames per second of playback}. Readers then read at most 3x that fast once they are
# half a second ahead of what they were asked for, napping in between: a reader sprinting flat out kept taking
# Python's lock back, and the screen's threads waited for it (stutter at cuts). None when not playing.
PACE = {"fps": None}


class Stopped(Exception):
    """A reader was told to stop (the app is closing)."""


class Reader(threading.Thread):
    """Decodes one video. `want(f, ahead, extra)` asks for frame f now and the `ahead` frames
    after it (playback reads ahead), then the extra (frame, count) ranges, in that order. The
    newest call replaces the last."""

    def __init__(self, src_id, path, fps, frames, cache, on_frame, pts_ok=True, lead=0, size=None):
        super().__init__(daemon=True)
        self.size = size  # (w, h) to make frames: non-square pixels (DVD) or bigger than the monitor (see stored_size), else None
        self.lead = lead  # the first picture is stamped this many frames after the start: it's frame 0
        self.src, self.path, self.fps, self.frames = src_id, path, fps, frames
        self.pts_ok = pts_ok  # False: the file's timestamps are mixed up; frames are counted from each jump
        self.cache, self.on_frame = cache, on_frame
        self.cv = threading.Condition()
        self.target, self.reach, self.extra, self.stop_flag = None, 0, (), False
        self.pos = None  # index of the frame the decoder just produced (it continues from there cheaply)
        self.error = None
        self.start()

    def want(self, f, ahead=0, extra=()):
        with self.cv:
            self.target, self.reach = max(0, min(int(f), self.frames - 1)), ahead
            self.extra = tuple((max(0, min(int(a), self.frames - 1)), n) for a, n in extra)
            self.cv.notify()

    def close(self):
        with self.cv:
            self.stop_flag = True
            self.cv.notify()

    # ---- the thread
    def run(self):
        background_priority()
        t_open = time.perf_counter()
        try:
            self.c, self.v, self.how = open_video(self.path)
            self.tb = self.v.time_base
            self.t0 = self.v.start_time or 0
            self.t0s = float(self.t0 * self.tb)  # the stream's start, in seconds
            self.it = None
            cc = self.v.codec_context
            self.desc = (f"{cc.name}{' ' + cc.profile if getattr(cc, 'profile', None) else ''}, {cc.width}x{cc.height}, "
                         f"{cc.pix_fmt or '?'}, decoded on the {self.how}")
            EVENTS.append((t_open, time.perf_counter() - t_open, f"opened {Path(self.path).name}"))
        except Exception as e:  # unreadable file
            self.error = str(e)
            return
        while True:
            with self.cv:
                while not self.stop_flag and self.next_job() is None:
                    self.cv.wait(0.5)
                if self.stop_flag:
                    break
                f = self.next_job()
            try:
                self.decode_to(f)
            except Stopped:
                break
            except Exception as e:  # a damaged spot: give up on this wish, carry on
                self.error = str(e)
                self.it, self.pos = None, None
                with self.cv:
                    if self.target == f:
                        self.target = None
        self.c.close()
        if getattr(self, "_kc", None) is not None:
            self._kc.close()

    def next_job(self):
        """The first frame of the wishes (target .. target+reach, then the extra ranges) not in RAM yet."""
        if self.target is None:
            return None
        for a, n in ((self.target, self.reach), *self.extra):
            for f in range(a, min(self.frames, a + n + 1)):
                if not self.cache.has((self.src, f)):
                    return f
        return None

    def timed(self, it):
        """The decoder's frames, keeping the time spent waiting for them (for the playback report)."""
        while True:
            if self.stop_flag:  # the app is closing: stop mid-way (see Engine.close)
                raise Stopped()
            t_ = time.perf_counter()
            try:
                frame = next(it)
            except StopIteration:
                return
            finally:
                self.t_dec = getattr(self, "t_dec", 0.0) + time.perf_counter() - t_
            yield frame

    def times(self):
        """(jumps, jumping s, keyframe lookups s, decoding s, making pictures s) so far, for the report."""
        return (getattr(self, "n_seek", 0), getattr(self, "t_seek", 0.0), getattr(self, "t_key", 0.0),
                getattr(self, "t_dec", 0.0), getattr(self, "t_conv", 0.0))

    def key_before(self, f):
        """The number of the keyframe at or before frame f, from the file's index (a second, read-only opening of
        the file: a jump and one packet, nothing decoded), or None if it can't tell."""
        try:
            kc = getattr(self, "_kc", None)
            if kc is None:
                kc = self._kc = av.open(str(self.path))
            kv = kc.streams.video[0]
            kc.seek(int((f + self.lead) / self.fps / self.tb) + self.t0, stream=kv, backward=True, any_frame=False)
            for pkt in kc.demux(kv):
                ts = pkt.pts if pkt.pts is not None else pkt.dts
                if ts is None:
                    continue
                return int(round((float(ts * self.tb) - self.t0s) * self.fps)) - self.lead
        except Exception:
            pass
        return None

    def moved_on(self, f):
        """On the way to frame f (decoding the frames before it): is f still worth reaching? Not if the newest
        wish is elsewhere (the playhead moved on while you drag): then the reader heads there at once instead of
        finishing a spot you've left (up to a second's decoding). Carrying on is right only if the new wish comes
        just after f."""
        with self.cv:
            nj = self.next_job()
        if nj is None or nj == f or f < nj <= f + self.fps * 2:
            return False
        if getattr(self, "_skip", False):  # frames were being left out: start that jump afresh, so none are missing
            self.it, self.pos = None, None
        return True

    def index(self, frame):
        t = frame_seconds(frame, self.tb)
        if t is None:  # no time at all: one on from the last frame
            return self.pos + 1 if self.pos is not None else 0
        return int(round((t - self.t0s) * self.fps)) - self.lead

    def next_index(self, frame):
        """This frame's number: from its timestamp, or for files whose timestamps are mixed up, one on from the
        last frame (the first frame after a jump is the keyframe, whose timestamp is right)."""
        if self.pts_ok or self.pos is None:
            return self.index(frame)
        return self.pos + 1

    def decode_to(self, f):
        t_in, self._naps = time.perf_counter(), 0.0
        try:
            self.decode_to_(f)
        finally:  # for the playback report: frames read, and time spent reading (naps left out)
            self.busy = getattr(self, "busy", 0.0) + time.perf_counter() - t_in - self._naps

    def decode_to_(self, f):
        try:
            self.decode_to__(f)
        finally:
            self.skipping(False)

    def skipping(self, on):
        """Far from the frame wanted, the decoder may leave out the in-between frames no other frame is built from
        (most B-frames): getting from a keyframe to a frame deep in a long H.264 / MPEG-4 group goes about a third
        faster, so playing again after you let go of a drag starts sooner. Only where frames are numbered by their
        timestamps (when they're counted instead, every frame must come out)."""
        on = bool(on and self.pts_ok)
        if on != getattr(self, "_skip", False):
            try:
                self.v.codec_context.skip_frame = "NONREF" if on else "DEFAULT"
                self._skip = on
            except Exception:
                self._skip = False

    def decode_to__(self, f):
        # carry on from where the decoder is if f is just ahead; otherwise jump to the keyframe before f
        # "Just ahead" reaches as far as the longest keyframe gap seen in this video: a jump lands on the keyframe
        # before f, which in long-GOP H.264 (keyframes ~10 s apart) is usually behind where the decoder already is,
        # so jumping would throw away its progress (while you drag forward it started over at every mouse move).
        # Until two keyframes have been seen, long-GOP codecs are taken to have them up to 10 s apart. Further than
        # 2 s ahead, the file's index says where the keyframe before f is: jump there only if it's past the decoder.
        gap = getattr(self, "key_gap", 0) or (int(self.fps * 10) if self.v.codec_context.name in LONG_GOP else 0)
        reach = max(int(self.fps * 2), gap)
        opened = getattr(self, "_opened", False)  # just opened afresh at its first frame (see below): read on from there
        self._opened = False
        near = opened or (self.it is not None and self.pos is not None and self.pos < f <= self.pos + reach)
        if near and not opened and f - self.pos > self.fps * 2:
            t_ = time.perf_counter(); kf = self.key_before(f); self.t_key = getattr(self, "t_key", 0.0) + time.perf_counter() - t_
            near = kf is None or kf <= self.pos
        if not near:
            back = getattr(self, "_back", 0.0)  # seconds further back than f (see the overshoot check below)
            ts = int((f + self.lead) / self.fps / self.tb - back / self.tb) + self.t0
            self._landed = max(self.t0, ts) > self.t0  # False: jumped to the very start, nothing earlier to try
            t_ = time.perf_counter()
            self.c.seek(max(self.t0, ts), stream=self.v, backward=True, any_frame=False)
            self.t_seek = getattr(self, "t_seek", 0.0) + time.perf_counter() - t_
            self.n_seek = getattr(self, "n_seek", 0) + 1
            self.it, self.pos = self.c.decode(self.v), None
            self._last_key = None
            self._since_seek, self._seen = 0, []
            self._fresh = True  # the next frame is the first after this jump
        # only the frames from the one wanted on are worth converting (that's half the time on 4K): frames on the
        # way to it aren't wished for (or they'd be wanted first) — during playback they're ones the playhead
        # has already passed, so converting them would only make the reader fall further behind
        # (while you drag, only the frame itself: the two before it doubled the work per mouse move, and the reader fell behind)
        skip_before = f - 2 if PACE["fps"] else f
        keep = {(self.src, k) for k in range(f - 2, f + 3)}
        for frame in self.timed(self.it):
            k = self.next_index(frame)
            prev, self.pos = self.pos, k
            if getattr(self, "_fresh", False):
                self._fresh = False
                if k > f and self._landed and getattr(self, "_back", 0.0) < 64:
                    # The jump landed past f: files without an index (VOB / MPEG program streams) jump only roughly.
                    # Jump again further back (1, 2, 4 ... s) rather than show a later frame's picture for f.
                    self._back = max(1.0, getattr(self, "_back", 0.0) * 2)
                    self.it, self.pos = None, None
                    return self.decode_to__(f)
                if k > f and not self._landed and not getattr(self, "_reopened", False):
                    # even a jump to the very start landed late: open the file afresh, which reads from its first frame
                    self._reopened = True
                    self.c.close()
                    self.c = av.open(str(self.path)); self.v = self.c.streams.video[0]
                    self.v.thread_type = "AUTO"; self.v.thread_count = reader_threads(self.v)
                    self.it, self.pos = self.c.decode(self.v), None
                    self._fresh, self._opened = True, True
                    return self.decode_to__(f)
                self._back, self._reopened = 0.0, False
            # more than 40 frames short (frames already inside the decoder, at most ~20, still come out whole)
            self.skipping(k < f - 40)
            self.decoded = getattr(self, "decoded", 0) + 1  # for the report: every frame decoded, used or not
            self._since_seek = getattr(self, "_since_seek", 0) + 1
            if len(getattr(self, "_seen", [])) < 6:
                self._seen.append((frame.pts, frame.dts, str(frame.time_base), k))
            if self._since_seek > max(600, self.fps * 60) and k < f - self.fps * 60:
                # far past where the frame should have been, and the numbers still don't reach it: something about
                # this file's timing isn't understood. Stop (rather than decode the whole film) and say what was seen.
                if not getattr(self, "_told", False):
                    self._told = True
                    print(f"reader: {Path(self.path).name}: looking for frame {f}, decoded {self._since_seek} frames "
                          f"and got to {k}; stream time base {self.tb}, start {self.t0}, fps {self.fps}, timestamps in order "
                          f"{self.pts_ok}; first frames after the jump (pts, dts, time base, frame number): {self._seen}", flush=True)
                self.it, self.pos = None, None
                with self.cv:
                    if self.target == f:
                        self.target = None
                return
            if frame.key_frame:
                lk = getattr(self, "_last_key", None)
                if lk is not None and 0 < k - lk:
                    self.key_gap = max(getattr(self, "key_gap", 0), k - lk)
                self._last_key = k
            if k < skip_before or self.cache.has((self.src, k)):
                if k >= f:
                    break
                self._passed = getattr(self, "_passed", 0) + 1
                if self._passed % 4 == 0 and self.moved_on(f):
                    return
                continue
            t_ = time.perf_counter(); img = to_qimage(frame, self.size); self.t_conv = getattr(self, "t_conv", 0.0) + time.perf_counter() - t_
            # a frame number that never comes out (a gap in the timestamps): the picture before it stands in, so
            # nobody waits for it, and the reader doesn't jump back to look for it again and again
            lo = max(skip_before, prev + 1 if prev is not None else f)
            if 0 < k - lo <= max(4, self.fps):
                stand = self.cache.get((self.src, prev)) if prev is not None else None
                for g in range(lo, k):
                    if not self.cache.has((self.src, g)):
                        self.cache.put((self.src, g), stand if stand is not None else img, keep)
            self.cache.put((self.src, k), img, keep)
            self.made = getattr(self, "made", 0) + 1
            fps = PACE["fps"]
            if fps and self.target is not None and k > self.target:
                # never a sprint while playing: 6x the playback rate until half a second ahead, then 3x. Playing
                # starts with only a few frames ready, and building the rest flat out made screen refreshes late
                # for a moment just after starting (letting go of a drag)
                gap = 1 / (fps * (3 if k - self.target > fps * 0.5 else 6)) - (time.perf_counter() - getattr(self, "_last", 0))
                if gap > 0:
                    time.sleep(gap); self._naps += gap
                self._last = time.perf_counter()
            if k >= f:
                self.on_frame(self.src, k)
                break
            with self.cv:  # a newer wish elsewhere: drop this one
                nj = self.next_job()
                if nj is not None and nj != f and nj < k - 1:
                    return
        else:
            self.it, self.pos = None, None  # end of file
            if getattr(self, "_since_seek", 1) == 0 and getattr(self, "_landed", False) and getattr(self, "_back", 0.0) < 64:
                # nothing at all came out of the jump: it landed past the last frame (rough jumps, VOB): further back
                self._back = max(1.0, getattr(self, "_back", 0.0) * 2)
                return self.decode_to__(f)
            for k in range(f, self.frames):  # mark the missing tail as black so nobody waits for it
                if not self.cache.has((self.src, k)):
                    self.cache.put((self.src, k), black(*(self.size or (self.v.codec_context.width, self.v.codec_context.height))))
            self.on_frame(self.src, f)


def to_qimage(frame, size=None):
    """A decoded frame as a picture; size (w, h): made that size (non-square pixels, e.g. DVD; or shrunk to the
    monitor). Shrinking uses "area" scaling: the sharpest way down, and as fast as plain (a 4K frame to 2560x1440:
    5 ms, against 10 ms for turning it into a full-size picture)."""
    if size and (frame.width, frame.height) != tuple(size):
        shrink = size[0] <= frame.width and size[1] <= frame.height
        a = frame.reformat(width=size[0], height=size[1], format="rgb24", interpolation="AREA" if shrink else None).to_ndarray()
    else:
        a = frame.to_ndarray(format="rgb24")
    if not a.flags["C_CONTIGUOUS"]:  # odd widths (1918...) come with padding at each row's end
        a = np.ascontiguousarray(a)
    h, w, _ = a.shape
    img = QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()  # copy: own its pixels
    if img.isNull():  # Qt couldn't get the memory: it hands back an empty picture rather than failing
        raise MemoryError("no memory left for a frame")  # (the reader skips this frame and carries on)
    return img


def black(w, h):
    img = QImage(max(2, w), max(2, h), QImage.Format.Format_RGB888)
    img.fill(0)
    return img


class Engine:
    """All readers and the shared cache. Thread-safe to call from the window."""

    def __init__(self, budget=2 * 1024 ** 3, on_frame=lambda s, f: None, max_size=None):
        self.cache = Cache(budget)
        self.readers = {}
        self.on_frame = on_frame
        self.max_size = max_size  # (w, h): the biggest monitor in pixels; frames are never stored bigger (see stored_size)
        self.away = False  # files let go (see release): no reader opens one until you're back
        self.retired = []  # readers stopped but maybe still finishing a frame (joined on closing)

    def reader(self, src):
        r = self.readers.get(src["id"])
        if r is None and self.away:  # files let go: none opened until you're back
            return None
        if r is None:
            r = self.readers[src["id"]] = Reader(src["id"], src["path"], src["fps"], src["frames"], self.cache, self.on_frame,
                                                 src.get("pts_ok", True), src.get("lead", 0), self.stored_size(src))
        return r

    def stored_size(self, src):
        """The size this video's frames are kept in RAM at: its own size, or smaller to fit the biggest monitor
        (a 4K video on a 1440p screen is kept at 2560x1440: under half the memory and half the work per frame,
        and it looks the same, as the screen can't show more). Never made bigger. None: as decoded.
        Exports don't use these: ffmpeg reads the files."""
        w, h = src["width"], src["height"]  # the size it's shown at (non-square pixels already stretched)
        if self.max_size:
            k = min(1.0, self.max_size[0] / w, self.max_size[1] / h)
            if k < 1:
                return max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)
        return (w, h) if src.get("sar", 1) != 1 else None

    def release(self):
        """Close every video file, so other programs (version control) can replace them: each reader stops, which
        closes its file. The frames in RAM stay. Until `away` is cleared, frames come only from RAM."""
        self.away = True
        for r in self.readers.values():
            r.close()
        self.retired = [r for r in self.retired if r.is_alive()] + list(self.readers.values())
        self.readers = {}

    def frame(self, src, f, ahead=0, extra=()):
        """The frame if it's in RAM (and ask for it, and what's wished after it, if not)."""
        f = max(0, min(int(f), src["frames"] - 1))
        img = self.cache.get((src["id"], f))
        if self.away:  # files let go: what's in RAM only
            return img
        r = self.reader(src)
        if img is None or ahead or extra:
            r.want(f, ahead, extra)
        return img

    def nearest(self, src, f):
        return self.cache.nearest(src["id"], f)

    def quiet(self, keep=()):
        """Every reader whose video isn't in `keep` (source ids) drops its wishes: background filling
        for a place you've left mustn't take the CPU from the place you're at now."""
        for sid, r in list(self.readers.items()):
            if sid not in keep:
                with r.cv:
                    r.target, r.reach, r.extra = None, 0, ()

    def forget(self, src):
        r = self.readers.pop(src["id"], None)
        if r:
            r.close(); self.retired.append(r)
        self.cache.drop_source(src["id"])

    def close(self, wait=1.0):
        """Stop every reader, and wait (up to `wait` s in all) for them to finish: left running while the app shut
        down, a reader still decoding or making a picture could crash it on closing."""
        everyone = list(self.readers.values()) + self.retired
        for r in everyone:
            r.close()
        end = time.perf_counter() + wait
        for r in everyone:
            r.join(max(0.0, end - time.perf_counter()))


def speed_test(path, spots=8, say=print):
    """How fast this PC jumps to a frame in this video with more or fewer decoder threads (what letting go of a
    drag waits for). Jumps to the same spots each way."""
    import random
    info = probe(path)
    fps, lead = info["fps"], info.get("lead", 0)
    rnd = random.Random(1)
    n = info["frames"]
    targets = sorted(rnd.randrange(int(n * 0.1), int(n * 0.9)) for _ in range(spots))
    cores = os.cpu_count() or 4
    ways = [(f"processor, {t} threads", t) for t in (2, 4, 8, 16) if t <= max(2, cores)]
    say(f"speed test: {Path(path).name} — {info['codec']} {info['width']}x{info['height']}, {fps} fps; "
        f"{cores} processor cores; jumping to {spots} spots, each way")
    results = []
    for name, threads in ways:
        try:
            c = av.open(str(path)); v = c.streams.video[0]
            v.thread_type = "AUTO"; v.thread_count = threads
            tb, t0 = v.time_base, v.start_time or 0
            cc = v.codec_context
            times, decoded = [], 0
            for f in targets:
                t = time.perf_counter()
                c.seek(int((f + lead) / fps / tb) + t0, stream=v, backward=True, any_frame=False)
                skip, first = False, None
                for fr in c.decode(v):
                    decoded += 1
                    ts = frame_seconds(fr, tb)
                    k = int(round((ts - float(t0 * tb)) * fps)) - lead if ts is not None else f
                    if first is None:
                        first = k
                    want = f - k > 40 and f - first > 48
                    if want != skip:
                        try:
                            cc.skip_frame = "NONREF" if want else "DEFAULT"
                        except Exception:
                            pass
                        skip = want
                    if k >= f:
                        to_qimage(fr)
                        break
                try:
                    cc.skip_frame = "DEFAULT"
                except Exception:
                    pass
                times.append(time.perf_counter() - t)
            c.close()
            times.sort()
            avg = sum(times) / len(times)
            results.append((avg, name))
            say(f"  {name:28s} average {avg * 1000:5.0f} ms per jump, worst {times[-1] * 1000:5.0f} ms "
                f"({decoded / sum(times):4.0f} frames decoded per second)")
        except Exception as e:
            say(f"  {name}: failed ({e})")
    if results:
        say(f"  fastest: {min(results)[1]}")
    return results

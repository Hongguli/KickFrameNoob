"""KickFrame Noob — sound during playback.

A feeder thread decodes the sound of the timeline from the playhead on (each clip's own piece
of its file, silence for clips without sound), changes its tempo for clip speed and preview
speed without changing its pitch (atempo), and hands 48 kHz stereo to the sound card. While it
plays, the picture follows the sound's clock, so the two stay together."""
import os
import threading
import time
from collections import deque
from fractions import Fraction

import av
import numpy as np

RATE, CH = 48000, 2
BYTES = 2 * CH  # 16-bit stereo (the default; the sound card may want another format, see Player.pick_format)
LAYOUTS = {1: "mono", 2: "stereo", 4: "quad", 6: "5.1", 8: "7.1"}
SAMPLE = {"s16": (2, np.int16), "s32": (4, np.int32), "flt": (4, np.float32)}  # PyAV format: bytes, numpy type


def atempo_chain(speed):
    """atempo only goes 0.5x-2x per step: chain steps for anything beyond."""
    steps = []
    while speed < 0.5:
        steps.append(0.5); speed /= 0.5
    while speed > 2.0:
        steps.append(2.0); speed /= 2.0
    steps.append(speed)
    return steps


class Feeder(threading.Thread):
    """Makes the sound for `pieces` = [(path or None, start_seconds, seconds_on_timeline, speed)], at `tempo`
    (preview speed). Output: 16-bit stereo 48 kHz bytes, collected in `self.out` (a deque of bytes)."""

    AHEAD = 3.0  # seconds of sound to keep ready

    def __init__(self, pieces, tempo=1.0, rate=RATE, ch=CH, fmt="s16"):
        super().__init__(daemon=True)
        self.pieces, self.tempo = pieces, tempo
        self.rate, self.ch, self.fmt = rate, ch, fmt
        self.layout = LAYOUTS.get(ch, "stereo")
        self.bps = SAMPLE[fmt][0] * ch  # bytes per sample frame
        self.out, self.made = deque(), 0  # bytes made so far
        self.taken = 0                    # bytes handed to the sound card
        self.stop_flag = threading.Event()
        self.room = threading.Condition()
        self.ahead = self.AHEAD  # less while held: a quick half second, so the frame reader has the processor
        self.grow_from = None  # when held sound was let out (it then grows back to AHEAD gently)
        self.error = None

    def stop(self):
        self.stop_flag.set()
        with self.room:
            self.room.notify_all()

    def take(self, n):
        """Up to n bytes of sound, or b'' if none is ready."""
        chunks, got = [], 0
        while self.out and got < n:
            c = self.out.popleft()
            if got + len(c) > n:
                self.out.appendleft(c[n - got:]); c = c[:n - got]
            chunks.append(c); got += len(c)
        self.taken += got
        with self.room:
            self.room.notify_all()
        return b"".join(chunks)

    def put(self, data):
        if not data:
            return
        self.out.append(data); self.made += len(data)
        with self.room:  # don't run too far ahead of the sound card
            while not self.stop_flag.is_set() and self.made - self.taken > self.room_now() * self.rate * self.bps:
                self.room.wait(0.02 if self.grow_from else 0.1)

    def room_now(self):
        """Seconds of sound to keep ready now. Held: half a second. Once let out it grows to AHEAD by one second
        per second (sound made at ~2x real time, not flat out: decoding 2.5 s of sound at once just after playing
        started took the processor from the screen for a moment)."""
        if self.grow_from is None:
            return self.ahead
        return min(self.AHEAD, self.ahead + (time.perf_counter() - self.grow_from))

    def run(self):
        try:
            for path, start, seconds, speed in self.pieces:
                if self.stop_flag.is_set():
                    return
                want = int(round(seconds / self.tempo * self.rate))  # samples this piece must last, exactly
                got = self.piece(path, start, seconds * speed, speed * self.tempo, want) if path else 0
                if got < want and not self.stop_flag.is_set():  # no sound (or it ran short): silence
                    self.put(bytes((want - got) * self.bps))
        except Exception as e:
            self.error = str(e)
            print("sound feeder error:", repr(e), flush=True)

    def piece(self, path, start, src_seconds, tempo, want):
        """Decode src_seconds of a file's sound from `start`, at `tempo`; returns samples written (<= want)."""
        try:
            c = av.open(path)
        except Exception as e:
            print("sound: can't open", path, repr(e), flush=True)
            return 0
        with c:
            if not c.streams.audio:
                return 0
            a = c.streams.audio[0]
            if c.streams.video:  # `start` counts from the picture's first frame, which in some files (VOB / MPEG,
                vs = c.streams.video[0]  # some MP4s) isn't at time 0: the sound is lined up with it
                start += max(0.0, float((vs.start_time or 0) * vs.time_base))
            # jump by the file's main index (the picture's keyframes): in MKV files the sound often has no index of
            # its own, and jumping by it made FFmpeg read through the file to find the spot (up to 1.4 s, worse the
            # later in the film). This lands up to a keyframe gap early; sound_frames skips that part undecoded.
            if os.environ.get("KFN_SOUND_SEEK") == "stream":
                c.seek(max(0, int(start / a.time_base)), stream=a, backward=True, any_frame=False)
            else:
                # files without an index (VOB / MPEG program streams) jump only roughly and can land past `start`
                # (the sound would then start late, out of step): jump again further back until it lands before it
                back = 0.2
                while True:
                    c.seek(max(0, int((start - back) * 1_000_000)), backward=True, any_frame=False)
                    t = next((float(p.pts * a.time_base) for p in c.demux(a) if p.pts is not None), None)
                    if (t is None or t > start + 0.02) and back < 64 and start > back:
                        back *= 2
                        continue
                    break
                c.seek(max(0, int((start - back) * 1_000_000)), backward=True, any_frame=False)
            R, CHn, F, L = self.rate, self.ch, self.fmt, self.layout
            dtype = SAMPLE[F][1]
            rs = av.AudioResampler(format=F, layout=L, rate=R)
            graph = None
            if abs(tempo - 1) > 1e-6:
                graph = av.filter.Graph()
                src = graph.add_abuffer(format=F, sample_rate=R, layout=L, time_base=Fraction(1, R))
                last = src
                for t in atempo_chain(tempo):
                    node = graph.add("atempo", f"{t:.6f}"); last.link_to(node); last = node
                sink = graph.add("abuffersink"); last.link_to(sink); graph.configure()
            written, pts = 0, 0
            skip = None  # samples at the start before `start` (the seek lands a little earlier)

            def emit(frames_out):
                nonlocal written
                for fr in frames_out:
                    arr = fr.to_ndarray().reshape(-1, CHn) if fr.format.is_packed else fr.to_ndarray().T
                    arr = np.ascontiguousarray(arr.astype(dtype))
                    n = min(len(arr), want - written)
                    if n > 0:
                        self.put(arr[:n].tobytes()); written += n
                    if written >= want or self.stop_flag.is_set():
                        return True
                return False
            for frame in sound_frames(c, a, start - 0.5):
                if self.stop_flag.is_set():
                    return written
                t = float(frame.pts * a.time_base) if frame.pts is not None else start
                for r in rs.resample(frame):
                    if skip is None:
                        skip = max(0, int(round((start - t) * R)))
                    if skip:
                        cut = min(skip, r.samples)
                        skip -= cut
                        if cut == r.samples:
                            continue
                        arr = r.to_ndarray().reshape(-1, CHn)[cut:]
                        r = av.AudioFrame.from_ndarray(np.ascontiguousarray(arr.reshape(1, -1)), format=F, layout=L)
                        r.sample_rate = R
                    if graph is None:
                        if emit([r]):
                            return written
                    else:
                        r.pts, r.time_base = pts, Fraction(1, R); pts += r.samples
                        graph.push(r)
                        out = []
                        while True:
                            try:
                                out.append(graph.pull())
                            except (av.BlockingIOError, av.EOFError):
                                break
                        if emit(out):
                            return written
                if written >= want:
                    break
            return written


def sound_frames(c, a, skip_until=None):
    """The sound stream's decoded pieces, leaving out damaged packets (old AVIs often have one where you jump in,
    and one bad packet used to silence the whole play). Packets that end before skip_until (seconds) aren't
    decoded at all: a jump into an MKV can land at the picture's keyframe up to 10 s earlier, and decoding all
    that sound only to throw it away made the sound start up to 0.7 s late."""
    bad, tb = 0, a.time_base
    for pkt in c.demux(a):
        if skip_until is not None and pkt.pts is not None and tb is not None:
            if float((pkt.pts + (pkt.duration or 0)) * tb) < skip_until:
                continue
            skip_until = None  # from here on, every packet
        try:
            got = pkt.decode()
        except Exception as e:
            if isinstance(e, (KeyboardInterrupt, MemoryError)):
                raise
            bad += 1
            if bad > 200:  # not a damaged spot: this sound can't be read
                raise
            continue
        bad = 0
        yield from got


def pull_device(player):
    """For "pull" mode: the sound card reads from this when it wants more (some Windows set-ups don't hand
    back a device to push into). Short of sound it gets silence, which seconds() leaves out."""
    from PySide6.QtCore import QIODevice

    class Pull(QIODevice):
        def isSequential(self):
            return True

        def bytesAvailable(self):
            return (1 << 20) + super().bytesAvailable()

        def readData(self, maxlen):
            p = player
            n = int(maxlen) - int(maxlen) % p.bps
            if n <= 0 or not p.feeder:
                return b""
            if p.held:  # waiting for go(): silence, left out of the sound's clock
                k = min(n, int(p.fmt[1] * 0.01) * p.bps)
                p.gap += k // p.bps
                return bytes(k)
            data = p.feeder.take(n)
            if not data:  # not ready yet: a little silence keeps the card going
                k = min(n, int(p.fmt[1] * 0.01) * p.bps)
                p.gap += k // p.bps
                return bytes(k)
            return data

        def writeData(self, data):
            return -1
    d = Pull()
    d.open(QIODevice.OpenModeFlag.ReadOnly)
    return d


class Player:
    """Plays a Feeder's sound through the sound card (Qt), and tells the time it's at."""

    def __init__(self):
        self.sink = self.dev = self.feeder = None
        self.volume, self.muted = 0.8, False
        self.ok = None  # is there a sound card at all? (None: not tried yet)
        self.timer = None
        self.why = ""  # why there's no sound, if there isn't
        self.fmt = None  # (QAudioFormat, rate, channels, PyAV sample format) the card takes
        self.bps = BYTES
        self.mode = "push"  # or "pull", when pushing doesn't work on this computer
        self.gap = 0  # sample frames of silence given to the card while sound wasn't ready (pull mode)
        self.held = False  # sound card open and sound being made, but nothing let out yet (see start)
        self.base_us = 0  # the card's count when the sound was let out (push mode)

    def available(self):
        if self.ok is None:
            try:
                from PySide6.QtMultimedia import QMediaDevices
                self.ok = bool(QMediaDevices.audioOutputs())
                if not self.ok:
                    self.why = "no sound output found"
            except Exception as e:
                self.ok, self.why = False, f"Qt sound isn't available ({e})"
        return self.ok

    def formats(self, device):
        """Formats to try on this sound card, best first: the ones it says it takes (its own rate and
        channels first: Windows mixes at those; 16-bit or float), then exactly what it prefers."""
        from PySide6.QtMultimedia import QAudioFormat
        SF = QAudioFormat.SampleFormat
        pref = device.preferredFormat()
        prate, pch = pref.sampleRate() or RATE, pref.channelCount() or CH
        tries = []
        for rate in (prate, 48000, 44100):
            for ch in ((2, pch) if pch != 2 else (2,)):
                for sf, name in ((SF.Int16, "s16"), (SF.Float, "flt"), (SF.Int32, "s32")):
                    if (rate, ch, name) not in [(r, c, n) for _, r, c, n in tries] and ch in LAYOUTS:
                        f = QAudioFormat(); f.setSampleRate(rate); f.setChannelCount(ch); f.setSampleFormat(sf)
                        tries.append((f, rate, ch, name))
        ok = [t for t in tries if device.isFormatSupported(t[0])]
        names = {SF.Int16: "s16", SF.Float: "flt", SF.Int32: "s32"}
        if pref.sampleFormat() in names and pch in LAYOUTS:
            ok.append((pref, prate, pch, names[pref.sampleFormat()]))
        return ok + [t for t in tries if t not in ok]

    def start(self, pieces, tempo, held=False):
        """Start sound for these pieces; returns False if there's no sound card (the picture keeps its own clock).
        held: open the sound card and get the sound ready, but let none out until go() (playing waits for frames:
        the card wakes up and the sound is decoded meanwhile, instead of one after the other)."""
        self.stop()
        self.held, self.base_us = held, 0
        if not self.available():
            return False
        from PySide6.QtCore import QTimer
        from PySide6.QtMultimedia import QAudioSink, QMediaDevices
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            self.why = "no default sound output"; return False
        # the format that worked last time on this card first; the others are only looked up (slow on Windows:
        # every format asked about costs time, ~390 ms in all) if that one doesn't start
        first = [self.fmt[:4]] if self.fmt and self.fmt[4] == device.id() else []

        def candidates():
            yield from first
            for t in self.formats(device):
                if not first or t[1:] != first[0][1:]:
                    yield t
        fmts = candidates()
        t_start = time.perf_counter()
        # compared by name: newer Qt reports these as QtAudio.Error, which never equals the old QAudio.Error
        tried, good = [], ("NoError", "UnderrunError")  # underrun: nothing written yet, fine
        self.gap = 0
        for f, rate, ch, name in fmts:
            bps = SAMPLE[name][0] * ch
            for mode in ((self.mode, "pull" if self.mode == "push" else "push")):
                sink = QAudioSink(device, f)
                sink.setBufferSize(int(rate * bps * 0.2))  # ~200 ms in the card
                sink.setVolume(0 if self.muted else self.volume)
                self.fmt, self.bps = (f, rate, ch, name, device.id()), bps
                if mode == "push":
                    dev = sink.start()
                    ok = dev is not None and sink.error().name in good
                else:
                    self.feeder = Feeder(pieces, tempo, rate, ch, name); self.feeder.start()
                    t0 = time.time()
                    while not self.feeder.out and time.time() - t0 < 0.5 and self.feeder.is_alive():
                        time.sleep(0.005)  # a moment for the first sound, so it doesn't start with a gap
                    dev = pull_device(self)
                    sink.start(dev)
                    ok = sink.error().name in good and sink.state().name != "StoppedState"
                if ok:
                    break
                tried.append(f"{rate} Hz {ch} ch {name} {mode}: {sink.error().name}{'' if dev is not None else ', no device'}")
                sink.stop()
                if self.feeder:
                    self.feeder.stop(); self.feeder = None
            if ok:
                break
        else:
            self.why = "the sound card took none of: " + "; ".join(tried)
            print("sound:", device.description(), "—", self.why, flush=True)
            self.fmt = None
            return False
        try:
            import frames
            frames.EVENTS.append((t_start, time.perf_counter() - t_start, "sound started"))
        except Exception:
            pass
        if (rate, ch, name, mode) != getattr(self, "_said", None):
            self._said = (rate, ch, name, mode)
            print(f"sound: {device.description()} — {rate} Hz, {ch} ch, {name}, {mode} mode", flush=True)
        self.sink, self.why, self.mode = sink, "", mode
        if mode == "pull":
            self.dev = None; self.pulling = dev
            return True
        self.dev, self.pulling = dev, None
        self.feeder = Feeder(pieces, tempo, rate, ch, name)
        self.feeder.ahead = 0.5  # half a second first, then growing (also when not held: no sprint at the start)
        if not held:
            self.feeder.grow_from = time.perf_counter()
        self.feeder.start()
        self.timer = QTimer(); self.timer.setInterval(5); self.timer.timeout.connect(self.pump)
        if not held:
            self.timer.start(); self.pump()
        return True

    def go(self):
        """Let held sound out (see start)."""
        if not self.held:
            return
        self.held = False
        try:
            import frames
            frames.EVENTS.append((time.perf_counter(), 0.0, "frames ready, sound let out"))
        except Exception:
            pass
        if self.feeder:  # from half a second ready up to 3 s, gently (see Feeder.put)
            with self.feeder.room:
                self.feeder.grow_from = time.perf_counter(); self.feeder.room.notify_all()
        if self.timer and self.sink and self.dev:
            self.base_us = self.sink.processedUSecs()  # whatever the card counted while waiting isn't sound played
            self.timer.start(); self.pump()

    def pump(self):
        if not (self.sink and self.dev and self.feeder):
            return
        free = self.sink.bytesFree()
        if free > 0:
            data = self.feeder.take(free - free % self.bps)
            if data:
                self.dev.write(data)

    def seconds(self):
        """How far the sound has played since start (None if no sound is playing)."""
        if not self.sink:
            return None
        return max(0.0, (self.sink.processedUSecs() - self.base_us) / 1e6 - self.gap / self.fmt[1])

    def set_volume(self, v, muted):
        self.volume, self.muted = v, muted
        if self.sink:
            self.sink.setVolume(0 if muted else v)

    def close(self, wait=0.5):
        """Stop the sound and wait (up to `wait` s) for its maker to finish: the app is closing."""
        f = self.feeder
        self.stop()
        if f is not None:
            f.join(wait)

    def stop(self):
        if self.timer:
            self.timer.stop(); self.timer = None
        if self.feeder:
            self.feeder.stop(); self.feeder = None
        if self.sink:
            self.sink.stop(); self.sink = None
        self.held = False
        self.dev = None
        if getattr(self, "pulling", None) is not None:
            self.pulling.close(); self.pulling = None

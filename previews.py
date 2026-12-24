"""KickFrame Noob — preview frames: a small JPEG of every frame (640 px wide), kept in the cache
folder, so a fast scrub shows the right frame at once (softer) while the sharp one is decoded.
Long videos get theirs a minute at a time around where you work. The folder looks after
itself: anything unused for 30 days goes, and it stays under 2 GB, oldest first.

The files are plain JPEGs back to back, one file per video (or minute)."""
import hashlib
import os
import threading
import time
from pathlib import Path

import av

import frames
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage

WIDTH = 640
LIMIT = 2 * 1024 ** 3
DAYS = 30
IN_USE = 90      # seconds: a file used this recently is on screen and is never deleted
CHUNK_S = 60     # long videos: a minute at a time
PER_FRAME = 30 * 1024  # roughly what a preview takes on disk, to decide whole vs by the minute


class Previews:
    def __init__(self, cache_dir, on_ready=lambda src_id: None):
        self.dir = Path(cache_dir) / "scrub"
        self.on_ready = on_ready
        self.files = {}      # name -> list of (start, end) byte spans, one per frame
        self.building = {}   # name -> fraction done
        self.failed = set()
        self.want = []       # jobs, newest first
        self.cv = threading.Condition()
        self.held = threading.Event()  # set while the video plays: previews are for scrubbing, playback comes first
        self.decoded = {}    # (name, n) -> QImage, a few hundred recent ones
        self.lock = threading.Lock()
        self.touched = {}
        self.stopping = threading.Event()  # the app is closing: stop at the next frame (see stop)
        self.away = threading.Event()  # files let go (another program may replace them): nothing open, nothing made
        self.worker = threading.Thread(target=self.run, daemon=True); self.worker.start()
        threading.Thread(target=self.trim, daemon=True).start()

    def stop(self, wait=1.0):
        """The app is closing: stop making previews and wait (up to `wait` s) for the worker to finish its frame.
        Left running, it could be saving a picture with Qt while Qt shut down, and the app crashed on closing."""
        self.stopping.set(); self.held.clear()
        with self.cv:
            self.cv.notify_all()
        self.worker.join(wait)

    # ---- which file holds frame f of a video
    @staticmethod
    def key(src):
        p = Path(src["path"])
        st = p.stat()
        return hashlib.sha1(f"scrub|{p.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:16]

    def chunk(self, src):
        """0 = the whole video in one file, else frames per file (long videos)."""
        if src["frames"] * PER_FRAME <= LIMIT * 0.6:
            return 0
        return max(1, round(CHUNK_S * src["fps"]))

    def place(self, src, f):
        if "_pkey" not in src:
            try:
                src["_pkey"] = self.key(src)
            except OSError:
                src["_pkey"] = None
        k = src["_pkey"]
        if not k:
            return None, 0, 0
        c = self.chunk(src)
        if not c:
            return k, f, 0
        i = f // c
        return f"{k}_c{i}", f - i * c, i * c

    def forget(self, src):
        """Reload: throw away this video's previews (in memory and on disk), so they're made again from the file."""
        try:
            k = self.key(src)
        except OSError:
            return
        mine = lambda nm: nm == k or nm.startswith(k + "_c")
        with self.lock:
            for nm in [nm for nm in self.files if mine(nm)]:
                self.files.pop(nm, None)
            for key in [key for key in self.decoded if mine(key[0])]:
                self.decoded.pop(key, None)
        self.failed = {nm for nm in self.failed if not mine(nm)}
        for f in self.dir.glob(f"{k}*.mjpeg") if self.dir.is_dir() else ():
            if ".part." not in f.name and not any(mine(nm) for nm in self.building):
                try:
                    f.unlink()
                except OSError:
                    pass

    # ---- asking for a preview
    def get(self, src, f, ask=True):
        """The preview of frame f as a QImage, or None (and, if ask, get it made)."""
        name, n, start = self.place(src, f)
        if not name:
            return None
        spans = self.spans(name)
        if spans is None:
            if ask:
                self.request(src, name, start)
            return None
        with self.lock:
            img = self.decoded.get((name, n))
        if img is None:
            if not spans:
                return None
            a, b = spans[max(0, min(n, len(spans) - 1))]
            try:
                with open(self.dir / f"{name}.mjpeg", "rb") as fh:
                    fh.seek(a)
                    img = QImage.fromData(fh.read(b - a), "JPEG")
            except OSError:
                self.files.pop(name, None)  # cleared from the cache: it'll be made again
                return None
            with self.lock:
                self.decoded[(name, n)] = img
                if len(self.decoded) > 400:
                    self.decoded.pop(next(iter(self.decoded)))
        self.touch(name)
        return img

    def ready(self, src, f):
        name, _, _ = self.place(src, f)
        return bool(name) and self.spans(name) is not None

    def status(self, src):
        """For Details: 'ready', 'making 40%', 'by the minute — 3 of 40 ready', or ''."""
        try:
            name, _, _ = self.place(src, 0)
        except Exception:
            return ""
        if not name:
            return ""
        c = self.chunk(src)
        if not c:
            if name in self.building:
                return f"making… {round(self.building[name] * 100)}%"
            return "ready" if self.spans(name) is not None else ("couldn’t be made" if name in self.failed else "waiting")
        base = name.rsplit("_c", 1)[0]
        n = -(-src["frames"] // c)
        done = sum(1 for i in range(n) if self.spans(f"{base}_c{i}") is not None)
        making = [nm for nm in self.building if nm.startswith(base + "_c")]
        return f"by the minute — {done} of {n} ready" + (f" · making minute {int(making[0].rsplit('_c', 1)[1]) + 1}…" if making else "")

    def spans(self, name):
        """Byte spans of each frame's JPEG in a finished file, or None if there's no such file."""
        if name in self.files:
            return self.files[name]
        f = self.dir / f"{name}.mjpeg"
        if not f.is_file():
            return None
        try:
            data = f.read_bytes()
        except OSError:
            return None
        spans, at = [], 0
        while True:  # plain JPEGs back to back: each runs from FFD8 to FFD9
            a = data.find(b"\xff\xd8", at)
            if a < 0:
                break
            b = data.find(b"\xff\xd9", a + 2)
            if b < 0:
                break
            spans.append((a, b + 2)); at = b + 2
        self.files[name] = spans
        return spans

    def request(self, src, name, start):
        if name in self.building or name in self.failed:
            return
        with self.cv:
            self.want = [j for j in self.want if j[1] != name]
            self.want.insert(0, (src, name, start))
            del self.want[3:]  # only the newest few wishes: where you are now
            self.cv.notify()

    def touch(self, name):
        now = time.time()
        if now - self.touched.get(name, 0) > 30:
            self.touched[name] = now
            try:
                os.utime(self.dir / f"{name}.mjpeg")
            except OSError:
                pass

    def let_go(self, on):
        """Stop making previews and close the video being read (version control can then replace it), or go on.
        A preview cut short is made again when it's next wanted."""
        (self.away.set if on else self.away.clear)()
        with self.cv:
            self.cv.notify_all()

    def hold(self, on):
        """Pause making previews (during playback, so they don't take the CPU from it), or go on."""
        (self.held.set if on else self.held.clear)()

    # ---- making them (one file at a time, in the background)
    def run(self):
        frames.background_priority()
        while not self.stopping.is_set():
            with self.cv:
                while (not self.want or self.away.is_set()) and not self.stopping.is_set():
                    self.cv.wait()
                if self.stopping.is_set():
                    return
                src, name, start = self.want.pop(0)
            if self.spans(name) is not None:
                continue
            self.building[name] = 0.0
            try:
                self.make(src, name, start)
                if self.stopping.is_set():
                    return
                if self.spans(name) is None:  # cut short (files let go): wanted again later
                    continue
                self.on_ready(src["id"])
            except Exception:
                if self.stopping.is_set():
                    return
                self.failed.add(name)
            finally:
                self.building.pop(name, None)
            self.trim_now()

    def make(self, src, name, start):
        c = self.chunk(src)
        count = c if c else src["frames"]
        count = min(count, src["frames"] - start)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp, out = self.dir / f"{name}.part.mjpeg", self.dir / f"{name}.mjpeg"
        w = min(WIDTH, src["width"]) // 2 * 2
        h = max(2, round(src["height"] * w / src["width"]) // 2 * 2)
        spans, last = [], None
        with av.open(src["path"]) as cont, open(tmp, "wb") as fh:
            v = cont.streams.video[0]
            v.thread_type = "AUTO"
            v.thread_count = frames.decoder_threads(v)
            tb, t0, fps = v.time_base, v.start_time or 0, src["fps"]
            lead = src.get("lead", 0)  # the first picture is stamped this many frames late (some AVIs): it's frame 0
            if start:
                # files without an index (VOB / MPEG program streams) jump only roughly and can land past `start`:
                # then jump again further back (0.5, 1, 2 ... s before it) until the first frame comes before it
                back = 0.5
                while True:
                    cont.seek(max(t0, int((start + lead) / fps / tb - back / tb) + t0), stream=v, backward=True, any_frame=False)
                    first = next(cont.decode(v), None)
                    ts = frames.frame_seconds(first, tb) if first is not None else None
                    k0 = round((ts - float(t0 * tb)) * fps) - lead if ts is not None else None
                    if (k0 is None or k0 > start) and back < 64 and (start + lead) / fps > back:
                        back *= 2
                        continue
                    break
                cont.seek(max(t0, int((start + lead) / fps / tb - back / tb) + t0), stream=v, backward=True, any_frame=False)
            counted = None  # files whose timestamps are mixed up (old Xvid): frames counted from the first one
            for frame in cont.decode(v):
                if self.stopping.is_set() or self.away.is_set():
                    return  # (the half-made file is cleared at the next start)
                if src.get("pts_ok", True) or counted is None:
                    ts = frames.frame_seconds(frame, tb)
                    counted = int(round((ts - float(t0 * tb)) * fps)) - lead if ts is not None else (counted + 1 if counted is not None else 0)
                else:
                    counted += 1
                k = counted - start
                if k < 0:
                    continue
                if k >= count:
                    break
                img = frame.reformat(width=w, height=h, format="rgb24").to_ndarray()
                q = QImage(img.data, w, h, 3 * w, QImage.Format.Format_RGB888)
                ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.OpenModeFlag.WriteOnly)
                q.save(buf, "JPEG", 72); buf.close()
                jpg = bytes(ba)
                while len(spans) < k:  # a gap in the file: repeat the last picture so frame numbers stay right
                    spans.append(last or (0, 0))
                a = fh.tell(); fh.write(jpg); last = (a, a + len(jpg)); spans.append(last)
                self.building[name] = len(spans) / count
                time.sleep(0)  # give the window a turn
                while self.held.is_set() and not self.stopping.is_set() and not self.away.is_set():
                    time.sleep(0.05)
        if not spans:
            raise ValueError("no frames")
        os.replace(tmp, out)
        self.files[name] = spans

    # ---- the cache folder's rules 
    def trim_now(self):
        if not self.dir.is_dir():
            return
        now, keep = time.time(), []
        for f in self.dir.iterdir():
            if not f.is_file() or ".part." in f.name:
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            if now - st.st_mtime > DAYS * 86400:
                f.unlink(missing_ok=True); self.files.pop(f.stem, None)
            else:
                keep.append((st.st_mtime, st.st_size, f))
        total = sum(sz for _, sz, _ in keep)
        for mt, sz, f in sorted(keep):
            if total <= LIMIT:
                break
            if now - mt < IN_USE:
                continue
            f.unlink(missing_ok=True); self.files.pop(f.stem, None); total -= sz

    def trim(self):
        try:  # at start: clear half-made files from last time, then the usual rules
            for f in self.dir.glob("*.part.*"):
                f.unlink(missing_ok=True)
            self.trim_now()
        except OSError:
            pass

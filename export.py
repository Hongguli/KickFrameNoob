"""KickFrame Noob — exporting with ffmpeg: a timeline (or source) to one .mp4, or its sound
to .mp3 / .wav. Each piece is cut from its source, conformed to the timeline's size and
rate, and joined."""
import base64
import os
import shutil
import subprocess
import sys
import threading
import uuid
from collections import deque
from fractions import Fraction
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
CACHE_DIR = HERE / "cache"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # keep ffmpeg from flashing consoles


def find_tool(name):
    """ffmpeg / ffprobe: the copy shipped next to the app (ffmpeg folder) first, else the one on PATH."""
    own = HERE / "ffmpeg" / (name + (".exe" if os.name == "nt" else ""))
    return str(own) if own.is_file() else shutil.which(name)


FFMPEG = find_tool("ffmpeg")
JOBS = {}
_jobs_lock = threading.Lock()
NVENC = None  # None while checking
_script_flag = None
SOUND_CODECS = {"mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
                "wav": ["-c:a", "pcm_s16le"]}  # 16-bit, 48 kHz stereo


class Job:
    def __init__(self, kind, cmd, total_seconds, tmp, final):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.cmd, self.total = kind, cmd, max(total_seconds, 0.001)
        self.tmp, self.final = Path(tmp), Path(final)
        self.state, self.progress, self.error = "running", 0.0, ""
        self.proc = None
        self.log = deque(maxlen=25)
        self.cleanup = []
        self.fallback = None  # a second command to try if the first fails (graphics card -> CPU)
        self.note = ""
        self.on_done = None

    def as_dict(self):
        return {"id": self.id, "kind": self.kind, "state": self.state, "note": self.note,
                "progress": round(self.progress, 4), "error": self.error, "out": str(self.final)}

    def run(self):
        try:
            self._run()
        except Exception as e:  # (never left "running" for good)
            if self.state == "running":
                self.state, self.error = "error", str(e) or type(e).__name__
        finally:
            for f in self.cleanup:
                Path(f).unlink(missing_ok=True)
            if self.on_done:
                self.on_done()

    def _run(self):
        try:
            self.proc = subprocess.Popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
            )
        except OSError as e:
            self.state, self.error = "error", str(e)
            return
        threading.Thread(target=self._read_err, daemon=True).start()
        for line in self.proc.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    us = int(line.split("=", 1)[1])
                    self.progress = min(0.999, us / 1e6 / self.total)
                except ValueError:
                    pass
        rc = self.proc.wait()
        if self.state == "cancelled":
            self.tmp.unlink(missing_ok=True)
            return
        if rc == 0 and self.tmp.is_file():
            try:
                os.replace(self.tmp, self.final)
            except OSError:  # (Windows won't replace a file another program has open: a player, Excel, PowerPoint)
                self.tmp.unlink(missing_ok=True)
                self.state = "error"
                self.error = f"Couldn't save {self.final.name}: it's open in another program. Close it there and export again."
                return
            self.progress, self.state = 1.0, "done"
        elif self.fallback:
            self.tmp.unlink(missing_ok=True)
            self.cmd, self.fallback = self.fallback, None
            if self.kind == "export":
                self.note = "The graphics card couldn't encode this, so the CPU did."
            self.log.clear()
            self.progress = 0.0
            self._run()
        else:
            self.tmp.unlink(missing_ok=True)
            self.state = "error"
            lines = [l for l in self.log if l.strip()]
            self.error = "\n".join(lines[-6:]) or f"ffmpeg exited with code {rc}"

    def _read_err(self):
        for line in self.proc.stderr:
            self.log.append(line.rstrip())

    def cancel(self):
        if self.state == "running" and self.proc:
            self.state = "cancelled"
            self.proc.terminate()


def start_job(job):
    with _jobs_lock:
        JOBS[job.id] = job
    threading.Thread(target=job.run, daemon=True).start()
    return job


def fps_rational(fps):
    """23.976 -> '24000/1001'; ffmpeg wants exact rates, not rounded decimals."""
    for nominal in (24, 30, 48, 60, 120):
        if abs(fps - nominal * 1000 / 1001) < 0.002:
            return f"{nominal * 1000}/1001"
    return str(Fraction(fps).limit_denominator(1001))


def atempo(speed):
    """Audio speed change as a chain of atempo steps (each must stay within 0.5-2)."""
    steps = []
    while speed < 0.5:
        steps.append(0.5)
        speed /= 0.5
    while speed > 2.0:
        steps.append(2.0)
        speed /= 2.0
    steps.append(speed)
    return ",".join(f"atempo={x:.6f}" for x in steps if abs(x - 1) > 1e-9)


def script_flag():
    """How this ffmpeg reads a filter graph from a file. ffmpeg 7+ uses
    -/filter_complex (and later drops -filter_complex_script); older ones only
    know -filter_complex_script. Version text is unreliable across builds, so
    try it once and remember."""
    global _script_flag
    if _script_flag is None:
        _script_flag = "-filter_complex_script"
        f = CACHE_DIR / "probe_graph.txt"
        try:
            f.write_text("nullsrc=s=16x16:d=0.04", encoding="utf-8")
            r = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-/filter_complex", str(f), "-f", "null", "-"],
                               capture_output=True, timeout=30, creationflags=NO_WINDOW)
            if r.returncode == 0:
                _script_flag = "-/filter_complex"
        except (OSError, TypeError, subprocess.SubprocessError):
            pass
    return _script_flag


def check_nvenc():
    global NVENC
    if not FFMPEG:
        NVENC = False
        return
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                            "-i", "color=black:s=256x256:r=24:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"],
                           capture_output=True, timeout=30, creationflags=NO_WINDOW)
        NVENC = r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        NVENC = False


def video_args(speed, crf, scrub, gpu):
    """Encoder settings. speed: fast | normal | small. scrub: a keyframe every
    6 frames and no B-frames, so any player can step back or jump to any frame
    almost instantly (it decodes at most 5 frames). A keyframe on every frame
    would be quicker still, but busy detail then shimmers from frame to frame."""
    keys = ["-g", "6", "-keyint_min", "6", "-bf", "0"] if scrub else []
    if gpu:
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(crf + 1),
                "-b:v", "0", "-profile:v", "high", "-pix_fmt", "yuv420p"] + keys
    preset = "slow" if speed == "small" else "veryfast"
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"] + keys


def audio_chain(i, s, dur, pace):
    """Segment i's sound, exactly dur seconds long; silence if it has none."""
    if s.get("audio"):
        return (f"[{i}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS,{atempo(pace) + ',' if pace != 1 else ''}"
                f"apad,atrim=end={dur:.6f},asetpts=PTS-STARTPTS[a{i}]")
    return (f"anullsrc=r=48000:cl=stereo,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"atrim=end={dur:.6f},asetpts=PTS-STARTPTS[a{i}]")


def write_graph(chains):
    script = CACHE_DIR / f"export_{uuid.uuid4().hex[:8]}.txt"  # long graphs overflow the Windows command line
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    script.write_text(";\n".join(chains), encoding="utf-8")
    return script


def export_sound(spec, fmt):
    """Just the sound of the timeline (or range), as one .mp3 or .wav."""
    out = Path(spec["out"])
    if out.suffix.lower() != "." + fmt:
        out = out.with_suffix("." + fmt)
    out.parent.mkdir(parents=True, exist_ok=True)
    fps = float(spec["fps"])
    segs = spec["segments"]
    if not segs:
        raise ValueError("Nothing to export")
    if not any(s.get("audio") for s in segs):
        raise ValueError("None of these clips have sound")
    cmd = [FFMPEG, "-y", "-hide_banner"]
    chains, total = [], 0.0
    for i, s in enumerate(segs):
        src = Path(s["path"])
        if not src.is_file():
            raise ValueError(f"Missing source: {src}")
        dur = int(s["frames"]) / fps
        total += dur
        pace = max(0.05, float(s.get("speed") or 1))
        cmd += ["-ss", f"{max(0.0, float(s['start'])):.6f}", "-t", f"{dur * pace + 0.05:.6f}", "-i", str(src)]
        chains.append(audio_chain(i, s, dur, pace))
    chains.append("".join(f"[a{i}]" for i in range(len(segs))) + f"concat=n={len(segs)}:v=0:a=1[a]")
    script = write_graph(chains)
    tmp = out.with_name(out.stem + ".part." + fmt)
    cmd += [script_flag(), str(script), "-map", "[a]", *SOUND_CODECS[fmt], "-progress", "pipe:1", "-nostats", str(tmp)]
    job = Job("export", cmd, total, tmp, out)
    job.cleanup.append(script)
    return start_job(job)


def export_job(spec):
    """Cut every segment out of its source, conform it to the timeline's size
    and rate, and join them into one H.264 .mp4 (or, with format "gif", an animated GIF: no sound, a 256-colour
    table made from the clip itself, looping forever)."""
    if spec.get("format") in SOUND_CODECS:
        return export_sound(spec, spec["format"])
    gif = spec.get("format") == "gif"
    ext = ".gif" if gif else ".mp4"
    out = Path(spec["out"])
    if out.suffix.lower() != ext:
        out = out.with_suffix(ext)
    out.parent.mkdir(parents=True, exist_ok=True)
    fps = float(spec["fps"])
    rate = fps_rational(fps)
    w = max(2, int(spec["width"]) // 2 * 2)
    h = max(2, int(spec["height"]) // 2 * 2)
    crf = int(spec.get("crf", 18))
    speed = spec.get("speed", "fast")
    scrub = bool(spec.get("scrub"))
    if speed == "fast" and NVENC is None:
        check_nvenc()
    gpu = speed == "fast" and bool(NVENC)
    want_audio = bool(spec.get("audio", True)) and not gif
    pix = "rgb24" if gif else "yuv420p"  # (GIF: full colour until the palette is made)
    segs = spec["segments"]
    if not segs:
        raise ValueError("Nothing to export")

    cmd = [FFMPEG, "-y", "-hide_banner"]
    chains, labels, total_frames = [], [], 0
    for i, s in enumerate(segs):
        src = Path(s["path"])
        if not src.is_file():
            raise ValueError(f"Missing source: {src}")
        n = int(s["frames"])
        total_frames += n
        dur = n / fps
        pace = max(0.05, float(s.get("speed") or 1))  # the clip's own speed: 0.5 = half speed
        cmd += ["-ss", f"{max(0.0, float(s['start'])):.6f}", "-t", f"{dur * pace + 2 / float(s['srcFps']) + 0.05:.6f}",
                "-i", str(src)]
        stretch = f"setpts=(PTS-STARTPTS)/{pace:.6f}" if pace != 1 else "setpts=PTS-STARTPTS"
        chains.append(
            f"[{i}:v:0]{stretch},{'hflip,' if s.get('flip') else ''}fps={rate},"
            + ("scale=trunc(iw*sar/2)*2:ih,setsar=1," if s.get("sar", 1) != 1 else "")  # non-square pixels (DVD): true shape
            + f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format={pix},"
            f"tpad=stop_mode=clone:stop={n},trim=end_frame={n},setpts=PTS-STARTPTS[v{i}]")
        if want_audio:
            chains.append(audio_chain(i, s, dur, pace))
            labels.append(f"[v{i}][a{i}]")
        else:
            labels.append(f"[v{i}]")
    a = 1 if want_audio else 0
    caps = spec.get("captions") or []
    chains.append(f"{''.join(labels)}concat=n={len(segs)}:v=1:a={a}[{'vc' if caps else 'v'}]" + ("[a]" if a else ""))
    cap_files = []
    for j, c in enumerate(caps):
        # each caption arrives as a picture the page drew (so it looks exactly like
        # the preview, in any installed font), shown from start to end seconds
        f = CACHE_DIR / f"caption_{uuid.uuid4().hex[:8]}.png"
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        f.write_bytes(base64.b64decode(c["png"]))
        cap_files.append(f)
        cmd += ["-i", str(f)]
        a0, a1 = float(c["start"]) - 1e-4, float(c["end"]) - 1e-4
        last = j == len(caps) - 1
        chains.append(f"[{'vc' if j == 0 else f'o{j}'}][{len(segs) + j}:v]overlay=x={int(c['x'])}:y={int(c['y'])}:"
                      f"enable='gte(t,{a0:.4f})*lt(t,{a1:.4f})'{f',format={pix}' if last else ''}"
                      f"[{'v' if last else f'o{j + 1}'}]")

    if gif:
        # one palette for the whole clip, from all of its colours (stats_mode=full: counting only what changes left a
        # still background or a held shot with no colours of its own, e.g. a blue shot came out grey), ordered
        # dithering (steady from frame to frame: no crawling noise), only the changed part of each frame stored
        # delay (1/100 s): write every frame with this delay whatever its content's rate (see Main.GIF_FPS)
        delay = spec.get("gif_delay")
        retime = f"settb=1/100,setpts=N*{int(delay)}," if delay else ""
        chains.append(f"[v]{retime}split[g1][g2];[g1]palettegen=max_colors=256:stats_mode=full[pal];"
                      "[g2][pal]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle[gif]")
        script = write_graph(chains)
        tmp = out.with_name(out.stem + ".part.gif")
        cmd += [script_flag(), str(script), "-map", "[gif]", "-an", "-loop", "0"]
        cmd += ["-r", f"100/{int(delay)}"] if delay else ["-r", rate]  # (the output's own clock: one step per frame)
        cmd += ["-f", "gif", "-progress", "pipe:1", "-nostats", str(tmp)]
        job = Job("export", cmd, total_frames * delay / 100 if delay else total_frames / fps, tmp, out)
        job.cleanup += [script, *cap_files]
        return start_job(job)
    script = write_graph(chains)
    tmp = out.with_name(out.stem + ".part.mp4")
    cmd += [script_flag(), str(script), "-map", "[v]"]
    cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if a else ["-an"]
    tail = ["-r", rate, "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(tmp)]
    job = Job("export", cmd + video_args(speed, crf, scrub, gpu) + tail, total_frames / fps, tmp, out)
    if gpu:  # if the graphics card trips up (driver, odd size), quietly redo it on the CPU
        job.fallback = cmd + video_args("normal", crf, scrub, False) + tail
    job.cleanup += [script, *cap_files]
    return start_job(job)


"""KickFrame Noob — Keyframe Pro 2 projects (.kpro2): open them, and save the edit for Keyframe Pro."""
import json
import os
import uuid
from pathlib import Path


def save_kpro2(path, data):
    """Write a KickFrame Noob project as a Keyframe Pro 2 project (.kpro2) — just the edit:
    sources, timelines, clip order and each clip's in / out. Keyframe Pro clips take their
    in / out from their source, so each differently-cut use of a video gets its own source
    entry. Clip speed, mirror and text are left out (Keyframe Pro has no place for them)."""
    p = Path(path)
    if p.suffix.lower() != ".kpro2":
        p = p.with_suffix(".kpro2")
    guid = lambda: "{" + str(uuid.uuid4()) + "}"
    fwd = lambda x: str(x).replace("\\", "/")  # Keyframe Pro writes paths with forward slashes
    by_id = {s["id"]: s for s in data.get("sources", [])}
    sources, made = [], {}

    def source_for(s, cin, cout):
        frames = s.get("frames") or 0
        cout = -1 if cout is None or (frames and cout >= frames - 1) else cout  # -1: to the end
        key = (s["id"], cin, cout)
        if key not in made:
            try:
                rel = fwd(os.path.relpath(s["path"], p.parent))
            except ValueError:  # another drive
                rel = fwd(s["path"])
            made[key] = guid()
            sources.append({"_id": made[key], "audio_delay": 0, "cut_in_frame": max(0, cin or 0), "cut_out_frame": cout,
                            "hold_annotations": False, "index": len(sources), "name": s.get("name") or Path(s["path"]).name,
                            "output_id": -1, "pan_interp_x": 0, "pan_interp_y": 0, "pan_zoom_enabled": False,
                            "path": fwd(s["path"]), "playback_frame": 0, "relative_path": rel, "zoom": 1})
        return made[key]

    timelines = []
    for ti, t in enumerate(data.get("timelines", [])):
        clips, total = [], 0
        for c in t.get("clips", []):
            s = by_id.get(c.get("src"))
            if not s:
                continue
            clips.append({"source_id": source_for(s, c.get("in", 0), c.get("out"))})
            total += max(1, int(c.get("out", 0)) - int(c.get("in", 0)) + 1)
        a = t.get("rIn") if t.get("rIn") is not None else 0
        b = t.get("rOut") if t.get("rOut") is not None else max(0, total - 1)
        tl = {"_id": guid(), "audio_override": "{00000000-0000-0000-0000-000000000000}", "hold_annotations": False,
                          "index": ti, "name": t.get("name") or f"Timeline {ti + 1}",
                          "output_id": 0 if t.get("id") == data.get("current") or (ti == 0 and not data.get("current")) else -1,
                          "pan_interp_x": 0, "pan_interp_y": 0, "pan_zoom_enabled": False, "playback_frame": 0,
                          "range_end_frame": b, "range_start_frame": a, "tracks": [{"clips": clips}],
                          "use_source_audio_delay": True, "use_source_in_outs": True, "zoom": 1}
        if ti == 0:  # like Keyframe Pro: only its first timeline carries the flag
            tl["is_default"] = True
        timelines.append(tl)
    for s in data.get("sources", []):  # videos that aren't on any timeline still come along
        if not any(k[0] == s["id"] for k in made):
            source_for(s, s.get("mIn") or 0, s.get("mOut"))
    k = {"_meta": {"format": "kpro2", "version": 1},
         "_project": {"image_seq_frame_rate": 24, "notes": "", "source_root_dir": "", "time_control_frame_offset": data.get("base", 1)},
         "folders": [[True, True, True]], "sources": sources, "timelines": timelines,
         "viewer": {"layout": 1}, "z_bookmarks": []}
    tmp = p.with_suffix(".kpro2.tmp")
    tmp.write_text(json.dumps(k, indent=4, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return str(p)


def from_kpro2(k):
    """A Keyframe Pro 2 project (.kpro2, JSON) as a KickFrame Noob one.

    Keyframe Pro frames count from 0, and an out of -1 means "to the end".
    Its timeline clips only name a source and use that source's in / out.
    The page fills in what needs the movie's length (out -1, timeline size).
    Pan / zoom, audio delay, bookmarks and extra tracks are left out."""
    sources, by_id = [], {}
    for i, s in enumerate(k.get("sources", [])):
        sid = "k%d" % i
        by_id[s.get("_id")] = s, sid
        path = s.get("path") or ""
        if os.name == "nt":  # it writes //nas/share/... ; Windows tools prefer backslashes
            path = path.replace("/", "\\")
        cin, cout = s.get("cut_in_frame", 0), s.get("cut_out_frame", -1)
        sources.append({"id": sid, "path": path, "name": s.get("name") or Path(path).name,
                        "rel": s.get("relative_path") or None,
                        "mIn": cin if cin > 0 else None, "mOut": cout if cout >= 0 else None})
    timelines, skipped = [], 0
    for ti, t in enumerate(k.get("timelines", [])):
        tracks = [tr for tr in t.get("tracks", []) if tr.get("clips")]
        skipped += max(0, len(tracks) - 1)
        use_io = t.get("use_source_in_outs", True)
        clips = []
        for ci, c in enumerate(tracks[0]["clips"] if tracks else []):
            if c.get("source_id") not in by_id:
                continue
            s, sid = by_id[c["source_id"]]
            cin, cout = (s.get("cut_in_frame", 0), s.get("cut_out_frame", -1)) if use_io else (0, -1)
            clips.append({"id": "k%dc%d" % (ti, ci), "src": sid, "in": max(0, cin), "out": cout})
        a, b = t.get("range_start_frame"), t.get("range_end_frame")
        timelines.append({"id": "k%d" % ti, "name": t.get("name") or "Timeline %d" % (ti + 1),
                          "fps": None, "width": None, "height": None,
                          "rIn": a if isinstance(a, int) and a >= 0 else None,
                          "rOut": b if isinstance(b, int) and b >= 0 else None,
                          "frame": t.get("playback_frame") or 0, "clips": clips})
    kts = k.get("timelines", [])  # open the one that was on screen in Keyframe Pro, else its default one
    current = next((t["id"] for t, kt in zip(timelines, kts) if kt.get("output_id") == 0), None) \
        or next((t["id"] for t, kt in zip(timelines, kts) if kt.get("is_default")), None)
    proj = k.get("_project") or {}
    return {"app": "KickFrameNoob", "version": 2, "base": proj.get("time_control_frame_offset", 1),
            "current": current, "sources": sources, "timelines": timelines,
            "imported": {"fps": proj.get("image_seq_frame_rate") or 24, "skippedTracks": skipped}}

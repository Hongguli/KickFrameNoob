# KickFrame Noob

A free review player and timeline editor for animators, for Windows: play your shots frame-exact,
cut them into timelines, add texts and drawings, and export MP4 or GIF. It runs in its own program
window (Qt), with frames read straight from your video files (PyAV, which is ffmpeg inside).
Projects are `.kfn` files; it can also open and save Keyframe Pro's `.kpro2`.

**Download:** [the latest release](https://github.com/Hongguli/KickFrameNoob/releases/latest) ▸
**KickFrameNoob-windows.zip** (steps below).

**How it works**

- **Decoded on the processor, with half its cores** — that jumps to a frame (letting go of a drag)
  quickly (16 cores: 91 ms per jump with 8 threads; the graphics card took 333 ms, so it isn't used).
  **SpeedTest.bat**: drag a video onto it to see how fast your PC jumps with 2 / 4 / 8 / 16 threads.
- **Frame-exact, any format** — every frame is decoded from the file itself; ProRes and the
  like play directly, no playable copies.
  DVD files (**.vob**) too: shown at their real shape (16:9 or 4:3, not squashed), and the rough jumps
  in those files are checked, so every frame and the sound land exactly.
- **RAM frame cache** — up to 8 GB of decoded frames (about 55 s of 1080p). Frames bigger than your
  biggest monitor are kept at the monitor's resolution (a 4K video on a 1440p screen: 2560 × 1440) — the screen can't
  show more, and it's under half the memory (a quarter on a 1080p screen) and less work per frame, so 4K plays smoother. Smaller videos stay
  as they are, and exports always use the full-resolution original. It only takes what your
  PC can spare: half of the free memory, always leaving 2 GB free for Windows and your other
  programs. It checks every 2 seconds, so when memory gets short (say a big Maya scene opens), it
  gives frames back at once, and it grows again when memory frees up. Whenever the playhead rests, it fills memory around it in the background — mostly
  ahead, some behind, plus the start of the next clip — and during playback it reads ahead and
  gets the next clip ready before each cut, like Keyframe Pro. A thin line over the strip shows
  which frames are in memory (they play and scrub instantly); the bottom right shows how much
  memory it holds. While a frame is on its way, the last picture stays up — never black.
- **Preview frames** — in the background it also makes a small preview of every frame (640 px,
  in the `cache` folder; long videos a minute at a time around where you work). A fast scrub
  over frames not in RAM shows the right frame's preview at once, and the sharp frame takes over
  when it's decoded. Details shows how far along they are. The folder looks after itself:
  anything unused for 30 days goes, and it stays under 2 GB, oldest first.
- **No tearing, even pacing** — on Windows a small thread waits for each refresh of your monitor;
  right after it, KickFrame Noob picks the next frame and draws it, so every frame is shown whole and
  evenly: one frame per refresh for 60 fps on a 60 Hz screen, an even 3-2-3-2 for 24 fps, following
  the sound's clock gently. The finished window goes on screen through **Direct3D 11** (Windows' modern
  display path, like a web browser), which doesn't tear; `--no-d3d` uses the old Windows drawing, which tore
  on some PCs, and `--gl` draws with OpenGL, which doesn't tear but was less smooth at cuts.
- **Playback report** — each time you stop playing, `cache\log.txt` gets a line saying whether it was
  smooth, or which frames weren't in RAM in time and which screen refreshes came late (and whether
  that was just after a cut), plus anything slow on the window's thread. If the window stops answering
  for over 60 ms while playing, what every thread was doing goes into the log too (up to 5 times per
  play). Handy when playback isn't smooth. While playing it reads 2 s ahead on
  PCs with 8+ CPU cores (1 s on smaller ones), and has the next clip's first 3 s (2 s) loaded before
  each cut.
- **Real drag and drop** — drop videos (or folders) from Explorer, Double Commander or anything
  else onto the window or straight onto the timeline strip; **Ctrl+V** pastes copied files.

## The .exe (nothing to install)

1. Open the latest release: https://github.com/Hongguli/KickFrameNoob/releases/latest
2. Download **KickFrameNoob-windows.zip**.
3. Unzip it anywhere and double-click **KickFrameNoob.exe** in the KickFrameNoob folder.
4. The first time, Windows may say **"Windows protected your PC"** (the app isn't signed with a paid
   certificate). Click **More info ▸ Run anyway**. It only asks once.

ffmpeg comes packed next to it. A new one is built each time KickFrame Noob changes. If it ever won't start,
`cache\log.txt` next to the .exe says why.

## Run from the source instead

1. Install **Python** from [python.org](https://www.python.org/downloads/) (tick **"Add python.exe
   to PATH"**), and **ffmpeg** for exporting: `winget install --id Gyan.FFmpeg -e`.
2. Double-click **`KickFrameNoob.bat`**. The first time it installs what it needs (a few minutes).

## What's in

Sources and timelines · the timeline strip (click a clip to select it, drag to reorder, drag its
edges to trim, double-click to open its source (In / Out marked where the clip starts and ends, replacing that source's own marks); wheel (on the strip or the picture) to zoom, Shift+wheel to slide;
the zoom stays when you show another source or timeline, ⟷ or `\` fits the whole thing again) · play,
reverse, loop / ping-pong / once, preview speed · In / Out · Insert / Append to timeline ·
Split, Full length, Mirror, clip Speed · Details panel · undo / redo · save / open `.kfn` · export to MP4, MP3 or WAV.

**Export quality** (H.264 level, lower = better and bigger): Best 14, High 18, **Standard 22** (the default), Low 26.

**Quick export**: with In and Out set (on a source or a timeline), press **Quick export ▾** at the top and pick
**MP4** (or press **Ctrl+Shift+E**) or **GIF**. Pick the folder and name (it suggests e.g.
`Timeline 1 81-130.mp4` in the folder you used last), and just that part is exported with the usual settings, the
text included if it's shown:
- **MP4**: the timeline's resolution and frame rate, Standard quality, with sound.
- **GIF**: about 16 fps, timed for Excel and PowerPoint, 480 px wide (or less), looping forever, no sound, up to
  256 colours picked from the clip. Excel shows any frame of 5/100 s or less for 10/100 s, and holds a 6/100 s frame
  for 60 to 62.5 ms (it varies with how busy Windows is), so each frame is written as 6/100 s and holds 61.25 ms of
  the clip: within about 2% of real speed either way (browsers: about 2% fast). Made to drop into Excel or
  PowerPoint (Insert ▸ Pictures; Microsoft 365 / Office 2021 or newer play it). A few seconds is about 1 MB.
  Up to about a minute long (less for tall pictures): ffmpeg holds every frame in memory while it picks the colours.

Keys: Space, J / K / L, ← → (Shift = 10), ↑ ↓ 2 s back / forward, Page Up / Page Down cuts, Home / End,
I / O / U, E / Shift+E, Q / W, S, Delete, Ctrl+D, Alt+← →, M / Shift+M, P / Shift+P, Tab, \,
- / =, Ctrl+Z / Ctrl+Y, Ctrl+S / Ctrl+O / Ctrl+E.

**Sound** plays with the picture (forward play; not while scrubbing or playing backwards), and
the picture follows the sound's clock so they stay together. Clip speed and preview speed change
the tempo without changing the pitch. Mute and volume are at the right of the playback bar.

**Text captions**: press **Text** (playback bar, on timelines) to show the
four text rows (row 1 at the top). Press **1**, **2**, **3** or **4** to add a text on that row over the In–Out range
(no In–Out: 2 s at the playhead). You type straight away: **Enter** starts a new line; **Esc** when done (it also deselects the text), or click the picture or
the strip. Double-click a text to type in it again. A row's first text goes top-center (row 1), bottom-center (row 2), top-left (row 3) or bottom-left (row 4);
after that, new texts take the look of the last one you changed on that row. Where texts overlap on the picture,
row 1 is on top. (Older KickFrame Noob versions open these projects with rows 2–4 all on row 2.) Drag to move (up / down changes row), drag the ends to trim, Ctrl+click to pick several (Shift+click: every text between, as with clips),
S splits, Delete removes, Ctrl+D copies. Details has the text, row, position (left, center or right; top or bottom), font, text size, colour,
background and "Apply this look to the row", plus Clear row / Remove text past the end.
**Text for each clip** (right-click a text row) makes one text per clip on a row, as
long as the clip and saying its video's name, to edit (it asks before replacing texts already on that row).
A timeline's **frame rate** follows its fastest clip and its **resolution** its biggest clip (by picture area): add
a faster or bigger clip and it goes up, remove it and it comes down to the fastest / biggest left. Texts, In / Out and
the playhead keep their time; texts keep their size on the picture. Slower clips keep their speed; smaller or
differently shaped clips are fitted inside, with black bars where the shape differs. **Locks** (the padlocks in Details, beside
Resolution and Frame rate) keep them as they are; setting either by hand locks it, unlocking follows the clips again.
Texts **go with the clips they sit on**: remove, add or move clips (or trim them, or change their speed) and
the texts after them move along; a text on removed clips only is removed with them, one partly on them is cut. Export
burns them in ("Include captions").

**Annotations** (drawings on the picture): press **Annotate** (next to Text) to show the Annotation row, under the
text rows. Press **A** to add an annotation over the In–Out range (no In–Out: 2 s at the playhead); while it's picked,
Details has the drawing tools and you draw straight on the picture: **Pen**, **Marker** (see-through), **Arrow**,
**Line**, **Box**, **Circle** and **Eraser** (click or drag over a mark to remove it), 6 colours, 6 thicknesses, Undo last
mark and Clear drawing. The drawing shows on every frame the annotation covers. On the row they work like texts: drag
to move, drag the ends to trim, Ctrl / Shift+click to pick several, S splits, Delete removes, Ctrl+D / Ctrl+C / Ctrl+V,
and they go with the clips they sit on. Annotate off hides them (the row, the picture and Quick export); texts have
their own Text button. Export: "Include annotations".

**Sources list**: double-click a source to view it; a single click picks it and shows its details in Details. A
single click on a clip in the Timelines list shows that clip's details too (In / Out can be changed there), whichever
timeline is on screen. With several picked (videos, clips or texts), Details shows a summary: how many, how
long in all, and which. A click on the strip or the picture brings back what's on screen.

**As your video player**: set KickFrameNoob.exe as the app for video files, and a video you open from
Explorer shows straight away, side panes folded. Each start is a fresh, empty project.

**Several sources at once**: Ctrl+click or Shift+click sources to pick several, then drag them onto
the timeline strip, or onto a timeline in the Timelines list (onto its name: added at the end;
between its clips: put there).

**A/B compare**: pick two sources (Ctrl+click) and press **A/B** at the top (or just press A/B to pair
the source on screen with the next) to see two sources on the
same frame number — **Side by side** or **Wipe** (drag the white line). Press A/B again to go back.

**Opening projects from Explorer**: right-click a `.kfn` ▸ Open with ▸ Choose another app ▸ tick "Always use
this app" ▸ find **KickFrameNoob.exe**. Then double-clicking a `.kfn` opens that project, and `.kfn` files show
KickFrame Noob's icon (an amber "Kn" square). Dropping a `.kfn` onto the window opens it too. (`icon.ico` is drawn by
`make_icon.py`.)

**Keyframe Pro**: Project ▸ Open also opens `.kpro2` files (Ctrl+S then saves a `.kfn`; the
`.kpro2` is never changed). Project ▸ **Save as kpro2** writes the edit as a `.kpro2`:
every timeline, clip order and in / out (clip speed, mirror and text stay in KickFrame Noob only).

**Version control (Perforce, Git, SVN…)**: when you switch to another program, KickFrame Noob closes every
video file (once playback stops), so version control can update them; frames already in memory stay. Coming
back, any video that changed is read again (its new length, frames and previews, with a message saying which),
and one that was deleted shows as missing. To read videos again by hand, right-click them in Sources ▸ **Reload**. Clips keep their in / out (cut to the new end if it got shorter; use
**Full length** to take a longer version's new frames).

**Missing videos**: right-click a source ▸ **Relink** to find a moved file (or use the button in
Details). **Replace** (right-click a source that isn't missing) swaps in another file, keeping its clips.
Right-click ▸ **Remove**, or select videos in Sources and press **Delete**, takes them out
(with their clips, after asking if they're used; Ctrl+Z brings them back).

**Timelines list**: a click picks a timeline without showing it (while you look at a source, Insert /
Append add to the picked one, marked "← adds here"); a double-click shows it; right-click to rename.
Click the big arrow beside a timeline to show its clips. Click a clip of the timeline on screen to select
it (the playhead stays put), or double-click any clip to view its source with In / Out marked where the
clip starts and ends (replacing that source's own marks); drag clips
up or down to change the order.

**Copy clips between timelines**: select one or several (**Ctrl+click** adds or removes a clip, **Shift+click**
a run of them, on the strip or in the Timelines list), then right-click one of them ▸ **Copy**, or press
**Ctrl+C**. Then right-click a timeline ▸ **Paste at the end**, right-click a
clip ▸ **Paste after this clip**, or press **Ctrl+V** on the timeline on screen (it goes after the selected
clip, or the clip under the playhead). The clips keep their order, in / out, speed and mirror. Delete removes
all the selected clips.

**Texts** copy the same way: select them (Ctrl+click for several), right-click ▸ **Copy text** or **Ctrl+C**;
**Ctrl+V** (or right-click a text row or a timeline) pastes them at the playhead, keeping their gaps, rows and
look, timed and sized for the timeline they land in (another frame rate or resolution). It works between two
KickFrame Noob windows too (the Windows clipboard carries the clips with their videos' file paths): a video
the other window doesn't have yet is added to its Sources.

**Help**: press **?** (or the ? button, top right) for all the shortcuts.

## License

KickFrame Noob is free and open source under the [MIT license](LICENSE). The Windows download also
includes FFmpeg, Qt / PySide6, PyAV, NumPy and Python, each under its own license: see
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

KickFrame Noob is not affiliated with or endorsed by Keyframe Pro or its makers.

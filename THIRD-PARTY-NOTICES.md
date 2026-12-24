# Third-party software

KickFrame Noob's own code is under the MIT license (see `LICENSE`). The Windows download
(`KickFrameNoob-windows.zip`) also contains these programs and libraries, each under its own license.
They are included unchanged.

| Part | What it does here | License | Source |
|---|---|---|---|
| **FFmpeg** (`ffmpeg\ffmpeg.exe`, a build from gyan.dev) | Exporting MP4 / GIF / MP3 / WAV | GPL v3 (this build) | https://ffmpeg.org/download.html · build: https://www.gyan.dev/ffmpeg/builds/ |
| **Qt 6** and **PySide6** | The window, buttons, drawing | LGPL v3 | https://code.qt.io · https://pypi.org/project/PySide6/ |
| **PyAV** (with its own FFmpeg libraries) | Reading video frames and sound | BSD 3-Clause (PyAV), LGPL (its FFmpeg) | https://github.com/PyAV-Org/PyAV |
| **NumPy** | Number crunching for frames and sound | BSD 3-Clause | https://github.com/numpy/numpy |
| **Python** | Runs the app | PSF License | https://www.python.org |

The libraries are separate files in the app's folder (`_internal`, `ffmpeg`), so you can replace them
with your own builds. The full license texts come with each part (in the `ffmpeg` and `_internal`
folders of the download) and are on the sites above.

KickFrame Noob is not affiliated with or endorsed by Keyframe Pro or its makers. It can open and
save Keyframe Pro's `.kpro2` project files so you can move an edit between the two.

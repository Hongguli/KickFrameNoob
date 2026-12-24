"""KickFrame Noob — a native review player and timeline editor (Qt + PyAV).

Projects are .kfn files. Frames come straight from the video files through
the frame engine (frames.py), which keeps what it decodes in RAM, so stepping, scrubbing
over frames already seen and playback (it reads ahead) come from memory."""
import faulthandler
import gc
import json
import math
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QDrag, QFont, QIcon, QFontMetrics, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QTextLayout, QTextOption
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QGridLayout,
                               QFontComboBox, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSizePolicy, QSlider, QSpinBox, QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

import audio
import captions
import export
import frames
import kpro
import pacing
import vsync
import previews

APP = "KickFrame Noob"
FROZEN = getattr(sys, "frozen", False)
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
CACHE_DIR = HERE / "cache"
RES = Path(getattr(sys, "_MEIPASS", HERE))  # files packed with the app (as an .exe: in its _internal folder)
PROJECT_EXTS = {".kfn", ".kpro2"}
if not FROZEN and not CACHE_DIR.exists() and (HERE / "VerB" / "cache").is_dir():
    try:  # this used to live in KeyFrameNoob/VerB: bring its cache along (last session, preview frames)
        (HERE / "VerB" / "cache").rename(CACHE_DIR)
    except OSError:
        pass
# Seconds of frames read ahead while playing. Big PCs get a longer lead; on small ones a long lead is a sprint
# on every core that starves the screen. The next clip gets NEXT_LEAD loaded, starting NEXT_FROM seconds before
# its cut: more than LEAD, so after the cut its reader only keeps pace (KFN_LEAD=seconds overrides).
LEAD = float(os.environ.get("KFN_LEAD") or (2.0 if (os.cpu_count() or 4) >= 8 else 1.0))
NEXT_LEAD, NEXT_FROM = LEAD + 1.0, LEAD + 3.0
# Longest wait for the first frames before playing (from a stop, or after a jump while playing). A wait reads as one
# clean pause; starting before the frames are there stutters. H.264 with keyframes 10 s apart can need 2 s.
PREROLL_MAX = 3.0
# How fast the picture may drift toward the sound's clock: 3% (30 ms per second), too little to see.
SYNC_RATE = 0.03
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mxf", ".mpg", ".mpeg", ".vob", ".wmv", ".gif"}
SPEED_STEPS = [0.1, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 0.75, 0.8, 0.9, 1, 1.1, 1.2, 1.25, 1.5, 1.75, 2, 2.5, 3, 4]
PREVIEW_SPEEDS = [0.25, 0.5, 1, 1.5, 2, 4]

C = {  # a calm, dark palette
    "bg": "#16171a", "panel": "#1f2024", "panel2": "#26282d", "line": "#34363c", "btn": "#3a3d45",
    "btnHover": "#474b55", "btnLine": "#50545e", "text": "#d9dade", "dim": "#8b8e96", "accent": "#b08a5a",
    "accentDim": "#3e3427", "red": "#d9605c",
    "cache": "#4a4c52",  # the thin bar over frames held in RAM: quiet, a little lighter than the panel
}
QSS = f"""
* {{ font-family: "Segoe UI", system-ui, sans-serif; font-size: 13px; color: {C['text']}; }}
QPushButton#menu_btn::menu-indicator {{ image: none; width: 0px; }}
QMainWindow, QWidget#root {{ background: {C['bg']}; }}
QWidget#panel, QFrame#panel {{ background: {C['panel']}; }}
QPushButton, QToolButton {{ background: {C['btn']}; border: 1px solid {C['btnLine']}; border-radius: 4px; padding: 4px 8px; }}
QPushButton:hover, QToolButton:hover {{ background: {C['btnHover']}; border-color: #6a6e79; }}
QPushButton:checked, QToolButton:checked {{ background: {C['accentDim']}; border-color: {C['accent']}; color: #fff; }}
QToolButton#tool {{ padding: 3px 2px; font-size: 11px; color: {C['dim']}; }}
QToolButton#tool:checked {{ color: #fff; }}
QPushButton:disabled {{ color: #6b6e76; border-color: #3d4047; }}
QPushButton#primary {{ background: {C['accent']}; border-color: {C['accent']}; color: #151515; font-weight: 600; }}
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{ background: {C['panel2']}; border: 1px solid {C['line']}; border-radius: 4px; padding: 3px 5px; }}
QComboBox {{ padding-left: 7px; }} QComboBox:editable {{ padding-left: 5px; }} QPlainTextEdit {{ padding-left: 3px; }}
QToolTip {{ background: {C['panel2']}; color: {C['text']}; border: 1px solid {C['line']}; }}
QComboBox QAbstractItemView {{ background: {C['panel']}; selection-background-color: {C['accentDim']}; }}
QListWidget {{ background: {C['panel']}; border: none; outline: none; }}
QListWidget::item {{ padding: 0px; border-left: 3px solid transparent; }}
QListWidget::item:selected {{ background: #262422; border-left: 3px solid {C['accent']}; color: {C['text']}; }}
QListWidget::item:hover {{ background: {C['panel2']}; }}
QTreeWidget {{ background: {C['panel']}; border: none; outline: none; }}
QTreeWidget::item {{ padding: 4px 4px; border-left: 3px solid transparent; }}
QTreeWidget::item:selected {{ background: #262422; border-left: 3px solid {C['accent']}; color: {C['text']}; }}
QTreeWidget::item:hover {{ background: {C['panel2']}; }}
QTreeView::branch {{ background: transparent; }}
QLabel#h3 {{ color: {C['dim']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; padding: 8px 10px 4px; }}
QLabel#dim {{ color: {C['dim']}; }}
QMenuBar, QMenu {{ background: {C['panel']}; }}
QMenu::item:selected, QMenuBar::item:selected {{ background: {C['panel2']}; }}
QSplitter::handle {{ background: {C['line']}; }}
QSplitter#lsplit::handle {{ background: transparent; border-top: 1px solid {C['line']}; margin-top: 2px; }}
QSplitter#lsplit::handle:hover {{ border-top: 2px solid {C['accent']}; }}
QProgressBar {{ background: {C['panel2']}; border: none; border-radius: 4px; height: 10px; text-align: center; }}
QProgressBar::chunk {{ background: {C['accent']}; border-radius: 4px; }}
QFrame#sep {{ background: {C['line']}; border: none; max-width: 1px; min-width: 1px; margin: 0px 3px; }}
QFrame#help {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 8px; }}
"""


def uid(p):
    return p + uuid.uuid4().hex[:10]


def clamp(v, a, b):
    return max(a, min(b, v))


# the colour picker's 16 "Custom colors": bright on the top row, the same hues paler underneath
BRIGHT_COLORS = ("#ff3b30", "#ff9500", "#ffd60a", "#34c759", "#32d7f0", "#0a84ff", "#bf5af2", "#ff2d92")
PALE_COLORS = ("#ffb3ae", "#ffd699", "#fff1a8", "#b4ecc1", "#b8f1fa", "#a8d3ff", "#e5c7fa", "#ffb3d6")


def fill_custom_colors():
    """Put the bright and pale colours into the colour picker's custom slots, unless you've already set
    some of your own there (Qt remembers those between runs; untouched slots are all white)."""
    n = QColorDialog.customCount()
    if any(QColorDialog.customColor(i).name() != "#ffffff" for i in range(n)):
        return
    for col, (b, p) in enumerate(zip(BRIGHT_COLORS, PALE_COLORS)):  # the slots go down each column: top, then bottom
        QColorDialog.setCustomColor(col * 2, QColor(b)); QColorDialog.setCustomColor(col * 2 + 1, QColor(p))


def end_mouse_grab(widget):
    """After a drag and drop started in the app: tell the window the button is up. On Windows the drop is done by
    Windows itself, which can swallow the button's release; Qt then still sent every mouse move to the list the
    drag came from, so the timeline strip got none (no edge cursor on its clips) until the next click anywhere.
    If the release did arrive, this one goes to whatever is under the mouse and changes nothing."""
    from PySide6.QtGui import QMouseEvent
    win = widget.window().windowHandle()
    if win is None:
        return
    g = QCursor.pos()
    QApplication.sendEvent(win, QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(win.mapFromGlobal(g)), QPointF(g),
                                            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def num_box():
    """A number box whose number starts as far in as the text in every other box (8 px). Style sheet padding
    doesn't reach a spin box's number, which sat 2 px from the edge, so it's a margin on its inner line."""
    b = QSpinBox(); b.lineEdit().setTextMargins(6, 0, 0, 0)
    return b


def res(x):
    """A video's or timeline's resolution, written the one way the app writes it: 1920 × 1080."""
    return f"{x['width']} × {x['height']}"


def monitor_size():
    """The biggest monitor, in real pixels (Windows' 150% scaling and such counted), as (w, h) — each the most of
    any monitor, so moving the window to another one never needs bigger frames. None if Qt can't tell."""
    sc = QApplication.screens()
    if not sc:
        return None
    px = [(round(x.size().width() * x.devicePixelRatio()), round(x.size().height() * x.devicePixelRatio())) for x in sc]
    return max(w for w, _ in px), max(h for _, h in px)


def clip_speed(c):
    return c.get("speed") or 1


def clip_len(c, s, fps):
    return max(1, round((c["out"] - c["in"] + 1) * fps / ((s["fps"] if s else fps) * clip_speed(c))))


def src_color(index, light=0.38):
    return QColor.fromHslF(((index * 137.5 + 20) % 360) / 360, 0.20, light)


def timecode(f, fps):
    r = max(1, round(fps))
    s = f // r
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f % r:02d}"


def ruler_steps(fps):
    r = max(1, round(fps))
    steps = {m * 10 ** p for p in range(10) for m in (1, 2, 5)}
    steps |= {sec * r for sec in (1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200, 18000, 36000)}
    return sorted(steps)


def sep():  # a 1px line the height of the row, a little room each side
    f = QFrame(); f.setObjectName("sep"); f.setFrameShape(QFrame.Shape.NoFrame)
    return f


# the playback icons (16 x 16, lines 1.8 wide, round ends)
ICONS = {
    "first": "M3 3v10M13 3 6 8l7 5z", "prev": "M10 3 5 8l5 5", "rev": "M12 3 4 8l8 5z", "play": "M4 3l8 5-8 5z",
    "pause": "M5 3v10M11 3v10", "next": "M6 3l5 5-5 5", "last": "M13 3v10M3 3l7 5-7 5z",
    "loop": "M3.5 9.5a4.5 4.5 0 0 1 8-4M12.5 6.5a4.5 4.5 0 0 1-8 4M11.5 2.5v3h-3M4.5 13.5v-3h3",
    "pingpong": "M2 5.5h11M10 2.5l3 3-3 3M14 10.5H3M6 7.5l-3 3 3 3", "once": "M2 8h9M8 5l3 3-3 3M13.5 3v10",
    "sound": "M2.5 6h2.5l3.5-3v10l-3.5-3h-2.5zM11 5.5a3.5 3.5 0 0 1 0 5M12.8 3.8a6 6 0 0 1 0 8.4",
    "muted": "M2.5 6h2.5l3.5-3v10l-3.5-3h-2.5zM11 6l4 4M15 6l-4 4",
    "lock": "M3.5 7.5h9v6.5h-9zM5.5 7.5V5a2.5 2.5 0 0 1 5 0v2.5",      # shackle closed into the body
    "unlock": "M3.5 7.5h9v6.5h-9zM5.5 7.5L4.07 5.45A2.5 2.5 0 0 1 8.16 2.58L9.08 3.89",  # shackle swung open 35° on its left foot
}
_icon_cache = {}


def icon(name, color=None):
    color = color or C["text"]
    if (name, color) not in _icon_cache:
        from PySide6.QtCore import QByteArray as _QBA
        from PySide6.QtGui import QIcon
        from PySide6.QtSvg import QSvgRenderer
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="{ICONS[name]}" fill="none" stroke="{color}" '
               'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>')
        r = QSvgRenderer(_QBA(svg.encode()))
        ic = QIcon()
        for px in (16, 32, 48):  # sharp on hi-dpi screens too
            pm = QPixmap(px, px); pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm); r.render(p); p.end()
            ic.addPixmap(pm)
        _icon_cache[(name, color)] = ic
    return _icon_cache[(name, color)]


def pos_icon(pos):
    """A text position's icon: the picture's frame (dim) and a short bar where the text sits."""
    if ("pos", pos) not in _icon_cache:
        from PySide6.QtCore import QByteArray as _QBA
        from PySide6.QtGui import QIcon
        from PySide6.QtSvg import QSvgRenderer
        v, h = pos.split("-")
        y, x = (4.2 if v == "top" else 11.8), {"left": 3.5, "center": 6, "right": 8.5}[h]
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
               f'<rect x="1" y="2" width="14" height="12" rx="1.5" fill="none" stroke="{C["dim"]}" stroke-width="1.3"/>'
               f'<path d="M{x} {y}h4" stroke="{C["text"]}" stroke-width="2.2" stroke-linecap="round"/></svg>')
        r = QSvgRenderer(_QBA(svg.encode()))
        ic = QIcon()
        for px in (16, 32, 48):  # sharp on hi-dpi screens too
            pm = QPixmap(px, px); pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm); r.render(p); p.end()
            ic.addPixmap(pm)
        _icon_cache[("pos", pos)] = ic
    return _icon_cache[("pos", pos)]


TOOL_SVG = {  # the annotation tools' icons (24 x 24)
    "pen": '<path d="M3 16C7 4 12 21 21 7" fill="none" stroke="#e6e6e6" stroke-width="2" stroke-linecap="round"/>',
    "marker": '<path d="M4 14L20 10" stroke="#ffe600" stroke-opacity="0.65" stroke-width="6"/>',
    "arrow": '<path d="M4 20L15 9" stroke="#e6e6e6" stroke-width="2" stroke-linecap="round"/><path d="M20 4L11 7L17 13Z" fill="#e6e6e6"/>',
    "line": '<path d="M4 19L20 5" stroke="#e6e6e6" stroke-width="2" stroke-linecap="round"/>',
    "box": '<rect x="4" y="6" width="16" height="12" fill="none" stroke="#e6e6e6" stroke-width="2"/>',
    "circle": '<ellipse cx="12" cy="12" rx="9" ry="7" fill="none" stroke="#e6e6e6" stroke-width="2"/>',
    "eraser": '<g transform="rotate(-35 12 12)"><rect x="3" y="8" width="18" height="9" rx="2" fill="#50545e" stroke="#e6e6e6" stroke-width="1.6"/>'
              '<path d="M10 8V17" stroke="#e6e6e6" stroke-width="1.6"/></g>',
}


def tool_icon(tool):
    if ("tool", tool) not in _icon_cache:
        from PySide6.QtCore import QByteArray as _QBA
        from PySide6.QtGui import QIcon
        from PySide6.QtSvg import QSvgRenderer
        r = QSvgRenderer(_QBA(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{TOOL_SVG[tool]}</svg>'.encode()))
        ic = QIcon()
        for px in (24, 48, 72):
            pm = QPixmap(px, px); pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm); r.render(p); p.end()
            ic.addPixmap(pm)
        _icon_cache[("tool", tool)] = ic
    return _icon_cache[("tool", tool)]


def dark_palette():
    """Fusion's colours, made dark (for everything the style sheet doesn't paint: text boxes, menus, dialogs, scroll bars)."""
    from PySide6.QtGui import QPalette
    P, R = QPalette(), QPalette.ColorRole
    for role, col in ((R.Window, C["panel"]), (R.WindowText, C["text"]), (R.Base, C["panel2"]), (R.AlternateBase, C["panel"]),
                      (R.Text, C["text"]), (R.Button, C["btn"]), (R.ButtonText, C["text"]), (R.ToolTipBase, C["panel2"]),
                      (R.ToolTipText, C["text"]), (R.Highlight, C["accentDim"]), (R.HighlightedText, "#ffffff"),
                      (R.PlaceholderText, C["dim"]), (R.Light, C["btnHover"]), (R.Midlight, C["btn"]), (R.Mid, C["line"]),
                      (R.Dark, "#111214"), (R.Shadow, "#000000"), (R.BrightText, "#ffffff"), (R.Link, C["accent"])):
        P.setColor(role, QColor(col))
    for role in (R.Text, R.WindowText, R.ButtonText):
        P.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6b6e76"))
    return P


def spin_qss():
    """Up / down arrows stacked on the right of number boxes, small and out of the number's way."""
    d = CACHE_DIR / "ui"
    try:
        d.mkdir(parents=True, exist_ok=True)
        for name, pts in (("up", ((0.5, 4.5), (4, 1), (7.5, 4.5))), ("down", ((0.5, 0.5), (4, 4), (7.5, 0.5)))):
            img = QPixmap(16, 10); img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img); p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(QPen(QColor("#b9bcc4"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(QPolygonF([QPointF(x * 2, y * 2) for x, y in pts])); p.end()
            img.save(str(d / f"{name}.png"))
    except OSError:
        return ""
    u = lambda n: (d / f"{n}.png").as_posix()
    return f"""
QSpinBox {{ padding-right: 18px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 16px; border: none; border-left: 1px solid {C['line']}; background: {C['panel2']}; }}
QSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 4px; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 4px; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {C['btnHover']}; }}
QSpinBox::up-arrow {{ image: url("{u('up')}"); width: 8px; height: 5px; }}
QSpinBox::down-arrow {{ image: url("{u('down')}"); width: 8px; height: 5px; }}
QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled {{ image: none; }}
"""


class Bridge(QObject):
    """Frames arrive on reader threads (and screen refreshes on the vsync thread); this carries the news to the window's thread."""
    frame_ready = Signal(str, int)
    vblank = Signal(float)


# ====================================================================================== viewer
# How the picture reaches the screen. On Windows: drawn the plain way (no OpenGL), right after each refresh of
# the monitor (vsync.py tells the moment), so it's finished long before the next refresh shows it: no tearing,
# and measured on a 20-core PC with 60 fps clips, no stutter at all (with OpenGL, Qt held the window up for
# 50-70 ms now and then, mostly at cuts). --gl uses OpenGL anyway. Elsewhere OpenGL, paced by its own swaps.
# --no-gl / --no-sound / KFN_NO_GL=1 / KFN_VSYNC=0: for comparing, when playback isn't smooth.
USE_GL = (not os.environ.get("KFN_NO_GL") and "--no-gl" not in sys.argv
          and os.environ.get("QT_QPA_PLATFORM", "") not in ("offscreen", "minimal")
          and (sys.platform != "win32" or "--gl" in sys.argv))
USE_VSYNC = USE_GL and os.environ.get("KFN_VSYNC", "1") != "0"
# Where the refresh moments come from: on Windows a thread waiting for the monitor (vsync.py; pictures are
# then handed over without waiting); elsewhere the moment each picture has been shown.
OS_VBLANK = ((sys.platform == "win32" and os.environ.get("KFN_VSYNC", "1") != "0")  # with or without OpenGL
             or bool(os.environ.get("KFN_FAKE_VBLANK")))
# Windows: the whole window goes on screen through Direct3D 11 (Qt's RHI composition; Windows' modern display path,
# like a web browser), not the old Windows drawing, which tore on some PCs (a tear at a fixed height whatever the
# timing) - and OpenGL (--gl) didn't tear but stalled at cuts. The picture is still drawn as normal; only how the
# finished window reaches the screen changes. --no-d3d (or KFN_D3D=0): the old way. Elsewhere: --d3d to try it.
USE_D3D = (not USE_GL and "--no-d3d" not in sys.argv and os.environ.get("KFN_D3D") != "0"
           and (sys.platform == "win32" or "--d3d" in sys.argv))
if USE_D3D:
    os.environ.setdefault("QT_WIDGETS_RHI", "1")
    os.environ.setdefault("QT_WIDGETS_RHI_BACKEND", "d3d11" if sys.platform == "win32" else "opengl")
if USE_GL:
    from PySide6.QtOpenGLWidgets import QOpenGLWidget as ViewBase
else:
    ViewBase = QWidget


class Viewer(ViewBase):
    def wheelEvent(self, e):  # the wheel over the picture stretches the timeline too, around the playhead
        st = self.win.strip
        st.wheel(e, clamp(st.tx(self.win.f), st.PADX, st.width() - st.PADX))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if getattr(self.win, "toast_lbl", None) is not None:
            self.win.place_toast()

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setMinimumSize(320, 180)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # a click on the picture takes the keyboard back from a text box
        self.drag = None
        self.last = None  # the last picture shown: held while the next one is on its way, never black
        self.ab_last, self.ab_rect = {}, None  # the same for each side of A/B; where the wipe picture sits
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.SizeHorCursor)

    if USE_GL:
        def paintGL(self):
            p = QPainter(self)
            try:
                self.draw(p)
            finally:
                p.end()
                self.win._painted = time.perf_counter()  # for the report: how long until it's on screen
    else:
        def paintEvent(self, e):
            p = QPainter(self)
            self.draw(p)
            p.end()

    def draw(self, p):
        t0 = time.perf_counter()
        try:
            self.draw_(p)
        finally:
            r = self.win.report
            if r is not None and self.win.playing:
                r["draw"].append(time.perf_counter() - t0)

    def draw_(self, p):
        w = self.win
        w.waiting = set()  # frames this picture needed but didn't have yet: their arrival redraws it
        p.fillRect(self.rect(), QColor("#0d0d0f"))
        q = w.seq()
        if not q["total"]:
            p.setPen(QColor(C["dim"]))
            msg = ("This timeline is empty — drag sources here, or select one and press E" if w.P["sources"]
                   else "Add your videos to start — drag them in, or Project ▸ Add video")
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, msg)
            return
        if q.get("ab"):
            return self.paint_ab(p, q)
        fw, fh = q["w"] or 1920, q["h"] or 1080
        k = min((self.width() - 20) / fw, (self.height() - 20) / fh)
        box = QRectF((self.width() - fw * k) / 2, (self.height() - fh * k) / 2, fw * k, fh * k)
        p.fillRect(box, QColor("#000"))
        seg = w.seg_at(w.f)
        src = seg["src"]
        if not src or src.get("missing"):
            p.setPen(QColor(C["red"]))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, f"Missing: {src['name'] if src else 'source removed'}")
            return
        img = w.picture(seg)
        if img is None:
            img = self.last
        else:
            self.last = img
        if img is not None and not img.isNull():
            ik = min(box.width() / img.width(), box.height() / img.height())
            r = QRectF(box.center().x() - img.width() * ik / 2, box.center().y() - img.height() * ik / 2,
                       img.width() * ik, img.height() * ik)
            flip = bool(seg.get("clip") and seg["clip"].get("flip")) != w.view_flip
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            if flip:
                p.save(); p.translate(r.center().x() * 2, 0); p.scale(-1, 1)
            p.drawImage(r, img)
            if flip:
                p.restore()
        self.pic = (box, fw, fh)  # (where the picture is: drawing on it maps the mouse through this)
        if w.mode == "tl" and (w.caps_on or w.anns_on):
            here = [c for c in w.caps() if c["start"] <= w.f < c["start"] + c["len"]]
            texts = sorted((c for c in here if not captions.is_ann(c)), key=captions.draw_order) if w.caps_on else []
            anns = [c for c in here if captions.is_ann(c)] if w.anns_on else []
            live = self.drag.get("mark") if isinstance(self.drag, dict) else None
            if texts or anns or live:
                p.save(); p.setClipRect(box); p.translate(box.x(), box.y()); p.scale(k, k)
                if w.view_flip:
                    p.translate(fw, 0); p.scale(-1, 1)
                for c in anns:  # drawings under the texts
                    captions.paint_marks(p, c.get("marks") or [], fw, fh)
                if live:
                    captions.paint_marks(p, [live], fw, fh)
                for c in texts:
                    captions.paint(p, c, fw, fh)
                p.restore()

    # ---- A/B: frame f of A next to (or wiped over) frame f of B
    def fit(self, iw, ih, box):
        k = min(box.width() / max(1, iw), box.height() / max(1, ih))
        return QRectF(box.x() + (box.width() - iw * k) / 2, box.y() + (box.height() - ih * k) / 2, iw * k, ih * k)

    def ab_pic(self, p, src, r, box=None):
        """One side: its frame (held while the next is read), black once it has run out. box: the black around it."""
        w = self.win
        p.fillRect(box or r, QColor("#000"))
        if src.get("missing"):
            p.setPen(QColor(C["red"])); p.drawText(r, Qt.AlignmentFlag.AlignCenter, f"Missing: {src['name']}"); return
        if w.f >= src["frames"]:
            return
        img = w.pic(src, w.f, round(w.seq()["fps"] * 3) if w.playing else 0)
        if img is None:
            img = self.ab_last.get(src["id"])
        else:
            self.ab_last[src["id"]] = img
        if img is None or img.isNull():
            return
        p.save(); p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if w.view_flip:
            p.translate(r.center().x() * 2, 0); p.scale(-1, 1)
        p.drawImage(r, img); p.restore()

    def badge(self, p, text, x, y):
        f = QFont(p.font()); f.setPixelSize(12); f.setBold(True); p.setFont(f)
        tw = p.fontMetrics().horizontalAdvance(text) + 12
        p.fillRect(QRectF(x, y, tw, 20), QColor(0, 0, 0, 170)); p.setPen(QColor("#fff")); p.drawText(QPointF(x + 6, y + 14), text)
        return tw

    def paint_ab(self, p, q):
        ab, A, B, pad = self.win.ab, q["ab"]["A"], q["ab"]["B"], 10
        if ab["layout"] == "wipe":  # one picture: A, with B shown right of the line
            r = self.fit(A.get("width") or 16, A.get("height") or 9, QRectF(pad, pad, self.width() - pad * 2, self.height() - pad * 2))
            self.ab_pic(p, A, r)
            x = r.x() + r.width() * ab["wipe"]
            p.save(); p.setClipRect(QRectF(x, r.y(), r.right() - x, r.height()))
            self.ab_pic(p, B, self.fit(B.get("width") or 16, B.get("height") or 9, r), box=r); p.restore()  # (B its own shape)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.fillRect(QRectF(round(x) - 1, r.y(), 2, r.height()), QColor("#fff"))
            p.setBrush(QColor("#fff")); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(x, r.center().y()), 9, 9)
            p.setPen(QColor("#000")); f = QFont(p.font()); f.setPixelSize(10); f.setBold(True); p.setFont(f)
            p.drawText(QRectF(x - 9, r.center().y() - 9, 18, 18), Qt.AlignmentFlag.AlignCenter, "◂▸")
            self.badge(p, f"A  {A['name']}", r.x() + 6, r.y() + 6)
            f.setPixelSize(12); p.setFont(f); bt = f"B  {B['name']}"
            self.badge(p, bt, r.right() - p.fontMetrics().horizontalAdvance(bt) - 18, r.y() + 6)
            self.ab_rect = r
        else:
            gap = 6; half = (self.width() - pad * 2 - gap) / 2; h = self.height() - pad * 2
            ra = self.fit(A.get("width") or 16, A.get("height") or 9, QRectF(pad, pad, half, h))
            rb = self.fit(B.get("width") or 16, B.get("height") or 9, QRectF(pad + half + gap, pad, half, h))
            self.ab_pic(p, A, ra); self.ab_pic(p, B, rb)
            self.badge(p, f"A  {A['name']}", ra.x() + 6, ra.y() + 6); self.badge(p, f"B  {B['name']}", rb.x() + 6, rb.y() + 6)
            self.ab_rect = None

    def near_wipe(self, x):
        r = self.ab_rect if self.win.mode == "ab" and self.win.ab and self.win.ab["layout"] == "wipe" else None
        return bool(r) and abs(x - (r.x() + r.width() * self.win.ab["wipe"])) < 24

    # drag sideways on the picture to scrub: its width spans what the strip shows
    def mousePressEvent(self, e):
        if getattr(self.win, "focus", None):  # a click on the picture: Details goes back to what's on screen
            self.win.set_focus(None)
        if e.button() == Qt.MouseButton.LeftButton and self.near_wipe(e.position().x()):
            self.drag = "wipe"; return
        if e.button() == Qt.MouseButton.LeftButton and self.win.mode == "tl" and self.win.sel_ann():
            return self.draw_start(e)
        if e.button() == Qt.MouseButton.LeftButton and self.win.seq()["total"]:
            self.drag = (e.position().x(), self.win.f, self.win.playing)
            self.win.pause()
            self.win.previews.hold(True)  # while you drag, the frame reader has the processor (see Strip)

    # ---- drawing on an annotation (picked on its row): the mouse in shares of the picture's width and height
    def norm(self, e):
        box, fw, fh = getattr(self, "pic", (QRectF(0, 0, 1, 1), 1, 1))
        x = (e.position().x() - box.x()) / max(1, box.width()); y = (e.position().y() - box.y()) / max(1, box.height())
        if self.win.view_flip:
            x = 1 - x
        return [round(clamp(x, -0.05, 1.05), 5), round(clamp(y, -0.05, 1.05), 5)]

    def draw_start(self, e):
        w, c = self.win, self.win.sel_ann()
        w.pause()
        if not c["start"] <= w.f < c["start"] + c["len"]:  # (the drawing shows on its own frames: go there)
            w.set_frame(c["start"])
        pt = self.norm(e)
        if w.ann_tool == "eraser":
            self.drag = {"erase": c, "undone": False}
            return self.erase_at(e)
        m = {"tool": w.ann_tool, "color": w.ann_color, "w": captions.WIDTHS[w.ann_w], "pts": [pt] if w.ann_tool in ("pen", "marker") else [pt, pt]}
        self.drag = {"ann": c, "mark": m}
        self.update()

    def erase_at(self, e):
        d, w = self.drag, self.win
        box, fw, fh = self.pic
        x, y = self.norm(e); c = d["erase"]
        keep = [m for m in c.get("marks") or [] if not captions.mark_hit(m, x * fw, y * fh, fw, fh, 6 * fw / max(1, box.width()))]
        if len(keep) != len(c.get("marks") or []):
            if not d["undone"]:
                w.push_undo(); d["undone"] = True
            c["marks"] = keep; w.changed(); w.strip.update(); self.update()

    def draw_move(self, e):
        d = self.drag
        if "erase" in d:
            return self.erase_at(e)
        m, pt = d["mark"], self.norm(e)
        if m["tool"] in ("pen", "marker"):
            box, fw, fh = self.pic
            last = m["pts"][-1]
            if math.hypot((pt[0] - last[0]) * box.width(), (pt[1] - last[1]) * box.height()) >= 2:  # (every 2 screen pixels)
                m["pts"].append(pt)
        else:
            m["pts"][-1] = pt
        self.update()

    def draw_end(self):
        d, w = self.drag, self.win
        self.drag = None
        if "erase" in d:
            return w.render_details()
        m, c = d["mark"], d["ann"]
        box = self.pic[0]
        (x0, y0), (x1, y1) = m["pts"][0], m["pts"][-1]
        if m["tool"] not in ("pen", "marker") and math.hypot((x1 - x0) * box.width(), (y1 - y0) * box.height()) < 4:
            return self.update()  # (a click with a shape tool: nothing to draw)
        w.push_undo()
        c.setdefault("marks", []).append(m)
        w.changed(); w.render_details(); w.strip.update(); self.update()

    def mouseMoveEvent(self, e):
        if isinstance(self.drag, dict):
            if not e.buttons() & Qt.MouseButton.LeftButton:  # the button came up somewhere else (another window took it)
                return self.draw_end()
            return self.draw_move(e)
        if not self.drag and self.win.mode == "tl" and self.win.sel_ann():
            self.setCursor(Qt.CursorShape.CrossCursor)
            return
        if self.drag == "wipe":
            r = self.ab_rect
            if r:
                self.win.ab["wipe"] = clamp((e.position().x() - r.x()) / max(1, r.width()), 0, 1); self.update()
            return
        if not self.drag:
            self.setCursor(Qt.CursorShape.SplitHCursor if self.near_wipe(e.position().x()) else Qt.CursorShape.SizeHorCursor)
            return
        if self.drag:
            x0, f0, _ = self.drag
            per = self.win.strip.visible() / max(1, self.width())
            self.win.set_frame(round(f0 + (e.position().x() - x0) * per))

    def mouseReleaseEvent(self, e):
        if isinstance(self.drag, dict):
            return self.draw_end()
        if self.drag and self.drag != "wipe":
            if self.drag[2]:
                self.win.play()
            elif not self.win.playing:
                self.win.previews.hold(False)
        self.drag = None


class PaneEdge(QWidget):
    """The line between a side pane (Sources / Details) and the picture: drag it to change the pane's width.
    A few pixels wide to grab easily, drawn as a 1px line (lighter while hovered or dragged)."""

    def __init__(self, win, pane, side, default):
        super().__init__()
        self.win, self.pane, self.side, self.default = win, pane, side, default
        self.setFixedWidth(5); self.setCursor(Qt.CursorShape.SplitHCursor); self.setMouseTracking(True)
        self.setToolTip("Drag to resize · double-click: back to normal")
        self.drag, self.hot = None, False

    def paintEvent(self, e):
        p = QPainter(self)
        x = self.width() // 2  # the pane's colour on its side of the line, the picture's on the other
        pane, pic = QColor(C["panel"]), QColor("#0d0d0f")
        p.fillRect(0, 0, x, self.height(), pane if self.side == "left" else pic)
        p.fillRect(x, 0, self.width() - x, self.height(), pic if self.side == "left" else pane)
        p.fillRect(x, 0, 1, self.height(), QColor(C["accent"] if (self.hot or self.drag) else C["line"]))
        p.end()

    def enterEvent(self, e):
        self.hot = True; self.update()

    def leaveEvent(self, e):
        self.hot = False; self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = (e.globalPosition().x(), self.pane.width())

    def mouseMoveEvent(self, e):
        if not self.drag:
            return
        x0, w0 = self.drag
        dx = e.globalPosition().x() - x0
        w = w0 + dx if self.side == "left" else w0 - dx  # Sources grows to the right, Details to the left
        # never so wide that the picture gets squeezed below 320 px
        room = self.win.viewer.width() + self.pane.width() - 320
        self.set_width(clamp(round(w), Main.PANE_MIN, max(Main.PANE_MIN, min(Main.PANE_MAX, room))))

    def mouseReleaseEvent(self, e):
        if self.drag:
            self.drag = None; self.update()
            self.win.settings.setValue(f"pane_{self.side}", self.pane.width())

    def mouseDoubleClickEvent(self, e):
        self.set_width(self.default); self.win.settings.setValue(f"pane_{self.side}", self.default)

    def set_width(self, w):
        if w != self.pane.width():
            self.pane.setFixedWidth(w)


# ====================================================================================== timeline strip
def ann_label(c):
    n = len(c.get("marks") or [])
    return f"✎ {n} mark{'' if n == 1 else 's'}" if n else "✎ empty — draw on the picture"


def cap_noun(caps):
    """'text', '3 texts', 'annotation', '2 annotations' or '4 items' (texts and annotations)."""
    n, anns = len(caps), sum(1 for c in caps if captions.is_ann(c))
    word = "annotation" if anns == n else "text" if not anns else "item"
    return f"{word}" if n == 1 else f"{n} {word}s"


class Strip(QWidget):
    RULER, PADX, SBAR = 24, 10, 14
    CAPH = 18                      # a text row; four of them (row 1 on top) when Text is on, then the Annotation row
    ROW_BG = {1: "#1d2024", 2: "#211f1c", 3: "#1c211d", 4: "#211c22", 5: "#241c20"}  # each row's own tint (blue, amber, green, plum; annotations: rose)
    ROW_COL = {1: ("#6a7d8c", "#4b5864"), 2: ("#8f7c55", "#6b5d40"), 3: ("#6b8a6d", "#4c634e"), 4: ("#8a6b88", "#634c61"),
               5: ("#b0587a", "#7a4458")}  # (selected, not)
    BASE_H = 76

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setFixedHeight(76)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # a click on the strip ends typing in a text box
        self.ppf, self.scroll, self.auto = 1.0, 0.0, True
        self.zoom = None  # the zoom you chose with the wheel (pixels per frame), kept when you show something else; None: fit
        self.drag = None
        self.insert_at = None

    # geometry
    def track_w(self):
        return max(1, self.width() - self.PADX * 2)

    def fit_ppf(self):
        return self.track_w() / max(1, self.win.seq()["total"])

    def visible(self):
        return self.track_w() / self.ppf

    def tx(self, f):
        return self.PADX + (f - self.scroll) * self.ppf

    def tf(self, x):
        return (x - self.PADX) / self.ppf + self.scroll

    def fit(self):
        self.auto = True
        self.ppf, self.scroll = self.fit_ppf(), 0
        self.update()

    def keep_zoom(self):
        """Showing another source or timeline: the zoom you chose (frames per inch), around the playhead. Fitted
        to the whole thing if you hadn't zoomed, or if this one is shorter than your zoom shows (your zoom is still
        kept for the next one)."""
        if self.zoom is None or self.zoom <= self.fit_ppf():
            return self.fit()
        self.ppf, self.auto = self.zoom, False
        self.scroll = self.win.f - self.visible() * 0.1
        self.clamp_scroll(); self.update()

    def fit_all(self):
        """⟷ / backslash: fit the whole timeline, and forget the zoom you chose."""
        self.zoom = None
        self.fit()

    def clamp_scroll(self):
        self.scroll = clamp(self.scroll, 0, max(0, self.win.seq()["total"] - self.visible()))

    def resizeEvent(self, e):
        if self.auto:
            self.fit()

    def playhead_moved(self, old):
        """During playback only the playhead moves: redraw just its old and new spots (and its mark in the
        scroll bar), not the whole strip, 60 times a second. Everything, if the view had to scroll."""
        s0 = self.scroll; self.follow()
        q = self.win.seq()
        if self.scroll != s0 or not q["total"]:
            return self.update()
        H, pw = self.height(), max(1, self.ppf)
        for f in (old, self.win.f):
            x = self.tx(f)
            self.update(QRect(int(x) - 3, 0, int(pw) + 8, H))
            sx = self.PADX + self.track_w() * f / q["total"]
            self.update(QRect(int(sx) - 3, H - self.SBAR, 7, self.SBAR))

    def follow(self):  # keep the playhead on screen
        if self.auto or self.drag:
            return
        v, f = self.visible(), self.win.f
        if f < self.scroll or f >= self.scroll + v:
            self.scroll = f - v * 0.1
            self.clamp_scroll()

    # the text rows (while Text is on) and the Annotation row (while Annotate is on) sit between the ruler and the clips
    def lane_rows(self):
        w = self.win
        if w.mode != "tl" or w.cur_tl() is None:
            return []
        return (list(range(1, captions.ROWS + 1)) if w.caps_on else []) + ([captions.ANN_ROW] if w.anns_on else [])

    def caps_shown(self):
        return bool(self.lane_rows())

    def lane_h(self):
        n = len(self.lane_rows())
        return self.CAPH * n + 2 * (n - 1) if n else 0

    def lane_top(self):
        return self.RULER + 4

    def row_y(self, r):
        rows = self.lane_rows()
        return self.lane_top() + (rows.index(r) if r in rows else 0) * (self.CAPH + 2)

    def layer_at(self, y):
        """The row (1 to 4: text, 5: annotations) at this height."""
        rows = self.lane_rows() or [1]
        return rows[clamp(int((y - self.lane_top()) // (self.CAPH + 2)), 0, len(rows) - 1)]

    def in_lane(self, y):
        return self.caps_shown() and self.lane_top() <= y < self.lane_top() + self.lane_h()

    def want_height(self):
        return self.BASE_H + (self.lane_h() + 4 if self.caps_shown() else 0)

    def clip_top(self):
        return self.RULER + 4 + (self.lane_h() + 4 if self.caps_shown() else 0)

    def clip_h(self):
        return self.height() - self.clip_top() - self.SBAR - 6

    def thumb(self):
        w, total = self.track_w(), max(1, self.win.seq()["total"])
        tw = max(30, w * min(1, self.visible() / total))
        span = max(1e-9, total - self.visible())
        return self.PADX + (w - tw) * (self.scroll / span if span > 1e-9 else 0), tw

    def paintEvent(self, e):
        w, q = self.win, self.win.seq()
        p = QPainter(self)
        on_src = w.mode in ("src", "ab")
        p.fillRect(self.rect(), QColor("#161a1e" if on_src else "#18191c"))
        if not q["total"]:
            p.setPen(QColor(C["dim"]))
            p.drawText(QRectF(self.PADX, self.RULER, self.width(), 30), Qt.AlignmentFlag.AlignVCenter,
                       "Timeline is empty — drag sources here" if w.mode == "tl" else "")
            return
        self.follow()
        W, H, ppf = self.width(), self.height(), self.ppf
        top, ch = self.clip_top(), self.clip_h()
        # ruler
        p.fillRect(0, 0, W, self.RULER, QColor("#26333d" if on_src else "#202227"))  # a cool blue-grey ruler: you're looking at a source
        f11 = QFont(p.font()); f11.setPixelSize(11); p.setFont(f11)
        room = p.fontMetrics().horizontalAdvance(str(q["total"] + 1)) + 14
        steps = ruler_steps(q["fps"])
        step = next((s for s in steps if s * ppf >= room), steps[-1])
        minor = 1 if ppf >= 4 else next((s for s in reversed(steps) if s < step and step % s == 0 and s * ppf >= 6), None)
        if minor:
            f = max(0, math.floor(self.tf(0) / minor) * minor)
            while f < q["total"] and self.tx(f) < W:
                p.fillRect(QRectF(round(self.tx(f)), self.RULER - 6, 1, 6), QColor(255, 255, 255, 34)); f += minor
        f = max(0, math.floor(self.tf(0) / step) * step)
        while f < q["total"] and self.tx(f) < W:
            x = round(self.tx(f))
            p.fillRect(QRectF(x, 2, 1, self.RULER - 2), QColor(255, 255, 255, 85))
            p.setPen(QColor("#a7aab2")); p.drawText(QPointF(x + 4, 15), str(f + 1))
            f += step
        # in / out range
        ri, ro = w.range()
        if w.has_range():
            p.fillRect(QRectF(self.tx(ri), 0, self.tx(ro + 1) - self.tx(ri), self.RULER), QColor(176, 138, 90, 64))
            p.fillRect(QRectF(self.tx(ri) - 1, 0, 2, H), QColor(C["accent"]))
            p.fillRect(QRectF(self.tx(ro + 1) - 1, 0, 2, H), QColor(C["accent"]))
        if self.caps_shown():
            self.draw_lane(p, W, f11)
        # clips
        sel = w.selected_clip(); more = set(w.extra_sel())
        f10 = QFont(p.font()); f10.setPixelSize(10)
        if q.get("ab"):  # A over B, each as long as it is
            rh = (ch - 4) / 2
            for s_, tag, yy in ((q["ab"]["A"], "A", top), (q["ab"]["B"], "B", top + rh + 4)):
                x, cw = self.tx(0), s_.get("frames", 0) * ppf
                p.fillRect(QRectF(x + 1, yy, max(1, cw - 2), rh), src_color(w.src_index(s_), 0.34))
                lx = max(x, 0); lw = min(x + cw, W) - lx
                if lw > 30:
                    p.save(); p.setClipRect(QRectF(lx + 4, yy, lw - 8, rh)); p.setFont(f10); p.setPen(QColor("#fff"))
                    p.drawText(QPointF(lx + 6, yy + rh / 2 + 4), f"{tag}  {s_['name']} · {s_.get('frames', 0)} fr"); p.restore()
        for seg in ([] if q.get("ab") else q["segs"]):
            x, cw = self.tx(seg["start"]), seg["len"] * ppf
            if x > W or x + cw < 0:
                continue
            src = seg["src"]
            is_sel = seg.get("clip") is not None and (seg["clip"] is sel or seg["clip"]["id"] in more)
            col = QColor("#5a1f1f") if (not src or src.get("missing")) else src_color(w.src_index(src), 0.48 if is_sel else 0.34)
            p.fillRect(QRectF(x + 1, top, max(1, cw - 2), ch), col)
            if is_sel:
                p.setPen(QPen(QColor("#fff"), 2)); p.drawRect(QRectF(x + 2, top + 1, max(1, cw - 4), ch - 2))
            lx = max(x, 0); lw = min(x + cw, W) - lx
            if lw > 30:
                p.save(); p.setClipRect(QRectF(lx + 4, top, lw - 8, ch))
                name = ("⇋ " if seg.get("clip") and seg["clip"].get("flip") else "") + (src["name"] if src else "missing")
                p.setFont(f11); p.setPen(QColor("#fff")); p.drawText(QPointF(lx + 6, top + ch / 2 + 4), name)
                nw = p.fontMetrics().horizontalAdvance(name)
                info = (f"{seg['in'] + 1}–{seg['out'] + 1} · {seg['len']} fr" + (f" · {round(seg['speed'] * 100)}%" if seg["speed"] != 1 else "")
                        if w.mode == "tl" else f"{seg['len']} frames")
                p.setFont(f10); p.setPen(QColor(255, 255, 255, 170)); p.drawText(QPointF(lx + 14 + nw, top + ch / 2 + 4), info)
                p.restore()
        if on_src and w.has_range():
            p.fillRect(QRectF(self.tx(ri), top, self.tx(ro + 1) - self.tx(ri), ch), QColor(176, 138, 90, 42))
        # the cache bar: a thin line over the frames that are in RAM (they play and scrub instantly).
        # Worked out again only when RAM or the view changes, not every time the playhead moves.
        # During playback (RAM changes all the time while frames are read) it's redone at most 4 times a second.
        cache = w.engine.cache
        view = (id(q), self.scroll, self.ppf, W, top)
        key = view + (len(cache.frames), cache.used)
        now = time.perf_counter()
        stale = key != getattr(self, "_bar_key", None)
        if stale and (view != getattr(self, "_bar_key", (None,) * 7)[:5] or not w.playing or now - getattr(self, "_bar_at", 0) > 0.25):
            self._bar_at = now
            held = cache.held({g["src"]["id"] for g in q["segs"] if g["src"]})  # one look at RAM
            # clip by clip: which of its timeline frames are in RAM, joined into runs, then into x positions
            spans = []
            for g in q["segs"]:
                h = held.get(g["src"]["id"]) if g["src"] else None
                if not h:
                    continue
                if (g["speed"] or 1) == 1 and abs(g["src"]["fps"] - q["fps"]) < 1e-9:
                    ks = sorted(sf - g["in"] for sf in h if g["in"] <= sf <= g["in"] + g["len"] - 1)
                else:  # retimed: frame by frame
                    ks = [k for k in range(g["len"]) if w.src_frame(g, k) in h]
                a = prev = None
                for k in ks:
                    if a is None:
                        a = prev = k
                    elif k == prev + 1:
                        prev = k
                    else:
                        spans.append((g["start"] + a, g["start"] + prev + 1)); a = prev = k
                if a is not None:
                    spans.append((g["start"] + a, g["start"] + prev + 1))
            lo, hi = self.PADX, W - self.PADX
            runs = []
            for a, b in spans:
                x0, x1 = max(lo, self.tx(a)), min(hi, self.tx(b))
                if x1 - x0 >= 0.5:
                    if runs and x0 - (runs[-1][0] + runs[-1][1]) < 1:  # touching: one run
                        runs[-1] = (runs[-1][0], x1 - runs[-1][0])
                    else:
                        runs.append((x0, x1 - x0))
            self._bar_key, self._bar = key, runs
        for x0, bw in self._bar:
            p.fillRect(QRectF(x0, top - 4, bw, 3), QColor(C["cache"]))
        if on_src:
            fb = QFont(p.font()); fb.setPixelSize(10); fb.setBold(True); p.setFont(fb); p.setPen(QColor("#c3ccd5"))
            p.drawText(QRectF(0, top, W - self.PADX - 6, ch), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "A / B" if w.mode == "ab" else "SOURCE")
        # where a dragged clip or source would land
        if self.insert_at is not None:
            segs = q["segs"]
            xi = self.tx(q["total"]) if self.insert_at >= len(segs) else self.tx(segs[self.insert_at]["start"])
            p.fillRect(QRectF(xi - 2, self.RULER, 4, H - self.RULER - self.SBAR), QColor("#cfb27f"))
        # playhead: on the ruler line of its frame, with a soft glow over the frame itself (to the line's right)
        px, pw = self.tx(w.f), max(1, ppf)
        p.fillRect(QRectF(px, 0, pw, H - self.SBAR), QColor(217, 96, 92, 48))
        p.fillRect(QRectF(round(px) - 1, 0, 2, H - self.SBAR), QColor(C["red"]))
        # scroll bar
        sy, sh = H - self.SBAR + 3, self.SBAR - 6
        p.fillRect(QRectF(self.PADX, sy, self.track_w(), sh), QColor("#26282d"))
        tx_, tw = self.thumb()
        p.fillRect(QRectF(tx_, sy, tw, sh), QColor("#3a3d44" if self.auto else "#6b6e76"))
        p.fillRect(QRectF(self.PADX + self.track_w() * w.f / q["total"] - 1, sy - 1, 2, sh + 2), QColor(C["red"]))

    def draw_lane(self, p, W, font):
        sel, caps = self.win.sel_caps(), self.win.caps()
        rows = self.lane_rows()
        for r in rows:
            y = self.row_y(r)
            p.fillRect(QRectF(self.PADX, y, self.track_w(), self.CAPH), QColor(self.ROW_BG[r]))
            if not any(captions.row(c) == r for c in caps):
                p.setFont(font); p.setPen(QColor(C["dim"]))
                p.drawText(QPointF(self.PADX + 6, y + self.CAPH / 2 + 4),
                           "Annotation — press A to add one over the In–Out range, then draw on the picture"
                           if r == captions.ANN_ROW else f"Row {r} — press {r} to add text over the In–Out range")
        for c in caps:
            if captions.row(c) not in rows:
                continue
            x, cw, y = self.tx(c["start"]), c["len"] * self.ppf, self.row_y(captions.row(c))
            if x > W or x + cw < 0:
                continue
            on = c in sel
            col = self.ROW_COL[captions.row(c)][0 if on else 1]
            p.fillRect(QRectF(x + 1, y, max(1, cw - 2), self.CAPH), QColor(col))
            if on:
                p.setPen(QPen(QColor("#fff"), 2)); p.drawRect(QRectF(x + 2, y + 1, max(1, cw - 4), self.CAPH - 2))
            lx = max(x, 0); lw = min(x + cw, W) - lx
            if lw > 16:
                p.save(); p.setClipRect(QRectF(lx + 3, y, lw - 6, self.CAPH)); p.setFont(font); p.setPen(QColor("#ececec"))
                p.drawText(QPointF(lx + 5, y + self.CAPH / 2 + 4), ann_label(c) if captions.is_ann(c) else str(c.get("text") or "").split("\n")[0] or "(empty)")
                p.restore()

    def cap_at(self, x, lay):
        for c in reversed(self.win.caps()):
            if captions.row(c) == lay and self.tx(c["start"]) <= x <= self.tx(c["start"] + c["len"]):
                return c
        return None

    @staticmethod
    def nearest_edge(x, spans):
        """The edge (thing, "in" / "out") that x is on, from (thing, left x, right x) spans: within 6 px inside
        an edge or 4 px outside it (the line drawn at the edge is easy to miss by a pixel or two), the nearest
        one where two meet. A short one keeps its middle third for grabbing it whole."""
        best = None
        for obj, a, b in spans:
            inside = min(6.0, max(2.0, (b - a) / 3))
            for side, e, lo, hi in (("in", a, a - 4, a + inside), ("out", b, b - inside, b + 4)):
                if lo <= x <= hi and (best is None or abs(x - e) < best[0]):
                    best = (abs(x - e), obj, side)
        return (best[1], best[2]) if best else None

    def cap_edge(self, x, lay):
        return self.nearest_edge(x, [(c, self.tx(c["start"]), self.tx(c["start"] + c["len"]))
                                     for c in reversed(self.win.caps()) if captions.row(c) == lay])

    def cap_snap(self, f, skip, f0):
        """Caption edges stick to cuts, the playhead and other captions."""
        q, tol = self.win.seq(), 8 / self.ppf
        pts = [0, q["total"], f0] + [g["start"] for g in q["segs"]]
        pts += [v for c in self.win.caps() if c not in skip for v in (c["start"], c["start"] + c["len"])]
        best, bd = f, tol
        for v in pts:
            if abs(v - f) < bd:
                best, bd = v, abs(v - f)
        return best

    # ---- mouse
    def in_clips(self, y):
        return (self.lane_top() + self.lane_h() if self.caps_shown() else self.RULER) <= y < self.height() - self.SBAR

    def seg_x(self, x):
        q = self.win.seq()
        f = clamp(math.floor(self.tf(x)), 0, q["total"] - 1)
        return self.win.seg_at(f), f

    def edge_at(self, x, y):
        if self.win.mode != "tl" or not self.in_clips(y):
            return None
        return self.nearest_edge(x, [(seg, self.tx(seg["start"]), self.tx(seg["start"] + seg["len"])) for seg in self.win.seq()["segs"]])

    def insert_index(self, x):
        f, i = self.tf(x), 0
        for s in self.win.seq()["segs"]:
            if f > s["start"] + s["len"] / 2:
                i += 1
            else:
                break
        return i

    def contextMenuEvent(self, e):
        """Right-click on the timeline strip: copy the clip under the mouse, or paste copied clips after it
        (or at the end)."""
        w, q = self.win, self.win.seq()
        t = w.cur_tl()
        if w.mode != "tl" or not t:
            return
        m = QMenu(self)
        d = w.clips_on_clipboard() or {}
        ncap = len(d.get("caps", []))
        if self.in_lane(e.pos().y()):  # the text rows: copy texts, paste texts at the playhead
            cap = self.cap_at(e.pos().x(), self.layer_at(e.pos().y()))
            if cap:
                if cap not in w.sel_caps():
                    w.select_cap(cap)
                picked = w.sel_caps() or [cap]
                m.addAction(f"Copy {cap_noun(picked)}", lambda: w.copy_caps(picked))
            a = m.addAction(f"Paste {cap_noun(d.get('caps', []))} at the playhead" if ncap else "Paste",
                            lambda: w.paste_caps(t["id"], w.f))
            a.setEnabled(bool(ncap))
            r = self.layer_at(e.pos().y())
            if r != captions.ANN_ROW:
                m.addSeparator()
                m.addAction(f"Text for each clip on row {r}", lambda: w.caps_for_clips(r)).setEnabled(bool(q["total"]))
            return m.exec(e.globalPos())
        seg = None
        if q["total"] and self.in_clips(e.pos().y()):
            seg, _ = self.seg_x(e.pos().x())
        c = seg.get("clip") if seg else None
        if c:
            if c["id"] not in {x["id"] for x in w.selected_clips()}:
                w.select_clip(c)
            picked = w.selected_clips() or [c]
            m.addAction("Copy clip" if len(picked) == 1 else f"Copy {len(picked)} clips", lambda: w.copy_clips(picked))
        n = len(d.get("clips", []))
        what = f"{n} clip{'' if n == 1 else 's'}"
        if ncap:  # texts copied: they go in at the playhead
            m.addAction(f"Paste {ncap} text{'' if ncap == 1 else 's'} at the playhead", lambda: w.paste_caps(t["id"], w.f))
        else:
            if c:
                a = m.addAction(f"Paste {what} after this clip" if n else "Paste", lambda: w.paste_clips(t["id"], t["clips"].index(c) + 1))
                a.setEnabled(bool(n))
            a = m.addAction(f"Paste {what} at the end" if n else "Paste at the end", lambda: w.paste_clips(t["id"], None))
            a.setEnabled(bool(n))
        m.exec(e.globalPos())

    def mousePressEvent(self, e):
        w, q = self.win, self.win.seq()
        if getattr(w, "focus", None):  # a click on the strip: Details goes back to what's on screen
            w.set_focus(None)
        if not q["total"] or e.button() != Qt.MouseButton.LeftButton:
            return
        x, y = e.position().x(), e.position().y()
        if y >= self.height() - self.SBAR:  # scroll bar
            tx_, tw = self.thumb()
            if x < tx_ or x > tx_ + tw:
                self.scroll = (x - self.PADX - tw / 2) / max(1, self.track_w() - tw) * (q["total"] - self.visible())
                self.clamp_scroll()
            self.drag = {"kind": "sbar", "x": x, "scroll": self.scroll}
            self.update(); return
        resume = w.playing
        w.pause()
        if self.in_lane(y):  # the text rows
            lay = self.layer_at(y)
            ce = self.cap_edge(x, lay)
            c = ce[0] if ce else self.cap_at(x, lay)
            mods = e.modifiers()
            if c and mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                c = self.cap_at(x, lay) or c  # (picking, not trimming, even on an edge)
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    w.extend_cap_selection(c)  # Shift: every text from the picked one to this one
                else:
                    w.toggle_cap_sel(c)  # Ctrl: add / take away this one
                self.drag = {"kind": "none"}; return
            if c:
                if ce or c not in w.sel_caps():  # dragging one of several selected moves them all; else pick just this one
                    w.select_cap(c)
                else:
                    others = [g for g in w.sel_caps() if g is not c]
                    w.cap_sel, w.cap_more = c["id"], [g["id"] for g in others]; w.render_details()
                w.push_undo()
                group = [c] if ce else w.sel_caps()
                self.drag = {"kind": "captrim" if ce else "capmove", "side": ce[1] if ce else None, "x": x, "cap": c, "group": group,
                             "orig": (c["start"], c["len"]), "starts": [g["start"] for g in group],
                             "layers": [captions.row(g) for g in group], "row": lay, "f0": w.f, "moved": False}
                return
            w.select_cap(None)
        edge = self.edge_at(x, y)
        if edge:
            seg, side = edge
            c = seg["clip"]
            w.push_undo()
            self.drag = {"kind": "trim", "x": x, "side": side, "clip": c, "orig": (c["in"], c["out"])}
            w.select_clip(c)
            return
        if w.mode == "tl" and self.in_clips(y):  # a click on a clip only selects it (Ctrl / Shift: several)
            seg, _ = self.seg_x(x)
            mods = e.modifiers()
            if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier) and w.sel:
                self.drag = {"kind": "none"}
                w.extend_selection(seg["clip"], range_=bool(mods & Qt.KeyboardModifier.ShiftModifier))
                return
            self.drag = {"kind": "press", "x": x, "clip": seg["clip"]}
            w.select_clip(seg["clip"])
            return
        self.drag = {"kind": "scrub", "resume": resume}
        # no preview-making while you drag: it slowed the frame reader ~1.6x, so it fell behind the mouse and
        # playing again after letting go waited longer (previews already made still show)
        w.previews.hold(True)
        w.set_frame(round(self.tf(x)))  # the frame whose ruler line is nearest

    def hover_cursor(self, x, y):
        """The cursor for where the mouse is: ↔ on an edge, a hand on a clip or text, a pointing finger elsewhere."""
        w = self.win
        edge = self.cap_edge(x, self.layer_at(y)) if self.in_lane(y) else self.edge_at(x, y)
        shape = (Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.OpenHandCursor
                 if (w.mode == "tl" and (self.in_clips(y) or (self.in_lane(y) and self.cap_at(x, self.layer_at(y))))) else Qt.CursorShape.PointingHandCursor)
        self.setCursor(shape)
        # Qt shows a widget's cursor only while it knows the mouse is over that widget, and now and then it loses
        # track (after a drag and drop, a menu or a file window): the strip then kept showing the wrong cursor, e.g.
        # no ↔ on a text's edge. So it's also set on the window itself (Main.eventFilter puts it back off the strip).
        wh = self.window().windowHandle()
        if wh is not None and wh.cursor().shape() != shape:
            wh.setCursor(QCursor(shape))
        self.forced = True

    def enterEvent(self, e):
        super().enterEvent(e)
        if not self.drag:
            self.hover_cursor(e.position().x(), e.position().y())

    def mouseMoveEvent(self, e):
        w = self.win
        x, y = e.position().x(), e.position().y()
        if self.drag and not e.buttons() & Qt.MouseButton.LeftButton:
            # The button is up but the drag never heard it let go (the release went elsewhere: something the press
            # opened, or a drag and drop between windows on Windows). Left as it was, the strip took every move for
            # that drag and stopped showing the edge / hand cursors until something else was clicked. Finish it now.
            self.mouseReleaseEvent(e)
        if not self.drag:
            return self.hover_cursor(x, y)
        d, q = self.drag, w.seq()
        if d["kind"] in ("capmove", "captrim"):
            if not d["moved"] and abs(x - d["x"]) < 4 and (d["kind"] == "captrim" or self.layer_at(y) == d["row"]):
                return  # just a click so far
            d["moved"] = True
            c, (o_start, o_len), grp, df = d["cap"], d["orig"], d["group"], round((x - d["x"]) / self.ppf)
            if d["kind"] == "capmove":  # the one under the mouse snaps; the rest keep their distance; none before frame 1
                st = o_start + df
                a_, b_ = self.cap_snap(st, grp, d["f0"]), self.cap_snap(st + o_len, grp, d["f0"]) - o_len
                st = a_ if a_ != st else b_
                dd = max(st - o_start, -min(d["starts"]))
                dl = self.layer_at(y) - d["row"]  # dragged up or down: onto another row (all of them keep their spacing)
                dl = clamp(dl, 1 - min(d["layers"]), captions.ROWS - max(d["layers"]))
                if any(captions.is_ann(g) for g in grp):  # (annotations keep to their own row, and so do texts moved with them)
                    dl = 0
                for g, s0, l0 in zip(grp, d["starts"], d["layers"]):
                    g["start"] = s0 + dd
                    if dl:
                        captions.set_row(g, l0 + dl)
                w.f = clamp(c["start"], 0, q["total"] - 1)
            elif d["side"] == "in":
                st = clamp(self.cap_snap(o_start + df, grp, d["f0"]), 0, o_start + o_len - 1)
                c["start"], c["len"] = st, o_start + o_len - st; w.f = clamp(st, 0, q["total"] - 1)
            else:
                end = max(o_start + 1, self.cap_snap(o_start + o_len + df, grp, d["f0"]))
                c["len"] = end - o_start; w.f = clamp(end - 1, 0, q["total"] - 1)
            w.viewer.update(); self.update(); w.update_ui(light=True)
            return
        if d["kind"] == "sbar":
            _, tw = self.thumb()
            self.scroll = d["scroll"] + (x - d["x"]) / max(1, self.track_w() - tw) * (q["total"] - self.visible())
            self.clamp_scroll(); self.update(); return
        if d["kind"] == "scrub":
            w.set_frame(round(self.tf(x)))
        elif d["kind"] == "press" and abs(x - d["x"]) > 5:
            d["kind"] = "move"
        if d["kind"] == "move":
            self.insert_at = self.insert_index(x); self.update()
        if d["kind"] == "trim":
            c = d["clip"]; s = w.src_by_id(c["src"]); t = w.cur_tl()
            ds = round((x - d["x"]) / self.ppf * (s["fps"] if s else t["fps"]) * clip_speed(c) / t["fps"])
            if d["side"] == "in":
                c["in"] = clamp(d["orig"][0] + ds, 0, c["out"])
            else:
                c["out"] = clamp(d["orig"][1] + ds, c["in"], (s["frames"] if s else 10 ** 9) - 1)
            w.invalidate()
            seg = next(g for g in w.seq()["segs"] if g.get("clip") is c)
            w.f = seg["start"] if d["side"] == "in" else seg["start"] + seg["len"] - 1  # show the frame being trimmed
            w.refresh()

    def mouseReleaseEvent(self, e):
        w, d = self.win, self.drag
        self.drag = None
        if not d:
            return
        if d["kind"] == "move" and self.insert_at is not None:
            t = w.cur_tl(); frm = t["clips"].index(d["clip"]); to = self.insert_at
            if to > frm:
                to -= 1
            if to != frm:
                w.push_undo()
                t["clips"].insert(to, t["clips"].pop(frm))
                w.edited()
        if d["kind"] == "trim":
            c = d["clip"]
            if (c["in"], c["out"]) == d["orig"]:
                w.cancel_undo()
            else:
                w.edited()
        if d["kind"] == "scrub" and d["resume"]:
            w.play()
        elif d["kind"] == "scrub" and not w.playing:
            w.previews.hold(False)
        if d["kind"] in ("capmove", "captrim"):
            if not d["moved"]:
                w.cancel_undo()
                if d["kind"] == "capmove" and len(d["group"]) > 1:
                    w.select_cap(d["cap"])  # a click without a drag picks just that one
            else:
                w.changed(); w.render_details()
        self.insert_at = None
        self.update()
        if self.rect().contains(e.position().toPoint()):
            self.hover_cursor(e.position().x(), e.position().y())  # (what's under the mouse now)

    def mouseDoubleClickEvent(self, e):
        w = self.win
        x, y = e.position().x(), e.position().y()
        if self.in_lane(y) and w.seq()["total"]:
            c = self.cap_at(x, self.layer_at(y))
            if c and not captions.is_ann(c):  # a text: type in it (new texts: keys 1-4)
                w.focus_caption_text()
            return
        if w.mode != "tl" or not self.in_clips(e.position().y()) or not w.seq()["total"]:
            return
        seg, f = self.seg_x(e.position().x())
        if seg["src"]:
            w.open_clip_source(seg, f)

    def wheelEvent(self, e):
        self.wheel(e, e.position().x())

    def wheel(self, e, x):
        """Wheel: stretch / shrink the timeline around x (Shift: slide along it). Also from the picture (around the playhead)."""
        q = self.win.seq()
        if not q["total"]:
            return
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.scroll -= dy / self.ppf * 0.5
        else:
            f = self.tf(x)
            self.ppf = clamp(self.ppf * math.pow(1.0015, dy), self.fit_ppf(), 60)
            self.auto = self.ppf <= self.fit_ppf() * 1.0001
            self.zoom = None if self.auto else self.ppf  # kept when you show another source or timeline
            self.scroll = f - (x - self.PADX) / self.ppf
        self.clamp_scroll(); self.update()

    # sources dragged from the list (or files from Explorer) onto the strip
    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat("application/x-kfn-src") or e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat("application/x-kfn-src"):
            if self.win.mode != "tl":
                self.win.show_timeline()
            self.insert_at = self.insert_index(e.position().x()) if self.win.seq()["total"] else 0
            self.update(); e.acceptProposedAction()
        elif e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.insert_at = None; self.update()

    def dropEvent(self, e):
        at, self.insert_at = self.insert_at, None
        md = e.mimeData()
        if md.hasFormat("application/x-kfn-src"):
            ids = bytes(md.data("application/x-kfn-src")).decode().split(",")
            self.win.add_clips([s for s in (self.win.src_by_id(i) for i in ids) if s], at if at is not None else "end")
        elif md.hasUrls():
            added = self.win.add_files([u.toLocalFile() for u in md.urls()])
            if added:
                self.win.add_clips(added, "end")
        self.update()


HELP_SECTIONS = [
    ("Playback", [("Space", "Play / pause"), ("J · K · L", "Back · stop · forward"), ("← →", "Step a frame (Shift = 10)"),
                  ("↑ ↓", "Back / forward 2 seconds"), ("Page Up · Page Down", "Previous / next cut"), ("Drag on picture", "Scrub"), ("Home · End", "Start / end"),
                  ("I · O · U", "In · out · clear"), ("- · =", "Slower / faster preview"), ("Tab", "Source ⇄ timeline")]),
    ("View", [("Wheel on the strip or picture", "Stretch / shrink the timeline"), ("Shift + wheel", "Slide along it (or drag the bar under it)"),
              ("\\", "Show the whole timeline again"), ("P · Shift+P", "Show / hide the Details panel · the Sources pane"),
              ("Double-click a source", "View it (a click only picks it)"),
              ("Double-click a timeline", "View it (a click only picks where Insert / Append add)"), ("Double-click a clip in Timelines", "View its source with In / Out marked as in the timeline"),
              ("Drag the line beside Sources / Details", "Make that pane wider or narrower (double-click: back)"),
              ("Ctrl / Shift+click sources", "Pick several: drag them onto a timeline, or press A/B to compare two"), ("Shift+M", "Flip the preview only (never exported)")]),
    ("Editing", [("E", "Add the source (its in–out) to the end"), ("Shift+E", "Insert it after the current clip"),
                 ("Q · W", "Trim the clip's start · end to the playhead"), ("S", "Split the clip (or the selected text) at the playhead"),
                 ("Delete", "Remove the selected clip or text (in Sources: the selected videos)"), ("Ctrl+D", "Duplicate the selected clip or text"),
                 ("Alt+← →", "Move the selected clip"), ("M", "Mirror the selected timeline clip (exported mirrored)"),
                 ("Speed menu", "Speed of the selected clip, 10%–400% (exported too)"),
                 ("1 · 2 · 3 · 4", "Add text on that row over the In–Out range (none set: at the playhead)"),
                 ("A", "Add an annotation over the In–Out range, then draw on the picture (tools in Details)"),
                 ("Esc", "Deselect everything (clips, texts, annotations), also while typing a text"),
                 ("Ctrl / Shift+click text", "Add a text to the selection / select every text in between (to move them together)"), ("Double-click clip", "Open its source at that frame, with In / Out marked where the clip starts and ends"),
                 ("Ctrl+Z · Ctrl+Y", "Undo · redo")]),
    ("Project", [("Ctrl+S · Ctrl+Shift+S", "Save · save as"), ("Ctrl+O", "Open a project (.kfn, or a Keyframe Pro .kpro2)"),
                 ("Ctrl+E", "Export"), ("Ctrl+Shift+E", "Quick export the In–Out range (pick a name, usual settings)"), ("Ctrl+C / Ctrl+V", "Copy the selected clips or texts / paste them (or add videos copied in Explorer)"),
                 ("Ctrl / Shift + click clips", "Select several (on the strip or in the Timelines list)"),
                 ("Right-click a source", "Relink a moved file · remove it")]),
]


class Help(QWidget):
    """The shortcuts, over the whole window. A click, Esc or ? closes it."""

    def __init__(self, win):
        super().__init__(win)
        self.hide()
        lay = QVBoxLayout(self); lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = QFrame(); card.setObjectName("help"); card.setMaximumWidth(980)
        cl = QVBoxLayout(card); cl.setContentsMargins(24, 18, 24, 18)
        t = QLabel("How it works"); t.setStyleSheet("font-size: 18px; font-weight: 600;"); cl.addWidget(t)
        intro = QLabel("Add videos → they appear under <b>Sources</b>. Click one to view it, set In / Out (I, O), press <b>E</b> to add that "
                       "piece to the timeline. Or drag a source onto the timeline strip. Drag clips to reorder, drag their edges to trim. "
                       "<b>Project ▸ Export</b> writes a movie; <b>Ctrl+S</b> saves the project.")
        intro.setWordWrap(True); intro.setObjectName("dim"); cl.addWidget(intro)
        cols = QHBoxLayout(); cols.setSpacing(32)
        for group in (HELP_SECTIONS[:2], HELP_SECTIONS[2:]):
            html = ""
            for name, rows in group:
                html += f"<h4 style='color:{C['accent']}; margin: 10px 0 4px'>{name}</h4><table cellspacing='0' cellpadding='2'>"
                html += "".join(f"<tr><td style='color:#fff; padding-right:14px; white-space:nowrap'>{k}</td><td style='color:{C['dim']}'>{v}</td></tr>"
                                for k, v in rows) + "</table>"
            lab = QLabel(html); lab.setTextFormat(Qt.TextFormat.RichText); lab.setAlignment(Qt.AlignmentFlag.AlignTop)
            cols.addWidget(lab, 1)
        cl.addLayout(cols)
        lay.addWidget(card)

    def paintEvent(self, e):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 170))

    def open(self):
        self.setGeometry(self.parentWidget().rect()); self.show(); self.raise_(); self.setFocus()

    def mousePressEvent(self, e):
        self.hide()


class TimelineTree(QTreeWidget):
    """The timelines, each unfolding into its clips. Click a clip to select it; drag clips up or down to reorder."""
    ROLE_CLIP = Qt.ItemDataRole.UserRole + 1

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setHeaderHidden(True); self.setIndentation(22); self.setExpandsOnDoubleClick(False)
        # clips are dragged within the list to reorder them; sources from the Sources list can be dropped on too
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop); self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)  # Ctrl / Shift: several clips
        self.itemSelectionChanged.connect(self.one_timeline)

    def selectionCommand(self, index, event=None):
        """A timeline's name is picked on its own, even with Ctrl / Shift (several are for clips only)."""
        it = self.itemFromIndex(index)
        if it is not None and it.parent() is None:
            from PySide6.QtCore import QItemSelectionModel
            return QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        return super().selectionCommand(index, event)

    def one_timeline(self):
        """Clips picked with Ctrl / Shift: no timeline name picked with them (a Shift range across timelines)."""
        picked = self.selectedItems()
        if any(i.parent() is not None for i in picked):
            names = [i for i in picked if i.parent() is None]
            if names:
                self.blockSignals(True)
                for i in names:
                    i.setSelected(False)
                self.blockSignals(False)

    def startDrag(self, actions):  # (clips dragged up or down in the list)
        super().startDrag(actions)
        end_mouse_grab(self)

    def mouseDoubleClickEvent(self, e):
        """Double-clicks are handled here, by the row under the mouse. (Qt's own double-click counts only if both
        clicks land on the same row object, but the first click can redraw the list, picking a clip or a timeline,
        so the second one landed on a new copy of the row and nothing happened.)"""
        if e.button() == Qt.MouseButton.LeftButton:
            it = self.itemAt(e.position().toPoint())
            if it is not None:
                e.accept(); self.win.tl_item_double_clicked(it)
                return
        super().mouseDoubleClickEvent(e)

    def drawBranches(self, p, rect, index):  # a big arrow, so it's clear a timeline unfolds
        it = self.itemFromIndex(index)
        if it is None or it.parent() is not None or it.childCount() == 0:
            return
        p.save(); p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QColor("#b9bcc4")); p.setPen(Qt.PenStyle.NoPen)
        cx, cy = rect.right() - 11, rect.top() + 17
        pts = ([QPointF(cx - 6, cy - 4), QPointF(cx + 6, cy - 4), QPointF(cx, cy + 4)] if it.isExpanded()
               else [QPointF(cx - 4, cy - 6), QPointF(cx + 4, cy), QPointF(cx - 4, cy + 6)])
        p.drawPolygon(QPolygonF(pts)); p.restore()

    def mousePressEvent(self, e):  # anywhere left of the text on a timeline row toggles it
        it = self.itemAt(e.position().toPoint())
        if it is not None and it.parent() is None and it.childCount() and e.position().x() < self.indentation():
            it.setExpanded(not it.isExpanded()); return
        super().mousePressEvent(e)

    def where(self, e):
        """(timeline id, index) a dragged clip would land at, or None."""
        it = self.itemAt(e.position().toPoint())
        if it is None:
            return None
        if it.parent() is None:
            return it.data(0, Qt.ItemDataRole.UserRole), 0
        r = self.visualItemRect(it)
        i = it.parent().indexOfChild(it) + (1 if e.position().y() > r.center().y() else 0)
        return it.parent().data(0, Qt.ItemDataRole.UserRole), i

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat("application/x-kfn-src"):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat("application/x-kfn-src"):  # sources: onto a timeline (its end) or between its clips
            super().dragMoveEvent(e)
            if self.where(e):
                e.setDropAction(Qt.DropAction.CopyAction); e.accept()
            else:
                e.ignore()
            return
        src = self.currentItem()
        to = self.where(e)
        if e.source() is self and src is not None and src.parent() is not None and to and to[0] == src.parent().data(0, Qt.ItemDataRole.UserRole):
            super().dragMoveEvent(e); e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasFormat("application/x-kfn-src"):
            to = self.where(e); it = self.itemAt(e.position().toPoint())
            e.setDropAction(Qt.DropAction.IgnoreAction); e.accept()
            if to:
                ids = bytes(md.data("application/x-kfn-src")).decode().split(",")
                self.win.add_to_timeline(to[0], [x for x in ids if x], "end" if it is not None and it.parent() is None else to[1])
            return
        src, to = self.currentItem(), self.where(e)
        e.setDropAction(Qt.DropAction.IgnoreAction); e.accept()  # the window does the move, then redraws the list
        if src is None or src.parent() is None or not to or to[0] != src.parent().data(0, Qt.ItemDataRole.UserRole):
            return
        self.win.move_clip_to(to[0], src.parent().indexOfChild(src), to[1])


class RowLook(QStyledItemDelegate):
    """How a row of the Timelines list is drawn: a colour square (clips), the name, and the details below it in
    small dim text. Painted, not a widget per row: with a few hundred clips, building those widgets made every
    redraw of the list (on most clicks) take a fraction of a second."""
    TITLE, SUB, COLOR = Qt.ItemDataRole.UserRole + 2, Qt.ItemDataRole.UserRole + 3, Qt.ItemDataRole.UserRole + 4

    def paint(self, p, opt, index):
        o = QStyleOptionViewItem(opt); self.initStyleOption(o, index); o.text = ""
        (o.widget.style() if o.widget else QApplication.style()).drawControl(QStyle.ControlElement.CE_ItemViewItem, o, p, o.widget)
        r = opt.rect; x = r.left() + 7
        color = index.data(self.COLOR)
        p.save(); p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if color:
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(color)); p.drawRoundedRect(QRectF(x, r.top() + 9, 9, 9), 2, 2); x += 15
        f = QFont(opt.font); fm = QFontMetrics(f); w = max(10, r.right() - x - 8)
        p.setFont(f); p.setPen(QColor(C["text"]))
        p.drawText(QRect(x, r.top() + 5, w, fm.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   fm.elidedText(str(index.data(self.TITLE) or ""), Qt.TextElideMode.ElideRight, w))
        f2 = QFont(opt.font); f2.setPixelSize(11); fm2 = QFontMetrics(f2)
        p.setFont(f2); p.setPen(QColor(C["dim"]))
        p.drawText(QRect(x, r.top() + 6 + fm.height(), w, fm2.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   fm2.elidedText(str(index.data(self.SUB) or ""), Qt.TextElideMode.ElideRight, w))
        p.restore()

    def sizeHint(self, opt, index):
        f2 = QFont(opt.font); f2.setPixelSize(11)
        return QSize(100, 5 + QFontMetrics(opt.font).height() + 1 + QFontMetrics(f2).height() + 5)


class CapText(QPlainTextEdit):
    """A text's words in Details: Enter starts a new line; Esc is done (the keys go back to the player) and
    deselects it. A click on the picture or the strip is done too, keeping it picked."""

    def __init__(self, text, win):
        super().__init__(text)
        self.win = win

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):  # (also with Shift)
            self.textCursor().insertText("\n")  # a real new line (Shift+Enter would make Qt's soft line break)
            return
        if e.key() == Qt.Key.Key_Escape:  # done typing, and nothing picked (as Esc does everywhere else)
            self.win.viewer.setFocus()
            QTimer.singleShot(0, self.win.deselect_all)  # (after this key: it rebuilds Details, this box with it)
            return
        super().keyPressEvent(e)


class PathBox(QPlainTextEdit):
    """A file's path (or name) in Details: wrapped to the panel's width (anywhere, as paths have no spaces to break
    at), and selectable so it can be copied (drag over it, or double-click, then Ctrl+C; right-click > Copy)."""

    def __init__(self, path, dim=True):
        super().__init__(path)
        self.setReadOnly(True); self.setObjectName("path")
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("QPlainTextEdit#path { background: transparent; border: none; padding: 0;"
                           + (f" color: {C['dim']};" if dim else "") + " }")
        self.document().setDocumentMargin(0)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().Policy.Fixed)
        self.setMinimumWidth(20)
        self.fit()

    def fit(self):
        """As tall as its lines at this width: wrapped the way the box wraps them (Qt's own text layout)."""
        w = max(20, self.viewport().width() - 2)
        lay = QTextLayout(self.toPlainText(), self.font())
        opt = QTextOption(); opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere); lay.setTextOption(opt)
        lay.beginLayout(); n = 0
        while True:
            line = lay.createLine()
            if not line.isValid():
                break
            line.setLineWidth(w); n += 1
        lay.endLayout()
        self.setFixedHeight(max(1, n) * self.fontMetrics().lineSpacing() + 4)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self.fit()


class SourceRow(QWidget):
    """One source in the list: its colour, name and size. (Clicks and drags go to the list; remove with Delete or right-click.)"""

    def __init__(self, win, s, i, tag, info):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(10, 5, 8, 5); lay.setSpacing(6)
        chip = QLabel(); chip.setFixedSize(9, 9)
        chip.setStyleSheet(f"background: {(src_color(i, 0.5) if not s.get('missing') else QColor('#a33')).name()}; border-radius: 2px;")
        text = QVBoxLayout(); text.setSpacing(1); text.setContentsMargins(0, 0, 0, 0)
        name = QLabel(f"{tag}{s['name']}"); name.setStyleSheet("color: #ff8080;" if s.get("missing") else "")
        sub = QLabel(info); sub.setStyleSheet(f"color: {C['dim']}; font-size: 11px;")
        text.addWidget(name); text.addWidget(sub)
        lay.addWidget(chip, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft); lay.addLayout(text, 1)
        self.name = name
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class SourceList(QListWidget):
    """Sources; drag them onto the timeline strip."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def startDrag(self, actions):
        ids = [self.item(r).data(Qt.ItemDataRole.UserRole) for r in sorted(self.row(i) for i in self.selectedItems())]  # in list order
        if not ids:
            return
        md = self.model().mimeData(self.selectedIndexes())
        md.setData("application/x-kfn-src", ",".join(ids).encode())
        drag = QDrag(self); drag.setMimeData(md); drag.exec(Qt.DropAction.CopyAction)
        end_mouse_grab(self)


# ====================================================================================== export dialog
# Export quality: x264 level (crf), lower = better and bigger. Standard is also what Quick export uses.
QUALITIES = (("Best (big file)", 14), ("High", 18), ("Standard", 22), ("Low", 26))
STANDARD_CRF = 22


class ExportDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        q = win.seq()
        owner = win.cur_tl()["name"] if win.mode == "tl" else Path(win.src_by_id(win.src_id)["name"]).stem
        self.setWindowTitle(f"Export {'timeline' if win.mode == 'tl' else 'source'} “{owner}”")
        f = QFormLayout(self)
        self.fmt = QComboBox(); self.fmt.addItems(["MP4 movie", "MP3 sound only", "WAV sound only"])
        self.w = num_box(); self.w.setRange(16, 16384); self.w.setValue(q["w"] or 1920)
        self.h = num_box(); self.h.setRange(16, 16384); self.h.setValue(q["h"] or 1080)
        size = QHBoxLayout(); size.addWidget(self.w); size.addWidget(QLabel("×")); size.addWidget(self.h)
        fw, fh = q["w"] or 1920, q["h"] or 1080
        for pct in (100, 50, 25):  # quick sizes (kept even, as video needs)
            b = QPushButton(f"{pct}%"); b.setFixedWidth(56)
            b.clicked.connect(lambda _=False, k=pct / 100: (self.w.setValue(max(16, round(fw * k / 2) * 2)), self.h.setValue(max(16, round(fh * k / 2) * 2))))
            size.addWidget(b)
        self.fps = QComboBox()
        rates = [12, 15, 23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60]
        if q["fps"] not in rates:
            rates.append(q["fps"])
        for r in rates:
            self.fps.addItem(f"{r:g} fps", r)
        self.fps.setCurrentIndex(rates.index(q["fps"]))
        self.quality = QComboBox()
        for name, crf in QUALITIES:
            self.quality.addItem(name, crf)
        self.quality.setCurrentIndex(2)  # Standard
        self.speed = QComboBox()
        for name, v in (("Normal — CPU, quick packing, smallest file", "normal"), ("Normal — GPU, loose packing, biggest file", "fast"),
                        ("Slow — CPU, careful packing, medium file", "small")):
            self.speed.addItem(name, v)
        self.scrub = QCheckBox("Scrub-friendly (keyframe every 6 frames)")
        self.audio = QCheckBox("Include audio"); self.audio.setChecked(any(s["src"] and s["src"].get("audio") for s in q["segs"]))
        ncap = sum(1 for c in win.caps() if c["start"] < q["total"] and str(c.get("text") or "").strip()) if win.mode == "tl" else 0
        self.text = QCheckBox(f"Include captions ({ncap})"); self.text.setChecked(win.caps_on)  # what you see: only if Text is on
        nann = sum(1 for c in win.caps() if captions.is_ann(c) and c.get("marks") and c["start"] < q["total"]) if win.mode == "tl" else 0
        self.anns = QCheckBox(f"Include annotations ({nann})"); self.anns.setChecked(win.anns_on)  # (only if Annotate is on)
        self.path = QLineEdit(str(Path(win.export_dir()) / f"{owner}.mp4"))
        browse = QPushButton("Browse…"); browse.clicked.connect(self.browse)
        pr = QHBoxLayout(); pr.addWidget(self.path); pr.addWidget(browse)
        for label, wdg in (("Format", self.fmt), ("Resolution", size), ("Frame rate", self.fps), ("Quality", self.quality),
                           ("Speed", self.speed), ("Scrubbing", self.scrub), ("Sound", self.audio), ("Text", self.text), ("Drawings", self.anns), ("Save to", pr)):
            f.addRow(label, wdg)
        if not ncap:
            f.setRowVisible(self.text, False)
        if not nann:
            f.setRowVisible(self.anns, False)
        self.bar = QProgressBar(); self.bar.setRange(0, 1000); self.bar.hide()
        self.status = QLabel(""); self.status.setObjectName("dim"); self.status.setWordWrap(True)
        f.addRow(self.bar); f.addRow(self.status)
        row = QHBoxLayout(); row.addStretch()
        self.cancel = QPushButton("Cancel"); self.cancel.clicked.connect(self.on_cancel)
        self.go = QPushButton("Export"); self.go.setObjectName("primary"); self.go.clicked.connect(self.run)
        row.addWidget(self.cancel); row.addWidget(self.go)
        f.addRow(row)
        self.fmt.currentIndexChanged.connect(self.on_format)
        for b in self.findChildren(QPushButton):  # Enter in a number box just takes the number; it mustn't "click" 100%
            b.setAutoDefault(False); b.setDefault(False)
        self.job = None
        self.timer = QTimer(self); self.timer.timeout.connect(self.poll)

    def ext(self):
        return [".mp4", ".mp3", ".wav"][self.fmt.currentIndex()]

    def on_format(self):
        sound = self.fmt.currentIndex() > 0
        for wdg in (self.w, self.h, self.fps, self.quality, self.speed, self.scrub, self.audio, self.text, self.anns):
            wdg.setEnabled(not sound)
        self.path.setText(str(Path(self.path.text()).with_suffix(self.ext())))

    def browse(self):
        p, _ = self.win.ask_file(QFileDialog.getSaveFileName, self, "Export", self.path.text(), f"*{self.ext()}")
        if p:
            self.path.setText(p)

    def run(self):
        w = self.win
        F = self.fps.currentData()
        try:  # (a missing video stops it here: say so, rather than nothing happening)
            spec = {"out": self.path.text(), "fps": F, "width": self.w.value(), "height": self.h.value(),
                    "crf": self.quality.currentData(), "audio": self.audio.isChecked(), "speed": self.speed.currentData(),
                    "scrub": self.scrub.isChecked(), "segments": w.export_segments(F),
                    "format": ["mp4", "mp3", "wav"][self.fmt.currentIndex()]}
            if spec["format"] == "mp4" and w.mode == "tl" and (self.text.isChecked() or self.anns.isChecked()):
                t, q = w.cur_tl(), w.seq()
                spec["captions"] = ((captions.ann_pictures([c for c in w.caps() if captions.is_ann(c)], spec["width"], spec["height"],
                                                           t["width"], t["height"], q["fps"], q["total"]) if self.anns.isChecked() else [])
                                    + (captions.export_pictures(w.caps(), spec["width"], spec["height"], t["width"], t["height"], q["fps"], q["total"])
                                       if self.text.isChecked() else []))
            self.job = export.export_job(spec)
        except Exception as e:
            self.status.setText(str(e)); return
        QSettings().setValue("exportDir", str(Path(self.path.text()).parent))
        self.go.setEnabled(False); self.bar.show(); self.status.setText("Exporting…")
        self.timer.start(300)

    def poll(self):
        j = self.job
        self.bar.setValue(int(j.progress * 1000))
        if j.state == "running":
            self.status.setText(f"Exporting… {round(j.progress * 100)}%"); return
        self.timer.stop()
        if j.state == "done":
            self.win.toast(f"Saved {Path(j.final).name}" + (f" — {j.note}" if j.note else ""))
            self.accept()
        elif j.state == "cancelled":
            self.reject()
        else:
            self.status.setText("Export failed:\n" + j.error); self.go.setEnabled(True)

    def on_cancel(self):
        if self.job and self.job.state == "running":
            self.job.cancel()
        else:
            self.reject()


# ====================================================================================== main window
class Main(QMainWindow):
    # The clip picked (its id). Setting it forgets the other clips picked with Ctrl / Shift (set_selection sets
    # them again after it): they belonged to that pick, and came back when that clip was later clicked on its own.
    @property
    def sel(self):
        return getattr(self, "_sel", None)

    @sel.setter
    def sel(self, v):
        self._sel = v; self._more_for = None

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP)
        self.resize(1600, 950)
        self.settings = QSettings()
        self.bridge = Bridge()
        self.bridge.frame_ready.connect(self.on_frame)
        # frames held in RAM: up to 8 GB (≈ 55 s of 1080p), less when the PC is short of free memory (see check_ram)
        self.ram_max = int(self.settings.value("ramMB", 8192)) * 1024 * 1024
        self.engine = frames.Engine(self.ram_target(0) or self.ram_max, on_frame=lambda s, f: self.bridge.frame_ready.emit(s, f),
                                    max_size=monitor_size())
        QApplication.instance().screenAdded.connect(lambda _s: setattr(self.engine, "max_size", monitor_size()))  # (for videos opened after)
        self.previews = previews.Previews(CACHE_DIR, on_ready=lambda s: self.bridge.frame_ready.emit(s, -1))
        self.away = self.let_go_files = False  # (see app_state)
        QApplication.instance().applicationStateChanged.connect(self.app_state)
        self.sound = audio.Player()
        if "--no-sound" in sys.argv:
            self.sound.ok, self.sound.why = False, "turned off (--no-sound)"
        else:  # look up the sound outputs once now (slow on Windows: ~100 ms), not when play is first pressed
            QTimer.singleShot(400, self.sound.available)
        self.sound.volume = float(self.settings.value("volume", 0.8)); self.sound.muted = self.settings.value("muted", "false") == "true"
        self.sound_clock = False  # while sound plays, the picture follows its clock
        # the project (saved) and the session (not)
        self.P = {"sources": [], "timelines": [], "current": None, "path": None, "base": 1}
        self.mode, self.src_id, self.f, self.sel = "tl", None, 0, None
        self.keep = {"tl": {}, "src": {}, "ab": 0}
        self.playing, self.dir, self.speed, self.loop = False, 1, 1.0, "loop"
        self.preroll = None  # while getting a head start before playing: when it began
        self.preroll_max = 1.5
        self.report = None   # what went wrong during this playback, for log.txt (log_playback)
        self.cadence = pacing.Cadence()  # during playback, which frame each screen refresh shows
        self.vsync_on = USE_VSYNC or OS_VBLANK  # off again if this PC's refreshes turn out not to be paced
        self.view_flip, self.saved = False, True
        self.caps_on = self.settings.value("caps", "false") == "true"
        self.anns_on = self.settings.value("anns", "false") == "true"
        # the annotation tools' last choices
        self.ann_tool = self.settings.value("annTool", "pen")
        self.ann_color = self.settings.value("annColor", captions.COLORS[0])
        try:
            self.ann_w = clamp(int(self.settings.value("annWidth", 1)), 0, len(captions.WIDTHS) - 1)
        except (TypeError, ValueError):
            self.ann_w = 1
        self.cap_sel, self.cap_more, self.cap_style = None, [], {}
        self.removed = {}  # sources taken out of the project, by id (undo brings them back)
        self.waiting = set()  # (source id, frame) the picture on screen is waiting for
        self.ab = None  # A/B compare: {"a", "b" (source ids), "layout": "side" / "wipe", "wipe" (0-1), "rIn", "rOut"}  # the caption in Details, others picked with Ctrl+click, last look per row
        self.undo, self.redo = [], []
        self._seq = None
        self.clock = QElapsedTimer()
        self.timer = QTimer(self); self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick); self.timer.setInterval(2)
        self.fill_timer = QTimer(self); self.fill_timer.setSingleShot(True); self.fill_timer.setInterval(300)
        self.fill_timer.timeout.connect(self.fill_cache)
        self.strip_dirty = False
        self.build_ui()
        self.setAcceptDrops(True)
        QApplication.instance().installEventFilter(self)
        self.render_panels(); self.update_title()  # every start is a fresh, empty project
        try:
            (CACHE_DIR / "session.json").unlink()  # (left over from when the last session came back by itself)
        except OSError:
            pass

    # ---------------------------------------------------------------- UI
    def build_ui(self):
        root = QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        lay = QVBoxLayout(root); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        # top bar
        top = QWidget(); top.setObjectName("panel"); tl = QHBoxLayout(top); tl.setContentsMargins(8, 6, 8, 6); tl.setSpacing(6)
        self.left_btn = QPushButton("Sources"); self.left_btn.setCheckable(True); self.left_btn.setChecked(True)
        self.left_btn.toggled.connect(lambda on: (self.left.setVisible(on), self.left_edge.setVisible(on)))
        add = QPushButton("Add video"); add.clicked.connect(self.add_videos)
        proj = QPushButton("Project ▾"); proj.setObjectName("menu_btn"); menu = QMenu(self)
        for text, key, fn in (("New project", None, self.new_project), ("Open", "Ctrl+O", self.open_project), (None, None, None),
                              ("Save", "Ctrl+S", lambda: self.save_project(False)), ("Save as", "Ctrl+Shift+S", lambda: self.save_project(True)),
                              ("Save as kpro2", None, self.save_kpro2), (None, None, None), ("Export", "Ctrl+E", self.open_export), (None, None, None), ("Quit", None, self.close)):
            if text is None:
                menu.addSeparator(); continue
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key)); a.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut); self.addAction(a)
            a.triggered.connect(fn); menu.addAction(a)
        proj.setMenu(menu)
        qx = QAction("Quick export", self); qx.setShortcut(QKeySequence("Ctrl+Shift+E"))  # (the button at the top; not in the menu)
        qx.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut); qx.triggered.connect(lambda: self.quick_export("mp4")); self.addAction(qx)
        self.quick_btn = QPushButton("Quick export ▾"); self.quick_btn.setObjectName("menu_btn"); self.quick_btn.setEnabled(False)
        qm = QMenu(self.quick_btn)
        qm.addAction("MP4", lambda: self.quick_export("mp4")).setToolTip("The timeline's resolution and frame rate, Standard quality, with sound")
        qm.addAction("GIF", lambda: self.quick_export("gif"))
        qm.setToolTipsVisible(True); self.quick_btn.setMenu(qm)
        self.quick_btn.setToolTip("Export the In–Out range with the usual settings; you pick the folder and name.\n"
                                  "MP4 (Ctrl+Shift+E): the timeline's resolution and frame rate, Standard quality, with sound.\n"
                                  "GIF: about 16 fps, timed to play at real speed in Excel and PowerPoint, 480 px wide, looping, no sound.\n"
                                  "Text is included if it's shown. Set In and Out first (I / O).")
        self.proj_name = QLabel("Untitled"); self.proj_name.setObjectName("dim")
        self.prev_speed = QComboBox()
        for v in PREVIEW_SPEEDS:
            self.prev_speed.addItem({0.25: "¼×", 0.5: "½×", 1: "1×", 1.5: "1.5×", 2: "2×", 4: "4×"}[v], v)
        self.prev_speed.setCurrentIndex(2); self.prev_speed.currentIndexChanged.connect(lambda: self.set_speed(self.prev_speed.currentData()))
        self.flip_btn = QPushButton("Flip"); self.flip_btn.setCheckable(True)
        self.flip_btn.toggled.connect(lambda on: (setattr(self, "view_flip", on), self.viewer.update()))
        self.ab_btn = QPushButton("A/B"); self.ab_btn.setCheckable(True)
        self.ab_btn.setToolTip("Compare two sources: pick two in Sources (Ctrl+click) and press A/B — or press it to pair the one on screen with the next")
        self.ab_btn.clicked.connect(lambda: (self.toggle_ab(), self.ab_btn.setChecked(self.mode == "ab")))
        self.ab_layout = QComboBox(); self.ab_layout.addItem("Side by side", "side"); self.ab_layout.addItem("Wipe", "wipe")
        self.ab_layout.setToolTip("How A and B are shown"); self.ab_layout.activated.connect(lambda i: self.set_ab_layout(self.ab_layout.itemData(i)))
        self.details_btn = QPushButton("Details"); self.details_btn.setCheckable(True); self.details_btn.setChecked(True)
        self.details_btn.toggled.connect(lambda on: (self.right.setVisible(on), self.right_edge.setVisible(on)))
        for wdg in (self.left_btn, add, sep(), self.quick_btn, proj, self.proj_name):  # (the app's name is in the window's title bar)
            tl.addWidget(wdg)
        tl.addStretch()
        pl = QLabel("Preview"); pl.setObjectName("dim")
        self.help_btn = QPushButton("?"); self.help_btn.setToolTip("Shortcuts (?)"); self.help_btn.setFixedWidth(30)
        self.help_btn.clicked.connect(lambda: self.help.open())
        # top right, after Details: the frames held in RAM
        self.ram_lbl = QLabel(""); self.ram_lbl.setObjectName("dim"); self.ram_lbl.setToolTip("Frames held in memory")
        for wdg in (pl, self.prev_speed, self.flip_btn, self.ab_btn, self.ab_layout, sep(),
                    self.details_btn, self.ram_lbl, self.help_btn):
            tl.addWidget(wdg)
        lay.addWidget(top)
        # middle: lists | viewer | details
        mid = QWidget(); ml = QHBoxLayout(mid); ml.setContentsMargins(0, 0, 0, 0); ml.setSpacing(0)
        self.left = QWidget(); self.left.setObjectName("panel"); self.left.setFixedWidth(250); ll = QVBoxLayout(self.left); ll.setContentsMargins(0, 0, 0, 0); ll.setSpacing(0)
        h = QLabel("SOURCES"); h.setObjectName("h3"); ll.addWidget(h)
        self.src_list = SourceList(self)  # a click picks a source; a double-click views it
        self.src_list.itemDoubleClicked.connect(lambda it: self.open_source(self.src_by_id(it.data(Qt.ItemDataRole.UserRole))))
        self.src_list.itemClicked.connect(  # a click shows it in Details (Ctrl / Shift: the one clicked last)
            lambda it: self.after_click(lambda sid=it.data(Qt.ItemDataRole.UserRole): self.list_focus("src", sid)))
        self.src_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.src_list.customContextMenuRequested.connect(self.src_menu)
        lsplit = QSplitter(Qt.Orientation.Vertical); lsplit.setObjectName("lsplit"); lsplit.setHandleWidth(7); lsplit.setChildrenCollapsible(False)
        a = QWidget(); al = QVBoxLayout(a); al.setContentsMargins(0, 0, 0, 0); al.addWidget(self.src_list)
        b = QWidget(); bl = QVBoxLayout(b); bl.setContentsMargins(0, 0, 0, 0); bl.setSpacing(0)
        th = QHBoxLayout(); th.setContentsMargins(0, 0, 8, 0); lab = QLabel("TIMELINES"); lab.setObjectName("h3"); th.addWidget(lab); th.addStretch()
        newt = QPushButton("+ New"); newt.clicked.connect(self.new_timeline_clicked); th.addWidget(newt); bl.addLayout(th)
        self.tl_list = TimelineTree(self); self.tl_list.itemClicked.connect(self.tl_item_clicked)
        self.tl_list.setItemDelegate(RowLook(self.tl_list))
        # (double-clicks: TimelineTree.mouseDoubleClickEvent)
        self.tl_list.itemExpanded.connect(lambda it: self.remember_open(it, True)); self.tl_list.itemCollapsed.connect(lambda it: self.remember_open(it, False))
        self.tl_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.tl_list.customContextMenuRequested.connect(self.tl_menu)
        bl.addWidget(self.tl_list)
        lsplit.addWidget(a); lsplit.addWidget(b); lsplit.setSizes([400, 260]); ll.addWidget(lsplit)
        self.viewer = Viewer(self)
        self.right = QWidget(); self.right.setObjectName("panel"); self.right.setFixedWidth(260); self.right_lay = QVBoxLayout(self.right); self.right_lay.setContentsMargins(10, 4, 10, 10)
        # the lines between the panes: drag one to make Sources / Details wider or narrower (remembered; double-click: back)
        self.left.setFixedWidth(self.pane_width("left", 250)); self.right.setFixedWidth(self.pane_width("right", 260))
        self.left_edge, self.right_edge = PaneEdge(self, self.left, "left", 250), PaneEdge(self, self.right, "right", 260)
        for wdg, k in ((self.left, 0), (self.left_edge, 0), (self.viewer, 1), (self.right_edge, 0), (self.right, 0)):
            ml.addWidget(wdg, k)
        lay.addWidget(mid, 1)
        # bottom: transport + strip
        bottom = QWidget(); bottom.setObjectName("panel"); self.bottom = bottom
        bl2 = QVBoxLayout(bottom); bl2.setContentsMargins(0, 0, 0, 0); bl2.setSpacing(0)
        tr = QHBoxLayout(); tr.setContentsMargins(8, 6, 8, 4); tr.setSpacing(4)

        def b_(text, tip, fn, w=None):
            x = QPushButton(text); x.setToolTip(tip); x.clicked.connect(fn)
            if w:
                x.setFixedWidth(w)
            return x
        self.b_play = b_("", "Play / pause (Space)", lambda: self.pause() if self.playing and self.dir > 0 else self.play(1), 30)
        self.b_rev = b_("", "Play backwards (J)", lambda: self.pause() if self.playing and self.dir < 0 else self.play(-1), 30)
        self.b_rev.setCheckable(True)  # lit while playing backwards
        self.b_loop = b_("", "Loop mode", self.cycle_loop, 30)
        b_first = b_("", "Start / in point (Home)", lambda: self.set_frame(self.range()[0]), 30)
        b_prev = b_("", "Previous frame (←)", lambda: self.set_frame(self.f - 1), 30)
        b_next = b_("", "Next frame (→)", lambda: self.set_frame(self.f + 1), 30)
        b_last = b_("", "End / out point (End)", lambda: self.set_frame(self.range()[1]), 30)
        for x, n in ((b_first, "first"), (b_prev, "prev"), (self.b_rev, "rev"), (self.b_play, "play"), (b_next, "next"), (b_last, "last"), (self.b_loop, "loop")):
            x.setIcon(icon(n))
        for x in (b_first, b_prev, self.b_rev, self.b_play, b_next, b_last, self.b_loop, sep()):
            tr.addWidget(x)
        self.frame_in = QLineEdit(); self.frame_in.setFixedWidth(70); self.frame_in.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.frame_in.returnPressed.connect(self.frame_typed)
        self.frames_lbl = QLabel(""); self.frames_lbl.setObjectName("dim")
        self.tc = QLabel(""); self.tc.setObjectName("dim")
        for x in (self.frame_in, self.frames_lbl, sep(), self.tc, sep(), b_("In", "Set in point (I)", self.set_in, 46),
                  b_("Out", "Set out point (O)", self.set_out, 46), b_("Clear in/out", "Clear in / out (U)", self.clear_range)):
            tr.addWidget(x)
        self.src_tools = [b_("Insert to timeline", "Insert this source after the clip under the timeline playhead (Shift+E)", lambda: self.add_current("after")),
                          b_("Append to timeline", "Add this source to the end of the timeline (E)", lambda: self.add_current("end"))]
        self.range_lbl = QLabel(""); self.range_lbl.setObjectName("dim")
        self.speed_box = QComboBox()
        for v in SPEED_STEPS:
            self.speed_box.addItem(f"Speed {round(v * 100)}%", v)
        self.speed_box.setCurrentIndex(SPEED_STEPS.index(1)); self.speed_box.activated.connect(lambda i: self.set_clip_speed(SPEED_STEPS[i]))
        self.text_btn = QPushButton("Text"); self.text_btn.setCheckable(True); self.text_btn.setChecked(self.caps_on)
        self.text_btn.setToolTip("Show the text rows and the captions on the picture (1-4 add one)"); self.text_btn.toggled.connect(self.toggle_caps)
        self.ann_btn = QPushButton("Annotate"); self.ann_btn.setCheckable(True); self.ann_btn.setChecked(self.anns_on)
        self.ann_btn.setToolTip("Show the Annotation row and the drawings on the picture (A adds one)"); self.ann_btn.toggled.connect(self.toggle_anns)
        self.tl_tools = [sep(), b_("Split", "Split at the playhead (S): the selected text if any, else the clip", self.split_clip),
                         b_("Full length", "Selected clip: use the whole source", self.full_length), sep(),
                         b_("Mirror", "Mirror the selected clip — it exports mirrored (M)", self.toggle_mirror), self.speed_box, sep(), self.text_btn, self.ann_btn]
        for x in self.src_tools:
            tr.addWidget(x)
        self.src_sep = sep(); tr.addWidget(self.src_sep); tr.addWidget(self.range_lbl)
        for x in self.tl_tools:
            tr.addWidget(x)
        tr.addStretch()
        tr.addWidget(b_("⟷", "Fit the whole timeline (\\)", lambda: self.strip.fit_all(), 34))
        self.mute_btn = QPushButton(); self.mute_btn.setIcon(icon("muted" if self.sound.muted else "sound")); self.mute_btn.setFixedWidth(30); self.mute_btn.setToolTip("Mute")
        self.mute_btn.setCheckable(True); self.mute_btn.setChecked(self.sound.muted); self.mute_btn.toggled.connect(self.set_mute)
        self.vol = QSlider(Qt.Orientation.Horizontal); self.vol.setRange(0, 100); self.vol.setValue(round(self.sound.volume * 100))
        self.vol.setFixedWidth(80); self.vol.setToolTip("Volume"); self.vol.valueChanged.connect(self.set_volume)
        tr.addWidget(self.mute_btn); tr.addWidget(self.vol)
        bl2.addLayout(tr)
        self.strip = Strip(self); bl2.addWidget(self.strip)
        lay.addWidget(bottom)
        self.help = Help(self)
        # start with both side panes folded away: the most room for the picture (Sources / Details open them;
        # adding videos opens Sources, adding text opens Details)
        self.left_btn.setChecked(False); self.details_btn.setChecked(False)
        self.vb = None
        if OS_VBLANK:  # Windows: a thread tells each screen refresh (vsync.py)
            dev = vsync.monitor_device(int(self.winId())) if sys.platform == "win32" else None
            self.vb = vsync.VBlank(lambda t: self.bridge.vblank.emit(t), device=dev)
            self.bridge.vblank.connect(self.on_vblank, Qt.ConnectionType.QueuedConnection)
            print(f"vsync: {self.vb.how + f', drawing up to {self.vb.phase_max * 1000:g} ms after each refresh' + (' of the compositor' if self.vb.dwm else '') if self.vb.ok else 'none found; playback uses its own timer'}", flush=True)
            if not self.vb.ok:
                self.vsync_on = False
        elif USE_GL:
            self.viewer.frameSwapped.connect(self.on_swap)
        if USE_GL:
            self.viewer.frameSwapped.connect(self.on_shown)
        self.toast_lbl = QLabel(self.viewer); self.toast_lbl.setStyleSheet("color: white; background: rgba(0,0,0,215); padding: 6px 12px; border-radius: 6px;")
        self.toast_lbl.hide()
        self.toast_timer = QTimer(self); self.toast_timer.setSingleShot(True); self.toast_timer.timeout.connect(self.toast_lbl.hide)
        self.ram_timer = QTimer(self); self.ram_timer.timeout.connect(self.show_ram); self.ram_timer.start(250)
        self.ram_check = QTimer(self); self.ram_check.timeout.connect(self.check_ram); self.ram_check.start(2000)
        global WIN
        WIN = self

    PANE_MIN, PANE_MAX = 180, 640  # how narrow / wide Sources and Details can be

    def pane_width(self, side, default):
        try:
            w = int(self.settings.value(f"pane_{side}", default))
        except (TypeError, ValueError):
            w = default
        return clamp(w, self.PANE_MIN, self.PANE_MAX)

    def toast(self, msg, ms=2500):
        self.toast_lbl.setText(msg); self.toast_lbl.adjustSize(); self.place_toast()
        self.toast_lbl.show(); self.toast_lbl.raise_(); self.toast_timer.start(ms)

    def place_toast(self):  # bottom middle of the picture (again whenever the picture changes size)
        self.toast_lbl.move((self.viewer.width() - self.toast_lbl.width()) // 2, self.viewer.height() - self.toast_lbl.height() - 16)

    def show_ram(self):
        if self.strip_dirty:
            self.strip_dirty = False; self.strip.update()
        c, G = self.engine.cache, 1024 ** 3
        self.ram_lbl.setText(f"RAM {c.used / G:.1f} / {c.budget / G:.1f} GB")
        self.ram_lbl.setToolTip("Frames held in memory / the most it will hold right now"
                                + (f" — less than {self.ram_max / G:.0f} GB because your PC is short of free memory; it grows back when memory frees up"
                                   if c.budget < self.ram_max - 64 * 1024 ** 2 else f" (up to {self.ram_max / G:.0f} GB)"))

    RAM_MIN, RAM_KEEP_FREE = 256 * 1024 ** 2, 2 * 1024 ** 3

    def ram_target(self, used):
        """How much the frame cache may hold now: half of what this PC could give it (its free memory plus
        what the cache already holds), never leaving less than 2 GB free for Windows and other programs,
        and never more than 8 GB. None if the PC won't say how much memory is free."""
        m = frames.memory()
        if not m:
            return None
        avail, total = m
        keep_free = max(self.RAM_KEEP_FREE, total * 0.1)
        could = used + avail
        return int(clamp(min(could * 0.5, could - keep_free), self.RAM_MIN, self.ram_max))

    def check_ram(self):
        """Every 2 s: shrink the cache when the PC runs short of memory (say a big Maya scene opens), grow it back after."""
        c = self.engine.cache
        t = self.ram_target(c.used)
        if t is None or abs(t - c.budget) < 128 * 1024 ** 2:
            return
        if t < c.budget and c.used > t:
            print(f"RAM: memory is short, the frame cache gives back {(c.used - t) / 1024 ** 3:.1f} GB", flush=True)
        c.set_budget(t)
        self.strip_dirty = True

    # ---------------------------------------------------------------- model
    def src_by_id(self, i):
        return next((s for s in self.P["sources"] if s["id"] == i), None)

    def src_index(self, s):
        return self.P["sources"].index(s) if s in self.P["sources"] else 0

    def cur_tl(self):
        return next((t for t in self.P["timelines"] if t["id"] == self.P["current"]), None)

    def invalidate(self):
        self._seq = None

    def seq(self):
        if self._seq:
            return self._seq
        empty = {"fps": 24, "w": 1920, "h": 1080, "total": 0, "segs": [], "owner": None}
        if self.mode == "ab":  # the longer one drives playback; the shorter goes black once it runs out
            A, B = (self.src_by_id(self.ab["a"]), self.src_by_id(self.ab["b"])) if self.ab else (None, None)
            if not A or not B or not A.get("frames") or not B.get("frames"):
                self._seq = empty
            else:
                drv = A if A["frames"] >= B["frames"] else B
                self._seq = {"fps": drv["fps"], "w": A["width"], "h": A["height"], "total": drv["frames"], "owner": self.ab,
                             "ab": {"A": A, "B": B, "drv": drv},
                             "segs": [{"src": drv, "clip": None, "in": 0, "out": drv["frames"] - 1, "len": drv["frames"], "start": 0, "speed": 1}]}
        elif self.mode == "src":
            s = self.src_by_id(self.src_id)
            if not s or not s.get("frames") or s.get("missing"):
                self._seq = empty
            else:
                self._seq = {"fps": s["fps"], "w": s["width"], "h": s["height"], "total": s["frames"], "owner": s,
                             "segs": [{"src": s, "clip": None, "in": 0, "out": s["frames"] - 1, "len": s["frames"], "start": 0, "speed": 1}]}
        else:
            t = self.cur_tl()
            if not t:
                self._seq = empty
            else:
                start, segs = 0, []
                for c in t["clips"]:
                    s = self.src_by_id(c["src"]); n = clip_len(c, s, t["fps"])
                    segs.append({"src": s, "clip": c, "in": c["in"], "out": c["out"], "len": n, "start": start, "speed": clip_speed(c)})
                    start += n
                self._seq = {"fps": t["fps"], "w": t["width"], "h": t["height"], "total": start, "segs": segs, "owner": t}
        return self._seq

    def seg_at(self, f):
        q = self.seq()
        for s in q["segs"]:
            if f < s["start"] + s["len"]:
                return s
        return q["segs"][-1] if q["segs"] else None

    def src_frame(self, seg, k):
        """The source frame showing at timeline frame k of a piece (matches ffmpeg's export rounding)."""
        s = seg["src"]
        r = s["fps"] * (seg["speed"] or 1) / self.seq()["fps"]
        if abs(r - 1) < 1e-9:
            return clamp(seg["in"] + k, seg["in"], seg["out"])
        return clamp(seg["in"] + math.ceil(r * (k + 0.5)) - 1, seg["in"], seg["out"])

    def range(self):
        q, o = self.seq(), self.seq()["owner"]
        last = max(0, q["total"] - 1)
        if not o:
            return 0, last
        a, b = (o.get("mIn"), o.get("mOut")) if self.mode == "src" else (o.get("rIn"), o.get("rOut"))
        a = clamp(a if a is not None else 0, 0, last); b = clamp(b if b is not None else last, 0, last)
        return (a, b) if a <= b else (b, a)

    def has_range(self):
        o = self.seq()["owner"]
        if not o:
            return False
        return (o.get("mIn") is not None or o.get("mOut") is not None) if self.mode == "src" else (o.get("rIn") is not None or o.get("rOut") is not None)

    def selected_clip(self):
        t = self.cur_tl()
        if self.mode != "tl" or not t or not self.sel:
            return None
        return next((c for c in t["clips"] if c["id"] == self.sel), None)

    # ---------------------------------------------------------------- frames
    def pic(self, src, sf, ahead=0):
        """A source frame: from RAM, else its preview, else the nearest one in RAM."""
        img = self.engine.frame(src, sf, ahead)
        if img is not None:
            return img
        self.waiting.add((src["id"], sf))
        pv = self.previews.get(src, sf)
        return pv if pv is not None else self.engine.nearest(src, sf)

    def picture(self, seg):
        """The frame on screen: from RAM, or the nearest one in RAM while it's being read."""
        src, k = seg["src"], self.f - seg["start"]
        sf = self.src_frame(seg, k)
        ahead, extra = 0, ()
        if self.playing:  # read ahead (only up to the clip's end), and get the next clip's start ready before the cut.
            # A steady lead of LEAD seconds, the same as the next clip gets before its cut: a longer lead to build up
            # after each cut meant a sprint on every CPU core that starved the screen (stutter at the next clip's start)
            q = self.seq(); lead = round(q["fps"] * LEAD); ahead = max(0, min(lead, seg["out"] - sf))
            nxt = self.following(seg)
            soon = seg["start"] + seg["len"] - self.f < q["fps"] * NEXT_FROM
            nlead = round(q["fps"] * NEXT_LEAD)
            if soon and nxt and nxt["src"] and nxt["src"] is not src:
                n0 = self.src_frame(nxt, 0)
                self.engine.frame(nxt["src"], n0, ahead=max(0, min(nlead, nxt["out"] - n0)))
            elif soon and nxt and nxt["src"] is src and nxt is not seg:
                n0 = self.src_frame(nxt, 0)
                extra = ((n0, max(0, min(nlead, nxt["out"] - n0))),)
        img = self.engine.frame(src, sf, ahead, extra)
        if img is not None:
            return img
        self.waiting.add((src["id"], sf))
        if self.playing and self.preroll is None:
            self.report["late"].add(self.f)  # for the playback report (log.txt)
        # not in RAM yet: the right frame's preview (softer) beats a sharp wrong one
        pv = self.previews.get(src, sf)
        return pv if pv is not None else self.engine.nearest(src, sf)

    def following(self, seg):
        q = self.seq(); i, o = self.range()
        idx = q["segs"].index(seg)
        if seg["start"] + seg["len"] - 1 >= o or idx == len(q["segs"]) - 1:
            return self.seg_at(i)
        return q["segs"][idx + 1]

    def on_frame(self, src_id, f):
        # redraw only for the frame the picture is waiting for (or new previews), not every frame read ahead:
        # each redraw costs, and needless ones crowd out the ones that matter during playback
        if (src_id, f) in self.waiting or (f < 0 and any(k[0] == src_id for k in self.waiting)):
            self.viewer.update()
        if f < 0 and self.mode == "src" and self.src_id == src_id:  # previews made: Details says so
            self.render_details()
        self.strip_dirty = True  # the cache bar changed

    # ---------------------------------------------------------------- playback
    def set_frame(self, f):
        q = self.seq()
        if not q["total"]:
            return
        self.f = clamp(int(f), 0, q["total"] - 1)
        use = self.in_use()
        if use != getattr(self, "_in_use", None):  # on another clip now: the others stop filling in the background
            self._in_use = use; self.engine.quiet(use)
        if self.playing and self.preroll is None:
            if self.dir > 0 and not self.ahead_ready():
                # a jump while playing (↑ ↓, Page Up / Down, a typed frame) to a spot not in RAM yet: wait for it
                # there, like starting to play, rather than run on with frames missing
                self.preroll = time.time()
                self.preroll_max = 0.15 if self.previews_ahead() else PREROLL_MAX
                self.start_sound(held=True)  # the sound gets ready here meanwhile
            else:
                self.start_clock()
        self.refresh()

    def refresh(self):
        self.viewer.update(); self.strip.update(); self.update_ui()
        if not self.playing:
            self.fill_timer.start()  # once the playhead rests, fill RAM around it

    def fill_cache(self):
        """Decode the frames around the playhead into RAM in the background, like Keyframe Pro's cache:
        mostly ahead (2/3), some behind (1/3), up to 70% of the RAM limit, plus the next clip's start."""
        q = self.seq()
        if self.playing or not q["total"]:
            return
        self.engine.quiet(self.in_use())
        if q.get("ab"):  # both sides, half the room each
            for s_ in (q["ab"]["A"], q["ab"]["B"]):
                if s_.get("missing") or self.f >= s_["frames"]:
                    continue
                per = (s_["width"] * 3 + 3) // 4 * 4 * s_["height"]
                room = max(24, int(self.engine.cache.budget * 0.35 / max(1, per)))
                self.previews.get(s_, self.f)
                fwd = min(s_["frames"] - 1 - self.f, room * 2 // 3); back = min(self.f, room - fwd)
                self.engine.frame(s_, self.f, ahead=fwd, extra=((self.f - back, back),) if back > 0 else ())
            return
        seg = self.seg_at(self.f)
        src = seg and seg["src"]
        if not src or src.get("missing"):
            return
        per = (src["width"] * 3 + 3) // 4 * 4 * src["height"]  # bytes a frame takes in RAM
        room = max(24, int(self.engine.cache.budget * 0.7 / max(1, per)))
        sf = self.src_frame(seg, self.f - seg["start"])
        self.previews.get(src, sf)  # previews for here too (long videos: this minute)
        c = self.previews.chunk(src)
        if c and sf + c < src["frames"]:
            self.previews.get(src, sf + c)  # ...and the next one
        fwd = min(seg["out"] - sf, room * 2 // 3)
        back = min(sf - seg["in"], room - fwd)
        self.engine.frame(src, sf, ahead=fwd, extra=((sf - back, back),) if back > 0 else ())
        nxt = self.following(seg) if self.mode == "tl" else None
        if nxt and nxt is not seg and nxt["src"] and not nxt["src"].get("missing") and nxt["src"] is not src:
            self.engine.frame(nxt["src"], self.src_frame(nxt, 0), ahead=round(q["fps"]))

    def play(self, d=1):
        q = self.seq()
        if q["total"] < 2:
            return
        i, o = self.range()
        if self.loop != "pingpong":
            if d > 0 and self.f >= o:
                self.f = i
            if d < 0 and self.f <= i:
                self.f = o
        if self.f < i or self.f > o:
            self.f = i if d > 0 else o
        self.playing, self.dir = True, d
        self.report = {"late": set(), "slow": [], "from": self.f, "at": time.time(), "ticks": 0, "draw": [], "show": [],
                       "work": [], "t0": time.perf_counter()}
        del frames.EVENTS[:]
        self.report["readers"] = {sid: (getattr(rd, "made", 0), getattr(rd, "busy", 0.0), getattr(rd, "decoded", 0))
                                  for sid, rd in self.engine.readers.items()}
        self.report["times"] = {sid: rd.times() for sid, rd in self.engine.readers.items()}
        if self.vb:
            self.vb.active = True
        self.previews.hold(True)  # no preview-making while playing: the CPU goes to reading frames
        for g in self.seq()["segs"][:200]:  # every clip's file opened now, not in the middle of playback
            if g["src"] and not g["src"].get("missing"):
                self.engine.reader(g["src"])
        gc.disable()  # no memory clean-up pauses while playing (it runs when playback stops)
        frames.PACE["fps"] = self.seq()["fps"] * self.speed  # readers don't sprint while playing
        self.engine.quiet(self.in_use())  # nor background filling of places you've left
        # a head start: where the next half second isn't in RAM yet, wait for it (at most PREROLL_MAX), then go
        self.preroll = time.time() if d > 0 and not self.ahead_ready() else None
        # How long that head start may take: where preview frames cover what comes next, go almost at once and show
        # them until the sharp frames catch up (H.264 / MPEG-4 must first decode from their last keyframe, up to a
        # second or more); without previews, wait for sharp frames (at most PREROLL_MAX).
        self.preroll_max = 0.15 if self.previews_ahead() else PREROLL_MAX
        if self.preroll is None:
            self.start_clock()
        else:
            self.start_sound(held=True)  # the sound gets ready while the frames are read
        self.timer.start(); self.update_ui()

    def in_use(self):
        """Source ids the picture needs now: the clip at the playhead and the next one (both sides in A/B)."""
        q = self.seq()
        if q.get("ab"):
            return {q["ab"]["A"]["id"], q["ab"]["B"]["id"]}
        seg = self.seg_at(self.f)
        ids = {seg["src"]["id"]} if seg and seg["src"] else set()
        nxt = self.following(seg) if seg and self.mode == "tl" else None
        if nxt and nxt["src"]:
            ids.add(nxt["src"]["id"])
        return ids

    def previews_ahead(self):
        """Are there preview frames for the next second from the playhead (to show while sharp frames are read)?"""
        seg = self.seg_at(self.f)
        if not seg or not seg["src"] or seg["src"].get("missing"):
            return False
        sf = self.src_frame(seg, self.f - seg["start"])
        last = min(seg["out"], sf + round(seg["src"]["fps"]))
        return self.previews.ready(seg["src"], sf) and self.previews.ready(seg["src"], last)

    def ahead_ready(self, n=None):
        """Are the next n frames from the playhead in RAM? Asks for them to be read if not."""
        q = self.seq(); _, o = self.range()
        # a few frames are enough: once at the spot, the reader goes several times faster than playback
        n = n or max(3, round(q["fps"] / 8))
        seg = self.seg_at(self.f)
        if not seg or not seg["src"] or seg["src"].get("missing"):
            return True
        sf = self.src_frame(seg, self.f - seg["start"])
        self.engine.frame(seg["src"], sf, ahead=max(0, min(round(q["fps"] * LEAD), seg["out"] - sf)))
        for k in range(self.f, min(self.f + n, o + 1)):
            g = self.seg_at(k)
            if g and g["src"] and not g["src"].get("missing") and not self.engine.cache.has((g["src"]["id"], self.src_frame(g, k - g["start"]))):
                return False
        return True

    def start_clock(self):
        r = getattr(self, "report", None)
        if r is not None and self.playing and "ready" not in r:
            r["ready"] = time.perf_counter() - r["t0"]  # for the report: how long the wait for the first frames took
            r["ready_dec"] = sum(getattr(rd, "decoded", 0) - r.get("readers", {}).get(sid, (0, 0.0, 0))[2]
                                 for sid, rd in self.engine.readers.items())  # ...and how much was decoded meanwhile
            t0s = r.get("times", {})  # ...and where the readers' time went: jumping, keyframe lookups, decoding, pictures
            r["ready_times"] = [sum(rd.times()[i] - t0s.get(sid, (0, 0.0, 0.0, 0.0, 0.0))[i] for sid, rd in self.engine.readers.items())
                                for i in range(5)]
        self.clock.restart(); self.f0 = self.f; self._sec_last, self._sec_at = None, 0
        self._sound_t0 = None  # when the sound began coming out (the picture waits for it)
        self._sync, self._sync_avg, self._sync_t = 0.0, None, 0.0  # how far the sound's clock is from the picture's own (seconds)
        self.cadence.start()
        self.start_sound()
        if self.vsync_on and not self.vb:
            self.viewer.update()  # the refresh-by-refresh stepping runs from here (on_swap)

    def start_sound(self, held=False):
        """Sound from the playhead to the end of the range (forward play only); the picture then follows it.
        held: while waiting for frames, the card and the sound get ready but stay quiet (start_clock lets it out)."""
        if not held and self.sound.held and getattr(self, "_sound_ready", None) == (self.f, self.speed) and self.sound_clock:
            self._sound_ready = None
            self.sound.go(); return  # got ready during the wait, for this very spot: out it goes
        self._sound_ready = None
        self.sound.stop(); self.sound_clock = False
        if not self.playing or self.dir < 0:
            return
        q = self.seq(); _, o = self.range()
        pieces, f = [], self.f
        for seg in q["segs"]:
            end = min(seg["start"] + seg["len"] - 1, o)
            if end < f:
                continue
            k = f - seg["start"]
            src = seg["src"]
            ok = src and not src.get("missing") and src.get("audio")
            pieces.append((src["path"] if ok else None, (self.src_frame(seg, k) + src.get("lead", 0)) / src["fps"] if src else 0,
                           (end - f + 1) / q["fps"], seg["speed"] or 1))
            f = end + 1
            if f > o:
                break
        if pieces:
            self.sound_clock = self.sound.start(pieces, self.speed, held)
            if held and self.sound_clock:
                self._sound_ready = (self.f, self.speed)
            if not self.sound_clock and self.sound.why and self.sound.why != getattr(self, "_told_sound", None):
                self._told_sound = self.sound.why  # say it once, not on every play
                self.toast(f"No sound: {self.sound.why}", 6000)

    def set_mute(self, on):
        self.sound.set_volume(self.sound.volume, on); self.settings.setValue("muted", "true" if on else "false")
        self.mute_btn.setIcon(icon("muted" if on else "sound"))

    def set_volume(self, v):
        self.sound.set_volume(v / 100, self.sound.muted); self.settings.setValue("volume", v / 100)

    def ask_file(self, fn, *a):
        """A Windows file window (Save as, Open, Add videos...): playback stops and previews wait while it's open.
        Left playing, every frame drawn behind it fought the window for the processor and it lagged badly."""
        self.pause(); self.previews.hold(True)
        try:
            return fn(*a)
        finally:
            if not self.playing:
                self.previews.hold(False)

    def pause(self):
        if not self.playing:
            return
        self.playing = False; self.timer.stop(); self.sound.stop(); self.sound_clock = False; self.preroll = None
        frames.PACE["fps"] = None
        gc.enable()
        if self.vb:
            self.vb.active = False
        self.previews.hold(False); self.refresh()
        self.log_playback()
        if self.away:  # it played on while you were in another program: let the files go now
            self.let_go()

    def log_playback(self):
        """A line in cache/log.txt after each play: frames that weren't in RAM in time, refreshes that came late,
        and whether they were just after a cut. (What to look at when playback isn't smooth.)"""
        r = getattr(self, "report", None)
        if not r or time.time() - r["at"] < 1:
            return
        self.report = None
        cuts = [g["start"] for g in self.seq()["segs"][1:]]
        q = self.seq()
        near = lambda f: any(0 <= f - c < q["fps"] for c in cuts)  # within a second after a cut
        late, slow = sorted(r["late"]), r["slow"]
        dt, dr = self.cadence.refresh_interval(), sorted(r["draw"])
        how = (self.vb.how if self.vb and self.vb.ok else "own timer") if self.vb else ("picture shown" if self.vsync_on else "own timer")
        sh = sorted(d for _, d in r["show"])
        info = (f"; refresh: {how}" + (f", {1 / dt:.0f} Hz" if dt and self.vsync_on else "")
                + (f", drawing {self.vb.phase * 1000:.1f} ms after each" if self.vb and self.vb.ok else "")
                + (f" (this monitor refreshes {self.vb.dwm_offset * 1000:.1f} ms after the compositor's"
                   + (f"; it copies the windows {self.vb.compose * 1000:.1f} ms after its refresh" if self.vb.compose is not None else "")
                   + ")" if self.vb and self.vb.ok and self.vb.dwm_offset is not None else "")
                + f"; picture: {'OpenGL' if USE_GL else 'plain, window through Direct3D' if USE_D3D else 'plain'}" + ("" if self.sound.ok is not False else ", no sound")
                + (f"; drawing {dr[len(dr) // 2] * 1000:.1f} ms typical, {dr[-1] * 1000:.0f} ms worst" if dr else "")
                + (f"; onto the screen after drawing {sh[len(sh) // 2] * 1000:.1f} ms typical, {sh[-1] * 1000:.0f} ms worst, "
                   f"{sum(1 for d in sh if d > 0.012)}x over 12 ms" if sh else ""))
        if r.get("ready", 0) > 0.02:  # the wait for the first frames (picture and sound start after it)
            info += (f"; frames ready after {r['ready'] * 1000:.0f} ms"
                     + (f" (decoding {r['ready_dec']} frames, {r['ready_dec'] / r['ready']:.0f} a second)" if r.get("ready_dec") else ""))
            if r.get("ready_times"):
                n, ts, tk, td, tc = r["ready_times"]
                info += (f" [{n} jump{'s' if n != 1 else ''} {ts * 1000:.0f} ms, keyframe lookup {tk * 1000:.0f} ms, "
                         f"decoding {td * 1000:.0f} ms, pictures {tc * 1000:.0f} ms]")
        if "sound_wait" in r:  # how long the sound took to begin (the picture waited), and how much was eased in after
            info += (f"; then sound began after {r['sound_wait'] * 1000:.0f} ms"
                     + (f", {r['sync'] * 1000:+.0f} ms eased in by the end" if "sync" in r else ""))
        if not late and not slow:
            print(f"playback: smooth ({time.time() - r['at']:.0f} s, from frame {r['from'] + 1}){info}", flush=True); return
        print(f"playback: {time.time() - r['at']:.0f} s from frame {r['from'] + 1}, lead {LEAD:g} s — "
              f"{len(late)} frames not ready in time ({sum(map(near, late))} just after a cut){': ' + ', '.join(str(f + 1) for f in late[:12]) if late else ''}; "
              f"{len(slow)} late refreshes ({sum(1 for f, _ in slow if near(f))} just after a cut)"
              f"{', worst ' + str(max(ms for _, ms in slow)) + ' ms at frame ' + str(max(slow, key=lambda x: x[1])[0] + 1) if slow else ''}{info}", flush=True)
        slow_show = sorted(((f, round(d * 1000)) for f, d in r["show"] if d > 0.012), key=lambda x: -x[1])[:15]
        if slow_show:
            print("  slow onto the screen, worst first (frame: ms): " + ", ".join(f"{f + 1}: {ms}" for f, ms in slow_show), flush=True)
        work = sorted(r["work"], key=lambda x: -x[2])[:12]
        if work:
            print("  slow work on the window's thread (frame, what, ms): " + ", ".join(f"{f + 1} {what} {ms}" for f, what, ms in work), flush=True)
        ev = [(t, d, what) for t, d, what in list(frames.EVENTS) if t >= r["t0"]]
        if ev:
            print("  during playback: " + ", ".join(f"{what} ({d * 1000:.0f} ms) at {t - r['t0']:.1f} s" for t, d, what in ev[:12]), flush=True)
        q = self.seq()  # each video played: what it is, and how fast it was read (enough for the playback speed?)
        for sid in list(dict.fromkeys(g["src"]["id"] for g in q["segs"] if g["src"]))[:6]:
            rd = self.engine.readers.get(sid)
            if rd is None:
                continue
            n0, b0, d0 = r.get("readers", {}).get(sid, (0, 0.0, 0))
            n, busy, dec = getattr(rd, "made", 0) - n0, getattr(rd, "busy", 0.0) - b0, getattr(rd, "decoded", 0) - d0
            src = self.src_by_id(sid)
            gap = getattr(rd, "key_gap", 0)
            print(f"  {src['name']}: {getattr(rd, 'desc', '?')}, {src['fps']:g} fps"
                  + (f", keyframes up to {gap} frames apart" if gap else "")
                  + f" — made {n} frames ready, decoding {dec} to get them, in {busy:.1f} s of reading"
                  + (f" ({n / busy:.0f} ready frames/s; playback needs {src['fps'] * self.speed:g})" if busy > 0.05 and n else ""), flush=True)
        if slow:  # the details, to see where they happen
            worst = sorted(slow, key=lambda x: -x[1])[:15]
            print("  late refreshes, worst first (frame: ms): " + ", ".join(f"{f + 1}: {ms}" for f, ms in worst)
                  + f"\n  cuts at frames: {', '.join(str(c + 1) for c in cuts[:40])}", flush=True)

    def toggle_play(self):
        self.pause() if self.playing else self.play(1)

    def set_speed(self, v):
        self.speed = v
        if self.playing:
            self.start_clock()

    def tick(self):
        q = self.seq()
        if not q["total"]:
            return self.pause()
        if self.preroll is not None:  # getting a head start
            if self.ahead_ready() or time.time() - self.preroll > self.preroll_max:
                self.preroll = None; self.start_clock()
            return
        if self.vsync_on and time.perf_counter() - getattr(self, "_last_swap", 0) < 0.1:
            return  # the screen's refreshes step the frames (on_swap); without them (minimized), this timer does
        self.advance(math.floor(self.clock_frames()))
        if self.vsync_on:
            self.cadence.start()
            if not self.vb:
                self.viewer.update()  # pick the refreshes up again when they come back

    def on_vblank(self, t):
        """(Windows) The screen just refreshed, at time t: pick the frame for the next refresh and draw it."""
        now = time.perf_counter()
        self._last_swap = now
        if not self.playing or not self.vsync_on or self.preroll is not None:
            return
        if self.vb and not self.vb.ok:  # its thread gave up: the timer takes over
            self.vsync_on = False; return
        q = self.seq()
        if not q["total"]:
            return
        dt = self.cadence.refresh_interval()
        if self.report is not None:
            self.report["ticks"] += 1
            if dt and now - t - (self.vb.phase if self.vb else 0) > dt * 0.6:  # (less the planned wait after the refresh)
                self.report["slow"].append((self.f, round((now - t) * 1000)))  # the window was busy when it came
        self.advance(self.cadence.step(t, self.clock_frames(), q["fps"] * self.speed))

    def on_shown(self):
        """(OpenGL) The picture just went to the screen: how long Qt and the graphics driver took after drawing."""
        r, t = self.report, getattr(self, "_painted", None)
        if r is not None and t is not None and self.playing:
            r["show"].append((self.f, time.perf_counter() - t))
        self._painted = None

    def on_swap(self):
        """A screen refresh just happened: choose the frame for the next one, evenly (pacing.Cadence)."""
        now = time.perf_counter()
        dt = self.cadence.refresh_interval()
        if self.playing and self.preroll is None and dt and now - getattr(self, "_last_swap", now) > dt * 1.6:
            self.report["slow"].append((self.f, round((now - self._last_swap) * 1000)))  # a refresh missed
        self._last_swap = now
        if not self.playing or not self.vsync_on or self.preroll is not None:
            return
        q = self.seq()
        if not q["total"]:
            return
        n = self.cadence.step(time.perf_counter(), self.clock_frames(), q["fps"] * self.speed)
        dt = self.cadence.refresh_interval()
        if dt is not None and dt < 0.004:  # refreshes come far too fast: this PC isn't pacing them; use the timer
            print("vsync: refreshes aren't paced here; playback uses its own timer", flush=True)
            self.vsync_on = False; return
        self.advance(n)
        if self.playing:
            self.viewer.update()  # keep stepping, one refresh at a time

    def clock_frames(self):
        """How many frames playback has moved since start_clock, by its clock (the sound's while there is sound)."""
        q = self.seq()
        sec = self.sound.seconds() if self.sound_clock else None  # with sound: its clock (sound seconds are at preview speed)
        if sec is not None:  # a sound clock that stops moving (card stuck) mustn't freeze the picture
            now = self.clock.elapsed()
            if sec != getattr(self, "_sec_last", None):
                self._sec_last, self._sec_at = sec, now
            elif now - self._sec_at > (1500 if not sec else 1000):  # a little longer to get going at first
                print(f"sound: its clock {'never started' if not sec else 'stopped'}; the picture goes on by itself", flush=True)
                self.sound_clock, sec = False, None
                self.f0 = self.f; self.clock.restart(); self.cadence.start(); self._sync = 0.0  # carry on from here, no jump
        wall = self.clock.elapsed() / 1000
        if sec is not None and self._sound_t0 is None:
            if sec <= 0:
                # The sound hasn't begun coming out yet (after a jump it can take a few tenths of a second): the
                # picture waits on its first frame. Running on without it put the sound out of step; following a
                # clock that stood still made the picture creep forward and snap back (stutter as you let go).
                self.cadence.start()
                return 0.0
            self._sound_t0 = wall
            self._sync = -wall  # the picture starts now, with the sound
            r = self.report
            if r is not None and self.playing:
                r["sound_wait"] = wall
        if sec is not None and sec > 0.25:
            # The picture runs on its own steady clock and only drifts gently toward the sound's. The sound card's
            # count leaps when it takes its first batch of sound (and moves in steps after), and following it
            # directly made the picture rush for a moment just after it started (letting go of a drag, every play).
            d = sec - wall
            self._sync_avg = d if self._sync_avg is None else self._sync_avg * 0.95 + d * 0.05
            gap, step = self._sync_avg - self._sync, max(0.0, wall - getattr(self, "_sync_t", wall))
            if abs(gap) > 1.0:  # far apart (the sound stalled): line up at once
                self._sync = self._sync_avg
            else:
                self._sync += max(-SYNC_RATE * step, min(SYNC_RATE * step, gap))  # a few % faster / slower: unseen
            r = self.report
            if r is not None and self.playing:
                r["sync"] = self._sync + self._sound_t0  # for the report: what was eased in after starting together
        self._sync_t = wall
        return (wall + self._sync) * self.speed * q["fps"]

    def advance(self, n):
        """Show the frame n frames on from where playback started (looping / bouncing / stopping at the ends)."""
        i, o = self.range()
        f = self.f0 + self.dir * n
        if f > o or f < i:
            if self.loop == "once":
                self.f = o if self.dir > 0 else i; return self.pause()
            if self.loop == "pingpong":
                self.dir = -self.dir; self.f = clamp(o - 1 if f > o else i + 1, i, o)
            else:
                self.f = i if self.dir > 0 else o
            self.start_clock(); self.refresh(); return
        if f != self.f:
            old, self.f = self.f, f
            self.viewer.update(); self.strip.playhead_moved(old); self.update_ui(light=True)

    def cycle_loop(self):
        self.loop = {"loop": "pingpong", "pingpong": "once", "once": "loop"}[self.loop]; self.update_ui()

    # ---------------------------------------------------------------- views
    def remember(self):
        if self.mode == "ab":
            self.keep["ab"] = self.f
        elif self.mode == "tl":
            self.keep["tl"][self.P["current"]] = self.f
        elif self.src_id:
            self.keep["src"][self.src_id] = self.f

    def set_mode(self, mode, src=None, frame=None):
        self.focus = None
        self.pause(); self.remember()
        self.mode = mode
        if src is not None:
            self.src_id = src["id"]
        self.invalidate()
        self.f = frame if frame is not None else (self.keep["tl"].get(self.P["current"], 0) if mode == "tl" else
                                                  self.keep["ab"] if mode == "ab" else self.keep["src"].get(self.src_id, 0))
        self.f = clamp(self.f, 0, max(0, self.seq()["total"] - 1))
        self.strip.keep_zoom(); self.render_panels()

    def open_source(self, s, frame=None):
        if s:
            self.set_mode("src", s, frame if frame is not None else (s.get("mIn") or self.keep["src"].get(s["id"], 0)))

    def open_clip_source(self, seg, f):
        """Double-click on a clip on the timeline strip: its source, at the frame double-clicked (see mark_clip_source)."""
        self.mark_clip_source(seg["src"], seg.get("clip"), self.src_frame(seg, f - seg["start"]))

    def mark_clip_source(self, src, c, frame):
        """View a clip's source at this frame with In / Out marked where the clip starts and ends in it
        (replacing the source's own marks). In Sources, only that source is left picked."""
        if c and not src.get("missing"):
            src["mIn"], src["mOut"] = c["in"], c["out"]
        L = self.src_list; L.blockSignals(True); L.clearSelection(); L.blockSignals(False)  # only this source picked in Sources
        self.open_source(src, frame)
        if c and not src.get("missing"):
            self.changed(); self.toast(f"In {c['in'] + 1} – Out {c['out'] + 1}, as in the timeline", 1500)

    def open_timeline(self, tid):
        self.sel, self.cap_sel, self.cap_more = None, None, []  # picking a timeline drops the clip picked before
        self.P["current"] = tid; self.set_mode("tl")

    # ---- A/B compare
    def enter_ab(self, a, b):
        same = self.ab and self.ab["a"] == a and self.ab["b"] == b
        self.ab = {**(self.ab or {"layout": "side", "wipe": 0.5}), "a": a, "b": b}
        if not same:
            self.ab["rIn"] = self.ab["rOut"] = None
        f = self.f if self.mode == "src" else 0
        self.viewer.ab_last = {}
        self.set_mode("ab", frame=f)
        self.toast(f"A/B: {self.src_by_id(a)['name']}  vs  {self.src_by_id(b)['name']}", 2000)

    def toggle_ab(self):
        picked = [x for x in self.picked_sources() if not x.get("missing")]
        if len(picked) >= 2 and (self.mode != "ab" or {picked[0]["id"], picked[1]["id"]} != {self.ab["a"], self.ab["b"]}):
            return self.enter_ab(picked[0]["id"], picked[1]["id"])  # the two sources picked in the list
        if self.mode == "ab":  # back to A, on the same frame
            a = self.src_by_id(self.ab["a"])
            return self.open_source(a, min(self.f, a["frames"] - 1)) if a else self.show_timeline()
        a = (self.mode == "src" and self.src_by_id(self.src_id)) or (self.ab and self.src_by_id(self.ab["a"])) or (self.P["sources"] or [None])[0]
        others = [x for x in self.P["sources"] if x is not a and not x.get("missing")]
        if not a or not others:
            return self.toast("Add at least two videos to compare", 1800)
        keep = self.ab and self.ab["a"] == a["id"] and self.src_by_id(self.ab["b"])
        b = keep or others[self.P["sources"].index(a) % len(others)]
        self.enter_ab(a["id"], b["id"])

    def set_ab_layout(self, v):
        if self.ab:
            self.ab["layout"] = v; self.viewer.update()

    def picked_sources(self):
        """The sources selected in the list, in list order."""
        L = self.src_list
        rows = sorted(L.row(i) for i in L.selectedItems())
        return [s for s in (self.src_by_id(L.item(r).data(Qt.ItemDataRole.UserRole)) for r in rows) if s]

    def show_timeline(self):
        if not self.cur_tl():
            self.new_timeline(self.P["sources"][0] if self.P["sources"] else None)
        self.set_mode("tl")

    # ---------------------------------------------------------------- text captions (on the timeline, on their own time)
    def caps(self):
        t = self.cur_tl()
        return t.setdefault("caps", []) if t else []

    def sel_cap(self):
        if self.mode != "tl" or not self.cap_sel:
            return None
        return next((c for c in self.caps() if c["id"] == self.cap_sel), None)

    def sel_caps(self):
        c = self.sel_cap()
        return [c] + [x for x in self.caps() if x is not c and x["id"] in self.cap_more] if c else []

    def toggle_caps(self, on):
        self.caps_on = on; self.settings.setValue("caps", "true" if on else "false")
        if not on:
            self.drop_from_selection(lambda c: not captions.is_ann(c))
        if self.text_btn.isChecked() != on:
            self.text_btn.blockSignals(True); self.text_btn.setChecked(on); self.text_btn.blockSignals(False)
        self.fit_strip_height(); self.render_details(); self.strip.update(); self.viewer.update()

    def toggle_anns(self, on):
        """Annotate: the Annotation row and the drawings on the picture (and in Quick export), or neither."""
        self.anns_on = on; self.settings.setValue("anns", "true" if on else "false")
        if not on:
            self.drop_from_selection(captions.is_ann)
        if self.ann_btn.isChecked() != on:
            self.ann_btn.blockSignals(True); self.ann_btn.setChecked(on); self.ann_btn.blockSignals(False)
        self.fit_strip_height(); self.render_details(); self.strip.update(); self.viewer.update()

    def drop_from_selection(self, gone):
        """Unpick the picked texts / annotations that gone(c) says (their row is being hidden)."""
        keep = [c for c in self.sel_caps() if not gone(c)]
        self.cap_sel, self.cap_more = (keep[0]["id"] if keep else None), [c["id"] for c in keep[1:]]

    def sel_ann(self):
        """The one annotation picked on its own (and shown): the one the picture draws into. None otherwise."""
        many = self.sel_caps() if self.anns_on else []
        return many[0] if len(many) == 1 and captions.is_ann(many[0]) else None

    def new_annotation(self):
        """A: an annotation over the In-Out range (none set: 2 s at the playhead), picked, ready to draw on."""
        t, q = self.cur_tl(), self.seq()
        if self.mode != "tl" or not t or not q["total"]:
            return self.toast("Open a timeline with clips first", 1500)
        if not self.anns_on:
            self.toggle_anns(True)
        a, n = (self.range()[0], self.range()[1] - self.range()[0] + 1) if self.has_range() else (self.f, round(t["fps"] * 2))
        self.push_undo()
        c = {"id": uid("x"), "kind": "ann", "start": clamp(a, 0, q["total"] - 1), "len": max(1, n), "marks": []}
        captions.set_row(c, captions.ANN_ROW)
        self.caps().append(c)
        if not self.right.isVisible():
            self.details_btn.setChecked(True)
        if not c["start"] <= self.f < c["start"] + c["len"]:
            self.set_frame(c["start"])
        self.changed(); self.select_cap(c)
        self.toast("Draw on the picture — the tools are in Details", 2000)

    def fit_strip_height(self):
        self.strip.setFixedHeight(self.strip.want_height())

    def select_cap(self, c):
        self.focus = None
        self.cap_sel, self.cap_more = (c["id"] if c else None), []
        if c:
            self.sel = None
        self.render_details(); self.strip.update(); self.viewer.update()

    def toggle_cap_sel(self, c):
        self.focus = None
        allc = self.sel_caps()
        if not allc:
            return self.select_cap(c)
        if c in allc:
            rest = [x for x in allc if x is not c]
            self.cap_sel = rest[0]["id"] if rest else None; self.cap_more = [x["id"] for x in rest[1:]]
        else:
            self.cap_sel, self.cap_more = c["id"], [x["id"] for x in allc]
        self.sel = None; self.render_details(); self.strip.update()

    def extend_cap_selection(self, c):
        """Shift+click on a text: every text from the one picked last to this one, as with clips: those starting
        between the two (on their rows and the rows between), added to what's picked; this one becomes the one
        picked last."""
        self.focus = None
        first = self.sel_cap()
        if first is None or first is c:
            return self.select_cap(c)
        a, b = sorted((first["start"], c["start"])); r0, r1 = sorted((captions.row(first), captions.row(c)))
        span = [x for x in self.caps() if a <= x["start"] <= b and r0 <= captions.row(x) <= r1]
        picked = list({id(x): x for x in self.sel_caps() + span}.values())
        self.cap_sel, self.cap_more = c["id"], [x["id"] for x in picked if x is not c]
        self.sel = None; self.render_details(); self.strip.update()

    def text_on_row(self, lay):
        """Keys 1-4: a text on that row over the In-Out range (none set: 2 s at the playhead), ready to type in."""
        if self.mode != "tl":
            return self.toast("Go to a timeline to add text", 1200)
        if self.has_range():
            a, b = self.range()
            return self.new_caption(a, lay, b - a + 1)
        self.new_caption(self.f, lay)

    def new_caption(self, f, lay=2, n=None):
        t, q = self.cur_tl(), self.seq()
        if self.mode != "tl" or not t or not q["total"]:
            return self.toast("Open a timeline with clips first", 1500)
        if not self.caps_on:
            self.toggle_caps(True)
        self.push_undo()
        c = {"id": uid("x"), "start": clamp(f, 0, q["total"] - 1), "len": max(1, n or round(t["fps"] * 2)), "text": "Text", **self.cap_look(lay)}
        captions.set_row(c, lay)
        self.caps().append(c)
        if not self.right.isVisible():
            self.details_btn.setChecked(True)
        self.changed(); self.select_cap(c); self.focus_caption_text()

    def cap_look(self, lay):
        """A new text's position, font, size, colour and background on this row: like the last one changed there."""
        t = self.cur_tl()
        return dict(self.cap_style.get(lay) or {"pos": captions.DEFAULT_POS[lay], "font": "Arial",
                                                 "size": round(t["height"] * 48 / 1080), "color": "#ffffff", "bg": True})

    def caps_for_clips(self, lay):
        """One text per clip on this row, starting and ending with the clip, saying its video's name (to edit).
        Texts already on the row are replaced, after asking. One Ctrl+Z undoes it."""
        t, q = self.cur_tl(), self.seq()
        if self.mode != "tl" or not t or not q["total"]:
            return self.toast("Open a timeline with clips first", 1500)
        there = [c for c in self.caps() if captions.row(c) == lay]
        if there and QMessageBox.question(self, APP, f"Row {lay} already has {len(there)} text{'' if len(there) == 1 else 's'}. "
                                                     "Replace them with one text for each clip?") != QMessageBox.StandardButton.Yes:
            return
        self.pause(); self.push_undo()
        t["caps"] = [c for c in t.get("caps", []) if c not in there]
        look, made = self.cap_look(lay), []
        for seg in q["segs"]:
            src = seg.get("src")
            c = {"id": uid("x"), "start": seg["start"], "len": max(1, seg["len"]),
                 "text": Path(src["name"]).stem if src else "Clip", **look}
            captions.set_row(c, lay); made.append(c)
        t["caps"].extend(made)
        if not self.caps_on:
            self.toggle_caps(True)
        self.changed(); self.select_cap(None); self.strip.update(); self.viewer.update()
        self.toast(f"Added {len(made)} text{'' if len(made) == 1 else 's'} on row {lay}, one for each clip — Ctrl+Z takes them away", 2500)

    def focus_caption_text(self):
        ed = getattr(self, "cap_text", None)
        if ed is not None:
            ed.setFocus(); ed.selectAll()

    def delete_captions(self):
        gone = self.sel_caps()
        if gone:
            self.push_undo(); t = self.cur_tl(); t["caps"] = [c for c in t["caps"] if c not in gone]
            self.changed(); self.select_cap(None)

    def duplicate_captions(self):
        allc = self.sel_caps()
        if not allc:
            return
        self.push_undo()
        shift = max(c["start"] + c["len"] for c in allc) - min(c["start"] for c in allc)
        made = [{**json.loads(json.dumps(c)), "id": uid("x"), "start": c["start"] + shift} for c in allc]  # (own copy of any drawing)
        self.caps().extend(made); self.changed()
        self.select_cap(made[0]); self.cap_more = [c["id"] for c in made[1:]]; self.render_details()

    def split_captions(self):
        """S on a selected text: split it before the frame under the playhead (that frame starts the second part, as
        with clips). On the timeline's last frame it splits after it, at the timeline's end: there's no later frame
        to put the playhead on, and the first part should keep the last frame (the rest is past the end)."""
        f = self.f
        if f == self.seq()["total"] - 1:
            f += 1
        hit = [c for c in self.sel_caps() if c["start"] < f < c["start"] + c["len"]]
        if not hit:
            return self.toast(f"Put the playhead inside the selected {'annotation' if all(captions.is_ann(c) for c in self.sel_caps()) else 'text'} to split it", 1500)
        self.push_undo(); made = []
        for c in hit:
            made.append({**json.loads(json.dumps(c)), "id": uid("x"), "start": f, "len": c["start"] + c["len"] - f}); c["len"] = f - c["start"]
        self.caps().extend(made); self.changed()
        self.select_cap(made[0]); self.cap_more = [c["id"] for c in made[1:]]; self.render_details()

    def clear_cap_row(self, lay):
        t = self.cur_tl(); gone = [c for c in self.caps() if captions.row(c) == lay]
        if not gone:
            return
        self.push_undo(); t["caps"] = [c for c in t["caps"] if c not in gone]; self.changed(); self.select_cap(None)
        self.toast(f"Removed {cap_noun(gone)}" + ("" if lay == captions.ANN_ROW else f" from row {lay}") + " — Ctrl+Z brings them back")

    def clear_caps_past_end(self):
        t, total = self.cur_tl(), self.seq()["total"]
        gone = [c for c in self.caps() if c["start"] >= total - 1 and not captions.is_ann(c)]  # the last frame or later
        if not gone:
            return
        self.push_undo(); t["caps"] = [c for c in t["caps"] if c not in gone]; self.changed(); self.select_cap(None)
        self.toast(f"Removed {cap_noun(gone)} past the end — Ctrl+Z brings them back")

    def set_cap(self, c, key, v, redraw=False):
        if (captions.row(c) if key == "row" else c.get(key)) == v:
            return
        self.push_undo()
        if key == "row":
            captions.set_row(c, v)
        else:
            c[key] = v
        if not captions.is_ann(c):
            self.cap_style[captions.row(c)] = {k: c.get(k) for k in ("pos", "font", "size", "color", "bg")}
        self.changed(); self.strip.update(); self.viewer.update()
        if redraw:
            self.render_details()

    def apply_cap_look(self, c):
        mates = [x for x in self.caps() if captions.row(x) == captions.row(c)]
        look = {k: c.get(k) for k in ("pos", "font", "size", "color", "bg")}
        self.push_undo()
        for x in mates:
            x.update(look)
        self.cap_style[captions.row(c)] = look
        self.changed(); self.viewer.update()
        n = len(mates) - 1
        self.toast(f"Applied to {n} other caption{'' if n == 1 else 's'}", 1500)

    # ---------------------------------------------------------------- editing
    def snapshot(self):
        return json.dumps({"timelines": self.P["timelines"], "current": self.P["current"], "srcs": [x["id"] for x in self.P["sources"]]})

    def push_undo(self):
        self.undo.append(self.snapshot()); self.undo = self.undo[-200:]
        self.redo_was, self.redo = self.redo, []  # (kept for cancel_undo)

    def cancel_undo(self):
        """Take back the last push_undo: nothing changed after all (a click on an edge or a text, no drag).
        The redo steps come back too, so a plain click doesn't lose them."""
        if self.undo:
            self.undo.pop()
        self.redo = getattr(self, "redo_was", None) or self.redo

    def undo_redo(self, frm, to):
        stack, other = (self.undo, self.redo) if frm == "undo" else (self.redo, self.undo)
        if not stack:
            return self.toast("Nothing to " + frm, 900)
        other.append(self.snapshot())
        d = json.loads(stack.pop())
        self.tl_layout = {}  # (the texts come back with their clips: nothing to move)
        rate_was = {t["id"]: t["fps"] for t in self.P["timelines"]}
        self.P["timelines"], self.P["current"] = d["timelines"], d["current"]
        for t in self.P["timelines"]:  # a frame rate undone: the playhead keeps its time
            k = t["fps"] / rate_was[t["id"]] if rate_was.get(t["id"]) else 1
            if abs(k - 1) > 1e-6:
                if t["id"] in self.keep["tl"]:
                    self.keep["tl"][t["id"]] = round(self.keep["tl"][t["id"]] * k)
                if self.mode == "tl" and t["id"] == self.P["current"]:
                    self.f = round(self.f * k)
        used = {c["src"] for t in self.P["timelines"] for c in t["clips"]}
        had = set(d.get("srcs", ()))
        back = [i for i in self.removed if (i in used or i in had) and not self.src_by_id(i)]  # removed videos that were there then
        for i in sorted(back, key=lambda i: self.removed[i][1]):  # back in their places
            src, at = self.removed.pop(i); self.P["sources"].insert(min(at, len(self.P["sources"])), src)
        if self.sel and not self.selected_clip():
            self.sel = None
        if self.cap_sel and not self.sel_cap():
            self.cap_sel, self.cap_more = None, []
        self.edited()

    def edited(self):
        self.follow_clips()
        self.invalidate()
        if self.strip.auto:
            self.strip.fit()
        self.f = clamp(self.f, 0, max(0, self.seq()["total"] - 1))
        self.changed(); self.render_panels()

    def changed(self):
        self.saved = False; self.update_title()

    # ---- texts go with the clips they sit on
    def clip_layout(self, t):
        """(clip id, first frame, length) of each clip of a timeline."""
        out, at = [], 0
        for c in t["clips"]:
            n = clip_len(c, self.src_by_id(c["src"]), t["fps"]); out.append((c["id"], at, n)); at += n
        return out

    def follow_clips(self, remap=True):
        """After clips were removed, added, moved, trimmed or sped up: move each timeline's texts with the clips they
        sit on (compared with how the clips were last time). remap=False only notes how they are now (after undo /
        opening a project, where the texts already match their clips)."""
        before, now = getattr(self, "tl_layout", {}), {}
        self._fit = []  # what match_size / match_rate changed, said in one message
        for t in self.P["timelines"]:
            old = before.get(t["id"])
            if remap:
                self.match_size(t)
                k = self.match_rate(t)
                if k and old is not None:  # the clips as they were, in the new rate's frames
                    old = [(cid, round(s0 * k), round((s0 + n) * k) - round(s0 * k)) for cid, s0, n in old]
            now[t["id"]] = lay = self.clip_layout(t)
            if remap and old is not None and old != lay and t.get("caps"):
                self.move_caps(t, old, lay)
        self.tl_layout = now
        if self._fit:
            self.toast(" · ".join(self._fit), 3000)

    def match_size(self, t):
        """A timeline is as big as its biggest clip (by picture area): a bigger clip added makes it bigger, the
        biggest one removed makes it the size of the biggest left (empty: it stays). Texts are scaled with it, so
        they keep their size on the picture."""
        if t.get("lockSize"):  # locked: clips don't change it
            return
        sizes = [(s["width"], s["height"]) for s in (self.src_by_id(c["src"]) for c in t["clips"])
                 if s and not s.get("missing") and s.get("width") and s.get("height")]
        if not sizes:
            return
        w, h = max(sizes, key=lambda wh: (wh[0] * wh[1], wh[0]))
        w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
        if (w, h) == (t["width"], t["height"]):
            return
        was = res(t); self.resize_timeline(t, w, h)
        self._fit.append(f"“{t['name']}” is now {res(t)} (was {was}), its biggest clip's resolution")

    def resize_timeline(self, t, w, h):
        """A timeline's new resolution; its texts are scaled with it (they keep their size on the picture)."""
        k = h / t["height"] if t.get("height") else 1
        for c in t.get("caps", []):
            if c.get("size"):
                c["size"] = max(4, round(c["size"] * k))
        t["width"], t["height"] = w, h

    def match_rate(self, t):
        """A timeline runs at its fastest clip's frame rate: a faster clip added raises it, the fastest one removed
        lowers it to the fastest left (empty: it stays). Texts, In / Out and the playhead keep their time (their
        frame numbers are converted). Returns new rate / old rate, or None if it stays."""
        if t.get("lockRate"):  # locked: clips don't change it
            return None
        rates = [s["fps"] for s in (self.src_by_id(c["src"]) for c in t["clips"]) if s and s.get("fps")]
        if not rates or abs(max(rates) - t["fps"]) < 1e-6:
            return None
        old = t["fps"]; k = self.retime(t, max(rates))
        self._fit.append(f"“{t['name']}” now runs at {t['fps']:g} fps (was {old:g}), its fastest clip's frame rate")
        return k

    def retime(self, t, new):
        """A timeline's new frame rate: its texts, In / Out and playhead keep their time (frame numbers converted).
        Returns new / old."""
        k = new / t["fps"]
        for c in t.get("caps", []):
            a, b = round(c["start"] * k), round((c["start"] + c["len"]) * k)
            c["start"], c["len"] = a, max(1, b - a)
        for key in ("rIn", "rOut"):
            if t.get(key) is not None:
                t[key] = round(t[key] * k)
        if t["id"] in self.keep["tl"]:
            self.keep["tl"][t["id"]] = round(self.keep["tl"][t["id"]] * k)
        if self.mode == "tl" and t["id"] == self.P["current"]:
            self.f = round(self.f * k)
        t["fps"] = new
        return k

    @staticmethod
    def move_caps(t, old, new):
        """Each text's start and end follow the clip under them (by the clip's id), so: clips removed or added
        before it, or its clip moved, take it along; a text on removed clips only goes too; one partly on them is
        cut to what's left; one that ended at its clip's end still does (a trimmed or re-timed clip)."""
        new_at = {cid: (s0, n) for cid, s0, n in new}
        old_total, new_total = sum(n for _, _, n in old), sum(n for _, _, n in new)
        if old_total == new_total and all(new_at[cid][0] == s0 for cid, s0, _ in old if cid in new_at):
            return  # nothing moved (a split, a mirror): every text stays where it is

        def anchor(f, end=False):  # which old clip frame f is on (end: f is just after a text's last frame)
            g = f - 1 if end else f
            for i, (cid, s0, n) in enumerate(old):
                if s0 <= g < s0 + n:
                    return i, g - s0 + (1 if end else 0)
            return None, f - old_total  # past the end

        def place(i, off, end=False):
            if i is None:
                return new_total + off
            cid, s0, n = old[i]
            if cid in new_at:
                ns, nn = new_at[cid]
                return ns + (nn if end and off >= n else clamp(off, 0, nn))
            for cid2, _, _ in old[i + 1:]:  # its clip was removed: where it was (the next clip still there)
                if cid2 in new_at:
                    return new_at[cid2][0]
            return new_total

        keep = []
        for c in t["caps"]:
            i, o = anchor(c["start"]); j, q = anchor(c["start"] + c["len"], end=True)
            s1, e1 = place(i, o), place(j, q, end=True)
            if e1 <= s1:
                if i is not None and old[i][0] not in new_at:
                    continue  # all of its frames were removed
                e1 = s1 + c["len"]  # its clips swapped places: keep its length
            c["start"], c["len"] = s1, e1 - s1
            keep.append(c)
        t["caps"] = keep

    def new_timeline(self, frm=None):
        t = {"id": uid("t"), "name": f"Timeline {len(self.P['timelines']) + 1}", "fps": frm["fps"] if frm else 24,
             "width": frm["width"] if frm else 1920, "height": frm["height"] if frm else 1080, "rIn": None, "rOut": None, "clips": []}
        self.P["timelines"].append(t); self.P["current"] = t["id"]
        return t

    def new_timeline_clicked(self):
        self.push_undo(); self.remember()
        self.new_timeline(self.src_by_id(self.src_id) or (self.P["sources"][0] if self.P["sources"] else None))
        self.set_mode("tl"); self.changed()

    def add_clips(self, sources, where):
        if not sources:
            return
        self.push_undo()
        t = self.cur_tl() or self.new_timeline(sources[0])
        if not t["clips"]:
            t["fps"], t["width"], t["height"] = sources[0]["fps"], sources[0]["width"], sources[0]["height"]
        at = len(t["clips"])
        if isinstance(where, int):
            at = clamp(where, 0, len(t["clips"]))
        elif where == "after" and t["clips"]:
            f = self.f if self.mode == "tl" else self.keep["tl"].get(t["id"], 0)
            start = 0
            for i, c in enumerate(t["clips"]):
                start += clip_len(c, self.src_by_id(c["src"]), t["fps"])
                if start > f:
                    at = i + 1; break
        made = []
        for s in sources:
            a, b = s.get("mIn") or 0, s.get("mOut") if s.get("mOut") is not None else s["frames"] - 1
            if a > b:
                a, b = b, a
            made.append({"id": uid("c"), "src": s["id"], "in": a, "out": b})
        t["clips"][at:at] = made
        self.sel = made[-1]["id"]
        self.edited()
        self.toast((f"Added to “{t['name']}”" if len(made) == 1 else f"Added {len(made)} clips to “{t['name']}”")
                   + "".join(" · " + x for x in getattr(self, "_fit", [])), 3000 if getattr(self, "_fit", None) else 2500)

    def add_current(self, where):
        s = self.src_by_id(self.src_id) if self.mode == "src" else None
        if not s:
            return self.toast("Open a source first (click it on the left)", 1500)
        self.add_clips([s], where)

    def deselect_all(self):
        """Esc: nothing picked — no clips, texts or annotations (Details goes back to what's on screen)."""
        self.focus = None
        self.sel, self.cap_sel, self.cap_more = None, None, []
        for lst in (self.src_list, self.tl_list):
            lst.clearSelection()
        self.render_panels(); self.strip.update(); self.viewer.update()

    def select_clip(self, c):
        self.focus = None
        self.sel = c["id"] if c else None
        if c:
            self.cap_sel, self.cap_more = None, []
        self.render_panels(); self.strip.update()

    def delete_clip(self):
        if self.sel_cap():
            return self.delete_captions()
        c = self.selected_clip()
        if not c:
            return self.toast("Select a clip first", 900)
        t = self.cur_tl()
        gone = self.selected_clips()
        if len(gone) > 1:  # several selected: all of them go (one undo)
            self.push_undo(); i = t["clips"].index(gone[0])
            ids = {x["id"] for x in gone}; t["clips"] = [x for x in t["clips"] if x["id"] not in ids]
            self.sel = (t["clips"][min(i, len(t["clips"]) - 1)]["id"]) if t["clips"] else None
            return self.edited()
        i = t["clips"].index(c)
        self.push_undo(); t["clips"].pop(i)
        self.sel = (t["clips"][i] if i < len(t["clips"]) else t["clips"][i - 1] if i else {"id": None})["id"] if t["clips"] else None
        self.edited()

    def duplicate_clip(self):
        if self.sel_cap():
            return self.duplicate_captions()
        c = self.selected_clip()
        if not c:
            return self.toast("Select a clip first", 900)
        t = self.cur_tl(); self.push_undo()
        d = {**c, "id": uid("c")}; t["clips"].insert(t["clips"].index(c) + 1, d); self.sel = d["id"]; self.edited()

    def move_clip(self, d):
        c = self.selected_clip()
        if not c:
            return
        t = self.cur_tl(); i = t["clips"].index(c); j = i + d
        if 0 <= j < len(t["clips"]):
            self.push_undo(); t["clips"].insert(j, t["clips"].pop(i)); self.edited()
            self.set_frame(self.seq()["segs"][j]["start"])

    def split_clip(self):
        if self.sel_cap():
            return self.split_captions()
        if self.mode != "tl" or not self.seq()["total"]:
            return self.toast("Go to the timeline to split", 900)
        seg = self.seg_at(self.f); k = self.f - seg["start"]; sf = self.src_frame(seg, k)
        if k == 0 or sf <= seg["in"]:
            return self.toast("Already a cut here", 900)
        self.push_undo()
        t = self.cur_tl(); c = seg["clip"]; b = {**c, "id": uid("c"), "in": sf}
        c["out"] = sf - 1; t["clips"].insert(t["clips"].index(c) + 1, b); self.sel = b["id"]; self.edited()

    def trim_to_playhead(self, side):
        if self.mode != "tl" or not self.seq()["total"]:
            return
        seg = self.seg_at(self.f); sf = self.src_frame(seg, self.f - seg["start"])
        self.push_undo(); seg["clip"][side] = sf; self.sel = seg["clip"]["id"]; self.edited()
        if side == "in":
            self.set_frame(seg["start"])

    def full_length(self):
        c = self.selected_clip(); s = c and self.src_by_id(c["src"])
        if s:
            self.push_undo(); c["in"], c["out"] = 0, s["frames"] - 1; self.edited()

    def set_clip_speed(self, v):
        c = self.selected_clip()
        if not c:
            return self.toast("Select a clip first", 900)
        if clip_speed(c) == v:
            return
        self.push_undo()
        if v == 1:
            c.pop("speed", None)
        else:
            c["speed"] = v
        self.edited(); self.toast(f"Clip speed {round(v * 100)}%", 900)

    def toggle_mirror(self):
        if self.mode != "tl":
            return self.toast("Mirror works on timeline clips — Flip (top bar) mirrors the view", 1800)
        c = self.selected_clip() or (self.seg_at(self.f) or {}).get("clip")
        if not c:
            return
        self.push_undo()
        if c.get("flip"):
            c.pop("flip")
        else:
            c["flip"] = True
        self.sel = c["id"]; self.edited()

    def set_in(self):
        o = self.seq()["owner"]
        if not o:
            return
        key = "mIn" if self.mode == "src" else "rIn"
        if self.mode == "tl":
            self.push_undo()
        o[key] = self.f
        other = "mOut" if self.mode == "src" else "rOut"
        if o.get(other) is not None and o[other] < self.f:
            o[other] = None
        self.toast(f"In {self.f + 1}", 800); self.changed(); self.render_panels(); self.strip.update()

    def set_out(self):
        o = self.seq()["owner"]
        if not o:
            return
        key = "mOut" if self.mode == "src" else "rOut"
        if self.mode == "tl":
            self.push_undo()
        o[key] = self.f
        other = "mIn" if self.mode == "src" else "rIn"
        if o.get(other) is not None and o[other] > self.f:
            o[other] = None
        self.toast(f"Out {self.f + 1}", 800); self.changed(); self.render_panels(); self.strip.update()

    def clear_range(self):
        o = self.seq()["owner"]
        if not o:
            return
        if self.mode == "src":
            o["mIn"] = o["mOut"] = None
        else:
            self.push_undo(); o["rIn"] = o["rOut"] = None
        self.changed(); self.render_panels(); self.strip.update()

    def jump_cut(self, d):
        """Page Up / Page Down: to the previous / next cut (the start of a clip, or the end)."""
        q = self.seq()
        cuts = sorted({s["start"] for s in q["segs"]} | {q["total"] - 1})
        if d > 0:
            nxt = next((c for c in cuts if c > self.f), None)
        else:
            nxt = next((c for c in reversed(cuts) if c < self.f), None)
        if nxt is not None:
            self.set_frame(nxt)

    def jump_seconds(self, sec):
        """↑ / ↓: back / forward by sec seconds."""
        self.set_frame(self.f + round(sec * self.seq()["fps"]))

    def frame_typed(self):
        try:
            self.set_frame(int(self.frame_in.text()) - 1)
        except ValueError:
            pass
        self.viewer.setFocus()

    # ---------------------------------------------------------------- sources
    def add_videos(self):
        d = self.settings.value("dir", "")
        paths, _ = self.ask_file(QFileDialog.getOpenFileNames, self, "Add videos", d, "Videos (" + " ".join("*" + e for e in sorted(VIDEO_EXTS)) + ");;All files (*.*)")
        if paths:
            self.add_files(paths)

    def add_files(self, paths, opened=False):
        """Add videos (folders too). Returns the sources added (or already there).
        opened: the video was opened from Explorer (KickFrame Noob as its player): just show it, panes folded."""
        found = []
        for p in paths:
            p = Path(p)
            if p.is_dir():
                found += sorted(f for f in p.iterdir() if f.suffix.lower() in VIDEO_EXTS)
            elif p.suffix.lower() in VIDEO_EXTS:
                found.append(p)
        added = []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for p in found:
                have = next((s for s in self.P["sources"] if Path(s["path"]) == p.resolve()), None)
                if have:
                    added.append(have); continue
                try:
                    info = frames.probe(p)
                except Exception as e:
                    self.toast(f"Can't read {p.name}: {e}", 4000); continue
                s = {"id": uid("s"), "mIn": None, "mOut": None, **info}
                self.P["sources"].append(s); added.append(s)
                self.settings.setValue("dir", str(p.parent))
        finally:
            QApplication.restoreOverrideCursor()
        if added and opened:
            self.open_source(added[0])
        elif added:
            self.left_btn.setChecked(True)
            self.changed()
            if self.mode != "tl" or not self.cur_tl():
                self.open_source(added[0])
            else:
                self.render_panels()
            self.toast(f"Added {len(added)} source{'s' if len(added) > 1 else ''} — press E or drag onto the timeline", 3000)
        return added

    # ---- copying clips between timelines (and between KickFrame Noob windows: the Windows clipboard carries them)
    # As text with this first line (a custom clipboard format, handed over from Python, crashed the app on closing)
    CLIPS_HEAD = "KickFrame Noob clips (paste into a KickFrame Noob timeline)"
    OLD_HEAD = "KeyframeNoob clips (paste into a KeyframeNoob timeline)"  # (copied in a window still on the old name)

    def copy_clips(self, clips):
        """Put copies of these clips on the clipboard, with their videos' file paths, to paste into any timeline,
        in this window or another KickFrame Noob (right-click ▸ Paste, or Ctrl+V)."""
        srcs = {}
        for c in clips:
            sc = self.src_by_id(c["src"])
            if sc:
                srcs[sc["id"]] = {"path": sc["path"], "name": sc["name"]}
        data = {"clips": [{k: v for k, v in c.items() if k != "id"} for c in clips if c["src"] in srcs], "sources": srcs}
        n = len(data["clips"])
        QApplication.clipboard().setText(self.CLIPS_HEAD + "\n" + json.dumps(data))  # (replaces files copied in Explorer)
        self.toast(f"Copied {n} clip{'' if n == 1 else 's'} — right-click a timeline (or Ctrl+V) to paste, here or in another KickFrame Noob", 3000)

    def copy_caps(self, caps):
        """Put copies of these texts on the clipboard (with their timeline's rate and size), to paste at the playhead
        of any timeline, in this window or another KickFrame Noob."""
        t = self.cur_tl()
        caps = sorted(caps, key=lambda c: c["start"])
        data = {"caps": [{k: v for k, v in c.items() if k != "id"} for c in caps],
                "fps": t["fps"] if t else 24, "height": t["height"] if t else 1080}
        QApplication.clipboard().setText(self.CLIPS_HEAD + "\n" + json.dumps(data))
        self.toast(f"Copied {cap_noun(caps)} — Ctrl+V (or right-click) pastes at the playhead, here or in another KickFrame Noob", 3000)

    def paste_caps(self, tid, at=None):
        """The copied texts into timeline tid, the first at frame `at` (None: that timeline's playhead), the rest
        keeping their gaps and rows; timed and sized for this timeline's rate and picture height."""
        t = next((x for x in self.P["timelines"] if x["id"] == tid), None)
        d = self.clips_on_clipboard()
        if not t or not d or not d.get("caps"):
            return
        if at is None:
            at = self.f if (self.mode == "tl" and tid == self.P["current"]) else self.keep["tl"].get(tid, 0)
        k = t["fps"] / (d.get("fps") or t["fps"])
        zoom = t["height"] / (d.get("height") or t["height"])
        base = min(c["start"] for c in d["caps"])
        made = []
        for c in d["caps"]:
            x = {**json.loads(json.dumps(c)), "id": uid("x")}
            x["start"] = at + round((c["start"] - base) * k)
            x["len"] = max(1, round(c["len"] * k))
            if x.get("size"):
                x["size"] = max(4, round(x["size"] * zoom))
            made.append(x)
        self.push_undo()
        t.setdefault("caps", []).extend(made)
        if self.mode == "tl" and tid == self.P["current"]:
            if not self.caps_on and any(not captions.is_ann(c) for c in made):
                self.toggle_caps(True)
            if not self.anns_on and any(captions.is_ann(c) for c in made):
                self.toggle_anns(True)
            self.select_cap(made[0]); self.cap_more = [c["id"] for c in made[1:]]
        self.changed(); self.render_panels(); self.strip.update(); self.viewer.update()
        self.toast(f"Pasted {cap_noun(made)} into “{t['name']}”", 2000)

    def clips_on_clipboard(self):
        """The clips copied (by this window or another KickFrame Noob), or None."""
        text = QApplication.clipboard().text()
        head = next((h for h in (self.CLIPS_HEAD, self.OLD_HEAD) if text.startswith(h)), None)
        if head is None:
            return None
        try:
            d = json.loads(text[len(head):])
            return d if d.get("clips") or d.get("caps") else None
        except Exception:
            return None

    def copy_selected(self):
        """Ctrl+C: the clips selected in the Timelines list (if it has the focus), else on the timeline on screen."""
        if self.sel_caps() and not self.tl_list.hasFocus():  # texts selected: copy those
            return self.copy_caps(self.sel_caps())
        picked = self.tree_clips() if self.tl_list.hasFocus() else []
        picked = picked or self.selected_clips()
        if not picked:
            return self.toast("Select a clip on the timeline first", 1200)
        self.copy_clips(picked)

    # ---- selecting several clips (Ctrl / Shift + click, on the strip or in the Timelines list)
    def extra_sel(self):
        """The other selected clips' ids (besides self.sel), while self.sel is still the clip they go with."""
        return list(self.sel_more) if self.sel and getattr(self, "_more_for", None) == self.sel else []

    def set_selection(self, primary, others):
        self.focus = None
        self.sel, self.cap_sel, self.cap_more = primary, None, []
        self.sel_more, self._more_for = [i for i in others if i != primary], primary
        self.render_panels(); self.strip.update()

    def selected_clips(self):
        """Every selected clip of the timeline on screen, in timeline order."""
        t = self.cur_tl()
        if self.mode != "tl" or not t or not self.sel:
            return []
        ids = {self.sel, *self.extra_sel()}
        return [c for c in t["clips"] if c["id"] in ids]

    def extend_selection(self, c, range_=False):
        """Ctrl+click: add / remove a clip; Shift+click: every clip from the selected one to this one."""
        t = self.cur_tl()
        ids = [x["id"] for x in self.selected_clips()]
        if range_:
            order = [x["id"] for x in t["clips"]]
            if self.sel not in order:
                return self.select_clip(c)
            a, b = order.index(self.sel), order.index(c["id"])
            span = order[min(a, b):max(a, b) + 1]
            return self.set_selection(c["id"], [i for i in dict.fromkeys(ids + span)])
        if c["id"] in ids:
            rest = [i for i in ids if i != c["id"]]
            return self.set_selection(rest[-1] if rest else None, rest[:-1])
        self.set_selection(c["id"], ids)

    def tree_clips(self):
        """The clips selected in the Timelines list, in timeline order (a timeline at a time)."""
        rows = []
        for it in self.tl_list.selectedItems():
            cid, tid = it.data(0, TimelineTree.ROLE_CLIP), it.data(0, Qt.ItemDataRole.UserRole)
            if not cid:
                continue
            ti = next((k for k, x in enumerate(self.P["timelines"]) if x["id"] == tid), None)
            if ti is None:
                continue
            t = self.P["timelines"][ti]
            ci = next((k for k, x in enumerate(t["clips"]) if x["id"] == cid), None)
            if ci is not None:
                rows.append((ti, ci, t["clips"][ci]))
        return [c for _, _, c in sorted(rows, key=lambda r: (r[0], r[1]))]

    def source_for(self, path):
        """This project's source for a video file, added (quietly) if it isn't here yet; None if it can't be read."""
        p = Path(path)
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        have = next((s for s in self.P["sources"] if Path(s["path"]) == rp or os.path.normcase(s["path"]) == os.path.normcase(str(rp))), None)
        if have or not p.is_file():
            return have
        try:
            info = frames.probe(p)
        except Exception:
            return None
        s = {"id": uid("s"), "mIn": None, "mOut": None, **info}
        self.P["sources"].append(s)
        return s

    def paste_clips(self, tid, at=None):
        """The copied clips into timeline tid: before clip number `at` (None: at the end). Their videos are found
        in this project by file path, or added to it (copied from another KickFrame Noob)."""
        t = next((x for x in self.P["timelines"] if x["id"] == tid), None)
        d = self.clips_on_clipboard()
        if not t or not d or not d.get("clips"):
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            n_src = len(self.P["sources"])
            here = {sid: self.source_for(v["path"]) for sid, v in d.get("sources", {}).items()}
            added_src = len(self.P["sources"]) - n_src
        finally:
            QApplication.restoreOverrideCursor()
        made, lost = [], set()
        for c in d["clips"]:
            sc = here.get(c.get("src"))
            if sc is None:
                lost.add(d.get("sources", {}).get(c.get("src"), {}).get("name", "?")); continue
            made.append({**json.loads(json.dumps(c)), "id": uid("c"), "src": sc["id"]})
        if not made:
            return self.toast(f"Can't find the video{'s' if len(lost) > 1 else ''}: {', '.join(sorted(lost))}", 4000)
        self.push_undo()
        if not t["clips"]:  # an empty timeline takes the first clip's video's rate and size
            sc = self.src_by_id(made[0]["src"])
            t["fps"], t["width"], t["height"] = sc["fps"], sc["width"], sc["height"]
        at = len(t["clips"]) if at is None else clamp(at, 0, len(t["clips"]))
        t["clips"][at:at] = made
        if self.mode == "tl" and tid == self.P["current"]:
            self.sel = made[0]["id"]
        self.edited()
        self.toast(f"Pasted {len(made)} clip{'' if len(made) == 1 else 's'} into “{t['name']}”"
                   + (f" (added {added_src} video{'s' if added_src > 1 else ''} to Sources)" if added_src else "")
                   + (f" — can't find: {', '.join(sorted(lost))}" if lost else "")
                   + "".join(" · " + x for x in getattr(self, "_fit", [])), 3500)

    def paste(self):
        """Ctrl+V: videos copied in Explorer are added; copied clips go into the timeline on screen, after the
        selected clip (or the clip under the playhead)."""
        md = QApplication.clipboard().mimeData()
        if md is not None and md.hasUrls() and not self.clips_on_clipboard():
            return self.paste_files()
        d = self.clips_on_clipboard()
        if not d:
            return
        t = self.cur_tl()
        if self.mode != "tl" or not t:
            return self.toast("Show a timeline to paste into (or right-click one in the Timelines list)", 2500)
        if d.get("caps"):  # texts: at the playhead
            return self.paste_caps(t["id"], self.f)
        c = self.selected_clip()
        if c:
            at = t["clips"].index(c) + 1
        else:
            at, start = len(t["clips"]), 0
            for i, x in enumerate(t["clips"]):
                start += clip_len(x, self.src_by_id(x["src"]), t["fps"])
                if start > self.f:
                    at = i + 1; break
        self.paste_clips(t["id"], at)

    def paste_files(self):
        md = QApplication.clipboard().mimeData()
        if md.hasUrls():
            self.add_files([u.toLocalFile() for u in md.urls() if u.isLocalFile()])

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        proj = next((p for p in paths if Path(p).suffix.lower() in PROJECT_EXTS), None)
        if proj:  # a project dropped on the window: open it
            return self.open_project_file(proj)
        self.add_files(paths)

    def open_project_file(self, path):
        """Open this project (asking first if the one open has unsaved changes)."""
        if not self.saved and self.P["sources"] and QMessageBox.question(
                self, APP, "Open another project? Unsaved changes here will be lost.") != QMessageBox.StandardButton.Yes:
            return
        self.load_project(path)

    # ---------------------------------------------------------------- timelines list
    def rename_timeline(self, tid):
        t = next((x for x in self.P["timelines"] if x["id"] == tid), None)
        name, ok = QInputDialog.getText(self, "Rename timeline", "Name", text=t["name"]) if t else ("", False)
        if ok and name.strip():
            self.push_undo(); t["name"] = name.strip(); self.edited()

    def tl_menu(self, pos):
        it = self.tl_list.itemAt(pos)
        if not it:
            return
        cid = it.data(0, TimelineTree.ROLE_CLIP)
        it = it.parent() or it
        t = next(x for x in self.P["timelines"] if x["id"] == it.data(0, Qt.ItemDataRole.UserRole))
        m = QMenu(self)
        d = self.clips_on_clipboard() or {}; n = len(d.get("clips", [])); ncap = len(d.get("caps", []))
        what = f"{n} clip{'' if n == 1 else 's'}"
        c = next((x for x in t["clips"] if x["id"] == cid), None) if cid else None
        if c:  # a clip row: only what you can do with the clip(s)
            rows = self.tree_clips()
            picked = rows if c["id"] in {x["id"] for x in rows} else [c]
            m.addAction("Copy clip" if len(picked) == 1 else f"Copy {len(picked)} clips", lambda: self.copy_clips(picked))
            a = m.addAction(f"Paste {what} after this clip" if n else "Paste", lambda: self.paste_clips(t["id"], t["clips"].index(c) + 1))
            a.setEnabled(bool(n))
            m.exec(self.tl_list.mapToGlobal(pos))
            return
        if ncap:  # texts copied: at that timeline's playhead
            m.addAction(f"Paste {ncap} text{'' if ncap == 1 else 's'} at its playhead", lambda: self.paste_caps(t["id"], None))
        else:
            a = m.addAction(f"Paste {what} at the end" if n else "Paste", lambda: self.paste_clips(t["id"], None))
            a.setEnabled(bool(n))
        m.addSeparator()
        m.addAction("Rename", lambda: self.rename_timeline(t["id"]))
        m.addAction("Duplicate", lambda: self.duplicate_timeline(t))
        m.addAction("Delete", lambda: self.delete_timeline(t))
        m.exec(self.tl_list.mapToGlobal(pos))

    def duplicate_timeline(self, t):
        self.push_undo()
        c = json.loads(json.dumps(t)); c["id"] = uid("t"); c["name"] = t["name"] + " copy"
        for x in c["clips"]:
            x["id"] = uid("c")
        self.P["timelines"].append(c); self.open_timeline(c["id"]); self.changed()

    def delete_timeline(self, t):
        if t["clips"] and QMessageBox.question(self, APP, f"Delete “{t['name']}”?") != QMessageBox.StandardButton.Yes:
            return
        self.push_undo(); self.P["timelines"].remove(t)
        if self.P["current"] == t["id"]:
            self.P["current"] = self.P["timelines"][0]["id"] if self.P["timelines"] else None
        self.edited()

    # ---------------------------------------------------------------- panels
    def render_panels(self):
        self.render_sources(); self.render_timelines(); self.render_details(); self.update_ui(); self.strip.update(); self.viewer.update()

    def render_sources(self):
        L = self.src_list; L.blockSignals(True); top = L.verticalScrollBar().value()
        picked = {i.data(Qt.ItemDataRole.UserRole) for i in L.selectedItems()}  # what you've picked stays picked
        L.clear()
        for i, s in enumerate(self.P["sources"]):
            it = QListWidgetItem()
            info = "Missing — file moved or renamed" if s.get("missing") else f"{res(s)} · {s['fps']:g} fps · {s['frames']} fr"
            tag = ("A  " if s["id"] == self.ab["a"] else "B  " if s["id"] == self.ab["b"] else "") if self.mode == "ab" and self.ab else ""
            it.setData(Qt.ItemDataRole.UserRole, s["id"])
            it.setToolTip(s["path"] + "\nDouble-click to view it · Ctrl / Shift+click to pick several: drag them onto a timeline, press Delete to remove them, "
                          "or press A/B to compare two")
            row = SourceRow(self, s, i, tag, info)
            it.setSizeHint(row.sizeHint())
            L.addItem(it); L.setItemWidget(it, row)
            if s["id"] in picked or (self.mode == "src" and s["id"] == self.src_id) or (tag != ""):
                it.setSelected(True)
        L.verticalScrollBar().setValue(top)
        L.blockSignals(False)

    def render_timelines(self):
        L = self.tl_list; L.blockSignals(True); top = L.verticalScrollBar().value(); L.clear()
        opened = set(json.loads(self.settings.value("tlOpen", "[]") or "[]"))
        pick = None
        for t in self.P["timelines"]:
            total = sum(clip_len(c, self.src_by_id(c["src"]), t["fps"]) for c in t["clips"])
            cur = t["id"] == self.P["current"]
            it = QTreeWidgetItem([""])
            it.setData(0, RowLook.TITLE, f"{t['name']}{'   ← adds here' if cur and self.mode == 'src' else ''}")
            it.setData(0, RowLook.SUB, f"{len(t['clips'])} clip{'' if len(t['clips']) == 1 else 's'} · {t['fps']:g} fps · {total} fr")
            it.setData(0, Qt.ItemDataRole.UserRole, t["id"])
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsDragEnabled)
            it.setToolTip(0, "Click to pick it (Insert / Append add here) · double-click to show it · right-click to rename · the arrow shows its clips")
            L.addTopLevelItem(it)
            for i, c in enumerate(t["clips"]):
                s = self.src_by_id(c["src"]); n = clip_len(c, s, t["fps"])
                ch = QTreeWidgetItem([""])
                ch.setData(0, RowLook.TITLE, f"{i + 1}  {'⇋ ' if c.get('flip') else ''}{s['name'] if s else 'missing'}")
                ch.setData(0, RowLook.SUB, f"{c['in'] + 1}–{c['out'] + 1} · {n} fr" + (f" · {round(clip_speed(c) * 100)}%" if clip_speed(c) != 1 else ""))
                ch.setData(0, RowLook.COLOR, (src_color(self.src_index(s), 0.5) if s and not s.get("missing") else QColor("#a33")).name())
                ch.setData(0, Qt.ItemDataRole.UserRole, t["id"]); ch.setData(0, TimelineTree.ROLE_CLIP, c["id"])
                ch.setFlags((ch.flags() | Qt.ItemFlag.ItemIsDragEnabled) & ~Qt.ItemFlag.ItemIsDropEnabled)
                ch.setToolTip(0, "Double-click to show it on its timeline · drag up or down to change the order")
                it.addChild(ch)
                if cur and self.mode == "tl" and c["id"] == self.sel:
                    pick = ch
            it.setExpanded(t["id"] in opened and bool(t["clips"]))
            if cur and (pick is None or not it.isExpanded()):  # a folded timeline stays folded: mark the timeline itself
                pick = it
        if pick is not None:
            L.setCurrentItem(pick)
        more = set(self.extra_sel())
        if more and self.mode == "tl":  # the other selected clips of the timeline on screen, selected here too
            for i in range(L.topLevelItemCount()):
                it = L.topLevelItem(i)
                if it.data(0, Qt.ItemDataRole.UserRole) == self.P["current"]:
                    for j in range(it.childCount()):
                        if it.child(j).data(0, TimelineTree.ROLE_CLIP) in more:
                            it.child(j).setSelected(True)
        L.verticalScrollBar().setValue(top)
        L.blockSignals(False)

    def remember_open(self, it, on):
        if it.parent() is not None:
            return
        opened = set(json.loads(self.settings.value("tlOpen", "[]") or "[]"))
        (opened.add if on else opened.discard)(it.data(0, Qt.ItemDataRole.UserRole))
        self.settings.setValue("tlOpen", json.dumps(sorted(opened)))

    def tl_item_clicked(self, it):
        """A click picks a timeline without showing it (a double-click shows it): looking at a source, the picked
        one is where Insert / Append add it. A clip of the timeline on screen is selected; the playhead stays put."""
        tid, cid = it.data(0, Qt.ItemDataRole.UserRole), it.data(0, TimelineTree.ROLE_CLIP)
        self.focus = None
        if not cid:  # a timeline's name: the clips and texts picked on the ruler are let go; Details shows that timeline
            self.sel, self.cap_sel, self.cap_more = None, None, []
            if self.mode != "tl" and tid != self.P["current"]:
                self.P["current"] = tid  # where Insert / Append add the source on screen
                self.render_timelines()
            self.strip.update(); self.viewer.update()
            on_screen = self.mode == "tl" and tid == self.P["current"]
            return self.set_focus(None if on_screen else ("tl", tid))
        if self.mode == "tl" and tid == self.P["current"]:
            if cid:
                self.pause()
                mods = QApplication.keyboardModifiers()
                if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                    ids = [x["id"] for x in self.tree_clips() if x["id"] != cid and any(y["id"] == x["id"] for y in self.cur_tl()["clips"])]
                    if cid in {x["id"] for x in self.tree_clips()}:
                        return self.set_selection(cid, ids)
                    return self.set_selection(ids[0] if ids else None, ids[1:])
                self.sel, self.cap_sel, self.cap_more = cid, None, []
                self.render_panels()
            return
        if self.mode != "tl" and tid != self.P["current"]:
            self.P["current"] = tid  # where Insert / Append add the source on screen
            self.render_timelines()
            if cid:  # (the list was redrawn: keep the clicked clip row selected, to Ctrl / Shift-click more)
                L = self.tl_list
                for i in range(L.topLevelItemCount()):
                    top = L.topLevelItem(i)
                    for j in range(top.childCount()):
                        if top.child(j).data(0, TimelineTree.ROLE_CLIP) == cid:
                            L.setCurrentItem(top.child(j))
        if cid:  # a clip whose timeline isn't on screen: its details (Ctrl / Shift: the one clicked last)
            self.after_click(lambda: self.list_focus("clip", tid, cid))
        else:
            self.render_details()

    def after_click(self, fn):
        """Run fn once the click is done: the lists change their selection after telling of the click (they can be
        dragged from), and a click can redraw the Timelines list."""
        QTimer.singleShot(0, fn)

    def list_focus(self, kind, *ids):
        """Details for the item just clicked in Sources / the Timelines list, if it's (still) selected; else back to
        what's on screen (a Ctrl+click took it away)."""
        if kind == "src":
            left = [i.data(Qt.ItemDataRole.UserRole) for i in self.src_list.selectedItems()]
            fo = ("src", ids[0]) if ids[0] in left else (("src", left[-1]) if left else None)
        else:
            left = [(i.data(0, Qt.ItemDataRole.UserRole), i.data(0, TimelineTree.ROLE_CLIP)) for i in self.tl_list.selectedItems()
                    if i.data(0, TimelineTree.ROLE_CLIP)]
            fo = ("clip", *ids) if tuple(ids) in left else (("clip", *left[-1]) if left else None)
        self.set_focus(fo)

    def tl_item_double_clicked(self, it):
        """A timeline: show it. A clip under it: view its source with In / Out marked where the clip starts and ends."""
        tid, cid = it.data(0, Qt.ItemDataRole.UserRole), it.data(0, TimelineTree.ROLE_CLIP)
        if cid:
            t = next((x for x in self.P["timelines"] if x["id"] == tid), None)
            c = t and next((x for x in t["clips"] if x["id"] == cid), None)
            src = c and self.src_by_id(c["src"])
            if src:
                self.P["current"] = tid; self.sel = cid  # (back on the timeline, it's the one picked)
                self.mark_clip_source(src, c, c["in"])
            return
        if self.mode != "tl" or tid != self.P["current"]:
            self.remember(); self.open_timeline(tid)

    def add_to_timeline(self, tid, src_ids, where):
        """Sources dropped on the Timelines list: onto a timeline (at its end) or between its clips."""
        sources = [s for s in (self.src_by_id(i) for i in src_ids) if s and not s.get("missing")]
        if not sources:
            return
        if self.mode == "tl" and tid != self.P["current"]:  # looking at another timeline: go to the one dropped on
            self.remember(); self.P["current"] = tid; self.set_mode("tl")
        else:
            self.P["current"] = tid  # the timeline dropped on is the one added to (and the one Insert / Append use next)
            self.invalidate()
        self.add_clips(sources, where)

    def move_clip_to(self, tid, i, j):
        t = next((x for x in self.P["timelines"] if x["id"] == tid), None)
        if not t or not (0 <= i < len(t["clips"])):
            return
        j = clamp(j, 0, len(t["clips"]))
        if j in (i, i + 1):
            return
        if self.P["current"] != tid or self.mode != "tl":
            self.remember(); self.P["current"] = tid; self.set_mode("tl")
        self.push_undo()
        c = t["clips"].pop(i); t["clips"].insert(j - 1 if j > i else j, c)
        self.sel = c["id"]; self.edited()

    def render_details(self):
        lay = self.right_lay
        self.cap_text = None
        while lay.count():  # clear the old contents right away (not just "later"), so they never show through
            wdg = lay.takeAt(0).widget()
            if wdg:
                wdg.hide(); wdg.setParent(None); wdg.deleteLater()

        def h3(text):
            x = QLabel(text.upper()); x.setObjectName("h3"); x.setContentsMargins(0, 8, 0, 2); lay.addWidget(x)

        def form():
            w = QWidget(); f = QFormLayout(w); f.setContentsMargins(0, 0, 0, 0); f.setHorizontalSpacing(10); lay.addWidget(w)
            return f

        def spin(v, lo, hi, fn):
            s = num_box(); s.setRange(lo, hi); s.setValue(v); s.editingFinished.connect(lambda: fn(s.value()))
            return s
        if self.mode == "ab":
            h3("A / B compare"); f = form()
            for tag, i in (("A", self.ab["a"]), ("B", self.ab["b"])):
                s = self.src_by_id(i)
                if s:
                    f.addRow(tag, QLabel(s["name"])); f.addRow("", QLabel(f"{res(s)} · {s['fps']:g} fps · {s['frames']} fr"))
            x = QLabel("Both play on the same frame number; the shorter one goes black when it ends. Pick two other sources and press A/B to change them. "
                       "In Wipe, drag the white line.")
            x.setWordWrap(True); x.setObjectName("dim"); lay.addWidget(x); lay.addStretch(); return
        fo = self.focus_item()
        if fo and fo[0] == "src":
            many = self.picked_sources()
            if len(many) > 1:
                self.sources_summary(many, h3, form)
            else:
                self.source_details(fo[1], h3, form, picked=True)
            lay.addStretch(); return
        if fo and fo[0] == "tl":
            self.timeline_summary(fo[1], h3, form, spin); lay.addStretch(); return
        if fo and fo[0] == "clip":
            many = self.list_clips()
            if len(many) > 1:
                self.clips_summary(many, h3, form, on_screen=False)
            else:
                self.clip_details(fo[1], fo[2], h3, form, spin)
            lay.addStretch(); return
        if self.mode == "tl" and self.sel_ann():  # an annotation picked: its drawing tools
            self.ann_details(self.sel_ann(), h3, form, spin); lay.addStretch(); return
        if self.mode == "src":
            s = self.src_by_id(self.src_id)
            h3("Source")
            if not s:
                lay.addStretch(); return
            self.source_details(s, h3, form, heading=False)
        else:
            self.timeline_details(h3, form, spin)
        lay.addStretch()

    def source_details(self, s, h3, form, heading=True, picked=False):
        lay = self.right_lay
        if heading:
            h3("Source")
        if picked and not (self.mode == "src" and self.src_id == s["id"]):
            x = QLabel("Double-click it to view it."); x.setObjectName("dim"); lay.addWidget(x)
        f = form()
        f.addRow("Name", PathBox(s["name"], dim=False))
        if not s.get("missing"):
            f.addRow("Resolution", QLabel(res(s))); f.addRow("Frame rate", QLabel(f"{s['fps']:g} fps"))
            f.addRow("Length", QLabel(f"{s['frames']} frames")); f.addRow("Codec", QLabel((s.get("codec") or "?") + (" · sound" if s.get("audio") else " · no sound")))
        lay.addWidget(PathBox(s["path"]))
        if s.get("missing"):
            rb = QPushButton("Relink…"); rb.setToolTip("Find this file"); rb.clicked.connect(lambda: self.relink(s)); lay.addWidget(rb)

    def clip_details(self, t, c, h3, form, spin):
        """A clip clicked in the Timelines list (its timeline not on screen, or you're looking at a source)."""
        lay = self.right_lay
        s = self.src_by_id(c["src"])
        h3("Clip")
        x = QLabel("Double-click it to view its source."); x.setObjectName("dim"); lay.addWidget(x)
        f = form()
        f.addRow("Timeline", PathBox(t["name"], dim=False))
        f.addRow("Number", QLabel(f"{t['clips'].index(c) + 1} of {len(t['clips'])}"))
        f.addRow("Source", PathBox(s["name"] if s else "missing", dim=False))
        mx = (s["frames"] if s else 10 ** 9)
        f.addRow("In", spin(c["in"] + 1, 1, mx, lambda v: self.set_clip_field(c, "in", v - 1)))
        f.addRow("Out", spin(c["out"] + 1, 1, mx, lambda v: self.set_clip_field(c, "out", v - 1)))
        f.addRow("Length", QLabel(f"{clip_len(c, s, t['fps'])} frames" + (f" · speed {round(clip_speed(c) * 100)}%" if clip_speed(c) != 1 else "")))

    def timeline_summary(self, t, h3, form, spin):
        """A timeline's name clicked in the Timelines list while it isn't on screen."""
        lay = self.right_lay
        h3("Timeline")
        x = QLabel("Double-click it to view it."); x.setObjectName("dim"); lay.addWidget(x)
        self.timeline_fields(t, form, spin)

    def lock_button(self, t, key, what, auto):
        """The lock beside a timeline's resolution / frame rate. Unlocked, it follows the clips; locked, it stays."""
        on = bool(t.get(key))
        b = QPushButton(); b.setObjectName("lock"); b.setCheckable(True); b.setChecked(on); b.setFixedWidth(30)
        b.setIcon(icon("lock" if on else "unlock", None if on else C["dim"]))  # locked: bright and closed; unlocked: dim and open
        b.setToolTip(f"Locked: the {what} stays as it is when clips are added or removed (you can still change it here).\n"
                     f"Unlocked: it follows {auto} {what}. Changing it here locks it.")
        b.toggled.connect(lambda on: self.set_lock(t, key, on))
        return b

    def set_lock(self, t, key, on):
        self.push_undo()
        if on:
            t[key] = True
        else:
            t.pop(key, None)  # unlocked: it follows the clips again, now
        self.edited()

    def set_resolution(self, t, w, h):
        """Resolution typed in Details: it's set, and locked (clips added later won't change it)."""
        if (w, h) == (t["width"], t["height"]) and t.get("lockSize"):
            return
        self.push_undo(); self.resize_timeline(t, w, h); t["lockSize"] = True; self.edited()

    def set_frame_rate(self, t, v):
        """Frame rate picked in Details: it's set (texts, In / Out and the playhead keep their time), and locked."""
        v = round(clamp(v, 1, 240), 3)
        if abs(v - t["fps"]) < 1e-6 and t.get("lockRate"):
            return self.render_details()
        self.push_undo()
        if abs(v - t["fps"]) >= 1e-6:
            self.tl_layout = {}  # (texts are retimed here; the clips themselves don't move)
            self.retime(t, v)
        t["lockRate"] = True; self.edited()

    def timeline_fields(self, t, form, spin):
        """A timeline's details, the same whether it's on screen or not: name and size (to change), rate, length,
        clips and texts."""
        f = form()
        name = QLineEdit(t["name"]); name.editingFinished.connect(lambda: self.rename_to(t, name.text())); f.addRow("Name", name)
        wh = QWidget(); whl = QHBoxLayout(wh); whl.setContentsMargins(0, 0, 0, 0); whl.setSpacing(4)
        whl.addWidget(spin(t["width"], 16, 16384, lambda v: self.set_resolution(t, v // 2 * 2, t["height"]))); whl.addWidget(QLabel("×"))
        whl.addWidget(spin(t["height"], 16, 16384, lambda v: self.set_resolution(t, t["width"], v // 2 * 2)))
        whl.addWidget(self.lock_button(t, "lockSize", "resolution", "its biggest clip's")); f.addRow("Resolution", wh)
        fr = QWidget(); frl = QHBoxLayout(fr); frl.setContentsMargins(0, 0, 0, 0); frl.setSpacing(4)
        rate = QComboBox(); rate.setEditable(True)
        for v in sorted({23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60, 120, t["fps"]}):
            rate.addItem(f"{v:g} fps", v)
        rate.setCurrentIndex(rate.findData(t["fps"]))

        def picked_rate(_i=None):
            txt = rate.currentText().lower().replace("fps", "").strip()
            try:
                v = float(txt)
            except ValueError:
                return self.render_details()
            self.set_frame_rate(t, v)
        rate.activated.connect(picked_rate); rate.lineEdit().editingFinished.connect(picked_rate)
        frl.addWidget(rate, 1); frl.addWidget(self.lock_button(t, "lockRate", "frame rate", "its fastest clip's")); f.addRow("Frame rate", fr)
        n = sum(n for _, _, n in self.clip_layout(t))
        f.addRow("Length", QLabel(f"{n} frames ({self.duration(n / t['fps'])})"))
        f.addRow("Clips", QLabel(str(len(t["clips"]))))
        f.addRow("Texts", QLabel(str(sum(1 for c in t.get("caps", []) if not captions.is_ann(c)))))
        na = sum(1 for c in t.get("caps", []) if captions.is_ann(c))
        if na:
            f.addRow("Annotations", QLabel(str(na)))

    def summary_list(self, lines, most=12):
        """Names under a summary, one per line (the first `most`, then how many more)."""
        lay = self.right_lay
        for text in lines[:most]:
            x = QLabel(text); x.setObjectName("dim"); x.setWordWrap(True); lay.addWidget(x)
        if len(lines) > most:
            x = QLabel(f"… and {len(lines) - most} more"); x.setObjectName("dim"); lay.addWidget(x)

    @staticmethod
    def duration(sec):
        sec = round(sec)
        return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"

    def sources_summary(self, many, h3, form):
        h3(f"{len(many)} videos selected")
        f = form()
        ok = [x for x in many if not x.get("missing")]
        f.addRow("Length", QLabel(self.duration(sum(x["frames"] / x["fps"] for x in ok)) + " in all"))
        if len(ok) < len(many):
            f.addRow("Missing", QLabel(str(len(many) - len(ok))))
        self.summary_list([x["name"] for x in many])
        x = QLabel("Drag them onto a timeline, or press Delete to remove them. Click one on its own for its details.")
        x.setWordWrap(True); x.setObjectName("dim"); self.right_lay.addWidget(x)

    def list_clips(self):
        """The clips selected in the Timelines list, as (timeline, clip), in list order."""
        out = []
        for it in self.tl_list.selectedItems():
            cid, tid = it.data(0, TimelineTree.ROLE_CLIP), it.data(0, Qt.ItemDataRole.UserRole)
            t = cid and next((x for x in self.P["timelines"] if x["id"] == tid), None)
            c = t and next((x for x in t["clips"] if x["id"] == cid), None)
            if c:
                out.append((t, c))
        return sorted(out, key=lambda tc: (self.P["timelines"].index(tc[0]), tc[0]["clips"].index(tc[1])))

    def clips_summary(self, many, h3, form, on_screen=True):
        """Several clips picked: how many, how long in all, and which."""
        h3(f"{len(many)} clips selected")
        f = form()
        tls = list(dict.fromkeys(id(t) for t, _ in many))
        if len(tls) == 1:
            t = many[0][0]
            n = sum(clip_len(c, self.src_by_id(c["src"]), t["fps"]) for _, c in many)
            f.addRow("Length", QLabel(f"{n} frames ({self.duration(n / t['fps'])}) in all"))
            if not on_screen:
                f.addRow("Timeline", PathBox(t["name"], dim=False))
        else:
            sec = sum(clip_len(c, self.src_by_id(c["src"]), t["fps"]) / t["fps"] for t, c in many)
            f.addRow("Length", QLabel(f"{self.duration(sec)} in all, on {len(tls)} timelines"))
        lines = []
        for t, c in many:
            s = self.src_by_id(c["src"])
            lines.append(f"{t['clips'].index(c) + 1}. {s['name'] if s else 'missing'}  ({c['in'] + 1}–{c['out'] + 1})"
                         + ("" if len(tls) == 1 else f" · {t['name']}"))
        self.summary_list(lines)
        x = QLabel(("Delete removes them; Ctrl+C copies them; drag one to move it. " if on_screen else "Ctrl+C copies them. ")
                   + "Click one on its own for its details.")
        x.setWordWrap(True); x.setObjectName("dim"); self.right_lay.addWidget(x)

    def caps_summary(self, many, h3, form):
        """Several texts picked: how many, on which rows, over which frames, and what they say."""
        h3(f"{cap_noun(many)} selected")
        f = form()
        rows = sorted({captions.row(x) for x in many})
        f.addRow("Rows", QLabel(", ".join("Annotation" if r == captions.ANN_ROW else str(r) for r in rows)))
        a, b = min(x["start"] for x in many), max(x["start"] + x["len"] for x in many)
        f.addRow("Frames", QLabel(f"{a + 1}–{b}"))
        self.summary_list([f"Annotation · {x['start'] + 1}: {ann_label(x)}" if captions.is_ann(x) else
                           f"Row {captions.row(x)} · {x['start'] + 1}: {(str(x.get('text') or '').splitlines() or [''])[0] or '(empty)'}"
                           for x in sorted(many, key=lambda x: (x["start"], captions.row(x)))])
        x = QLabel("Drag any of them to move them together; Delete removes them, Ctrl+D copies them. Click one on its own to edit it.")
        x.setWordWrap(True); x.setObjectName("dim"); self.right_lay.addWidget(x)

    def focus_item(self):
        """What a click in Sources or the Timelines list put in Details, if it's still there: ("src", source) or
        ("clip", timeline, clip). None: Details shows what's on screen."""
        fo = getattr(self, "focus", None)
        if not fo or self.mode == "ab":
            return None
        if fo[0] == "src":
            s = self.src_by_id(fo[1])
            return ("src", s) if s else None
        if fo[0] == "tl":
            t = next((x for x in self.P["timelines"] if x["id"] == fo[1]), None)
            return ("tl", t) if t else None
        t = next((x for x in self.P["timelines"] if x["id"] == fo[1]), None)
        c = t and next((x for x in t["clips"] if x["id"] == fo[2]), None)
        return ("clip", t, c) if c else None

    def set_focus(self, fo):
        self.focus = fo; self.render_details()

    def timeline_details(self, h3, form, spin):
        lay = self.right_lay
        t = self.cur_tl()
        h3("Timeline")
        if not t:
            x = QLabel("No timeline yet."); x.setObjectName("dim"); lay.addWidget(x); lay.addStretch(); return
        self.timeline_fields(t, form, spin)
        total = self.seq()["total"]
        allcaps = self.caps(); caps = [x for x in allcaps if not captions.is_ann(x)]; anns = [x for x in allcaps if captions.is_ann(x)]
        if caps:  # clearing a whole row also gets rid of text past the end, where you can't see or click it
            h3("Text rows")
            rw = QWidget(); rl = QGridLayout(rw); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(4)
            for r_ in range(1, captions.ROWS + 1):
                n = sum(1 for x in caps if captions.row(x) == r_)
                b = QPushButton(f"Clear row {r_} ({n})"); b.setEnabled(bool(n))
                b.setToolTip(f"Remove every text clip on row {r_} (Ctrl+Z brings them back)")
                b.clicked.connect(lambda _=False, l_=r_: self.clear_cap_row(l_)); rl.addWidget(b, (r_ - 1) // 2, (r_ - 1) % 2)
            lay.addWidget(rw)
            past = sum(1 for x in caps if x["start"] >= total - 1)  # starting on the last frame or later: out of sight
            b = QPushButton(f"Remove text past the end ({past})"); b.clicked.connect(self.clear_caps_past_end); b.setEnabled(bool(past))
            b.setToolTip("Remove the text clips that start on the last frame or after it, where you can hardly see or click them (Ctrl+Z brings them back)")
            lay.addWidget(b)
            if past:
                x = QLabel(f"{past} text clip{'s start' if past > 1 else ' starts'} on the last frame or past the end, out of sight.")
                x.setWordWrap(True); x.setObjectName("dim"); lay.addWidget(x)
        if anns:
            h3("Annotations")
            b = QPushButton(f"Clear all annotations ({len(anns)})"); b.clicked.connect(lambda: self.clear_cap_row(captions.ANN_ROW))
            b.setToolTip("Remove every annotation on this timeline (Ctrl+Z brings them back)"); lay.addWidget(b)
        many = self.sel_caps()
        if len(many) > 1:
            return self.caps_summary(many, h3, form)
        if many:
            return self.cap_details(many[0], t, h3, form, spin)
        if len(self.selected_clips()) > 1:
            return self.clips_summary([(t, x) for x in self.selected_clips()], h3, form)
        c = self.selected_clip()
        h3("Selected clip")
        if not c:
            x = QLabel("Click a clip in the strip below. Drag to reorder, drag its edges to trim."); x.setWordWrap(True); x.setObjectName("dim"); lay.addWidget(x)
        else:
            s = self.src_by_id(c["src"]); f2 = form()
            f2.addRow("Source", QLabel(s["name"] if s else "missing"))
            mx = (s["frames"] if s else 10 ** 9)
            f2.addRow("In", spin(c["in"] + 1, 1, mx, lambda v: self.set_clip_field(c, "in", v - 1)))
            f2.addRow("Out", spin(c["out"] + 1, 1, mx, lambda v: self.set_clip_field(c, "out", v - 1)))
            f2.addRow("Length", QLabel(f"{clip_len(c, s, t['fps'])} frames"))

    def ann_details(self, c, h3, form, spin):
        """An annotation picked: the drawing tools (they draw on the picture), its colour and thickness, its time."""
        lay = self.right_lay
        h3("Annotation")
        x = QLabel("Tool"); x.setObjectName("dim"); lay.addWidget(x)
        grid = QWidget(); gl = QGridLayout(grid); gl.setContentsMargins(0, 0, 0, 0); gl.setSpacing(4)
        for k, (tool, label) in enumerate(captions.TOOLS):
            b = QToolButton(); b.setObjectName("tool"); b.setText(label); b.setIcon(tool_icon(tool)); b.setIconSize(QSize(22, 22))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon); b.setCheckable(True); b.setChecked(tool == self.ann_tool)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed); b.setFixedHeight(48)
            b.setToolTip("Eraser: click or drag over a mark to remove it" if tool == "eraser" else f"{label}: drag on the picture")
            b.clicked.connect(lambda _=False, t_=tool: self.set_ann_tool(t_))
            gl.addWidget(b, k // 4, k % 4)
        lay.addWidget(grid)
        f = form()
        sw = QWidget(); sl = QHBoxLayout(sw); sl.setContentsMargins(0, 0, 0, 0); sl.setSpacing(5)
        for col in captions.COLORS:
            b = QPushButton(); b.setFixedSize(22, 22); b.setCheckable(True); b.setChecked(col == self.ann_color); b.setToolTip(col)
            b.setStyleSheet(f"QPushButton {{ background: {col}; border: 1px solid {C['btnLine']}; border-radius: 11px; padding: 0; }}"
                            f"QPushButton:checked {{ background: {col}; border: 3px solid {'#fff' if col != '#ffffff' else C['accent']}; }}")
            b.clicked.connect(lambda _=False, c_=col: self.set_ann_pref("ann_color", "annColor", c_))
            sl.addWidget(b)
        sl.addStretch(); f.addRow("Color", sw)
        tw = QWidget(); tl_ = QGridLayout(tw); tl_.setContentsMargins(0, 0, 0, 0); tl_.setSpacing(5)
        for k, px in enumerate(captions.WIDTH_PX):  # two rows of three, thinnest first
            b = QPushButton(); b.setCheckable(True); b.setChecked(k == self.ann_w); b.setFixedHeight(26)
            b.setToolTip(f"{px} px in a 1080-high picture (Marker: 3 times as wide)")
            d = (1.5, 3, 4.5, 6.5, 8.5, 11)[k]  # the dot grows with it
            pm = QPixmap(48, 48); pm.fill(Qt.GlobalColor.transparent); p = QPainter(pm); p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(QColor("#e6e6e6")); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(24, 24), d * 2, d * 2); p.end()
            b.setIcon(QIcon(pm)); b.setIconSize(QSize(24, 24))
            b.clicked.connect(lambda _=False, k_=k: self.set_ann_pref("ann_w", "annWidth", k_))
            tl_.addWidget(b, k // 3, k % 3)
        f.addRow("Thickness", tw)
        f.addRow("Start", spin(c["start"] + 1, 1, 10 ** 7, lambda v: self.set_cap(c, "start", max(0, v - 1), redraw=True)))
        f.addRow("Length", spin(c["len"], 1, 10 ** 7, lambda v: self.set_cap(c, "len", max(1, v), redraw=True)))
        bw = QWidget(); bl = QHBoxLayout(bw); bl.setContentsMargins(0, 4, 0, 0); bl.setSpacing(6)
        n = len(c.get("marks") or [])
        ub = QPushButton("Undo last mark"); ub.setEnabled(bool(n)); ub.clicked.connect(lambda: self.ann_edit(c, lambda m: m[:-1]))
        cb = QPushButton("Clear drawing"); cb.setEnabled(bool(n)); cb.clicked.connect(lambda: self.ann_edit(c, lambda m: []))
        bl.addWidget(ub); bl.addWidget(cb); lay.addWidget(bw)
        x = QLabel(f"{n} mark{'' if n == 1 else 's'} on this annotation" if n else "Nothing drawn yet"); x.setObjectName("dim"); lay.addWidget(x)
        x = QLabel("Draw on the picture with the tool above. The drawing shows on every frame this annotation covers. "
                   "Drag it on the Annotation row to move it, drag its ends to change how long it stays. Delete removes it.")
        x.setWordWrap(True); x.setObjectName("dim"); lay.addWidget(x)

    def set_ann_tool(self, tool):
        self.set_ann_pref("ann_tool", "annTool", tool)

    def set_ann_pref(self, attr, key, v):
        setattr(self, attr, v); self.settings.setValue(key, v); self.render_details()

    def ann_edit(self, c, fn):
        """Change an annotation's marks (Undo last mark, Clear drawing): one Ctrl+Z undoes it."""
        self.push_undo(); c["marks"] = fn(list(c.get("marks") or []))
        self.changed(); self.render_details(); self.strip.update(); self.viewer.update()

    def cap_details(self, c, t, h3, form, spin):
        lay, L = self.right_lay, captions.row(c)
        h3(f"Text · row {L}")
        ed = CapText(c.get("text", ""), self); ed.setFixedHeight(70); ed.setPlaceholderText("Type the text — Enter for a new line, Esc when done")
        state = {"undone": False}

        def typed():
            if not state["undone"]:
                self.push_undo(); state["undone"] = True
            c["text"] = ed.toPlainText(); self.saved = False; self.update_title(); self.strip.update(); self.viewer.update()
        ed.textChanged.connect(typed); lay.addWidget(ed); self.cap_text = ed
        ed.destroyed.connect(lambda: setattr(self, "cap_text", None))
        f = form()
        lc = QComboBox()
        for r_ in range(1, captions.ROWS + 1):
            lc.addItem(f"Row {r_}", r_)
        lc.setCurrentIndex(L - 1)
        lc.activated.connect(lambda i: self.set_cap(c, "row", lc.itemData(i), redraw=True)); f.addRow("Row", lc)
        pc = QComboBox()
        for v, label in captions.POSITIONS:
            pc.addItem(pos_icon(v), label, v)
        pc.setCurrentIndex([v for v, _ in captions.POSITIONS].index(captions.pos(c)))
        pc.activated.connect(lambda i: self.set_cap(c, "pos", pc.itemData(i))); f.addRow("Position", pc)
        fc = QFontComboBox(); fc.setCurrentFont(QFont(c.get("font") or "Arial"))
        fc.currentFontChanged.connect(lambda fnt: self.set_cap(c, "font", fnt.family())); f.addRow("Font", fc)
        f.addRow("Text size", spin(int(c.get("size", 48)), 4, 2000, lambda v: self.set_cap(c, "size", v)))
        col = QPushButton(c.get("color") or "#ffffff"); col.setStyleSheet(f"background:{c.get('color') or '#ffffff'}; color:#000;")

        def pick():
            fill_custom_colors()
            got = QColorDialog.getColor(QColor(c.get("color") or "#ffffff"), self, "Text color")
            if got.isValid():
                self.set_cap(c, "color", got.name()); col.setText(got.name()); col.setStyleSheet(f"background:{got.name()}; color:#000;")
        col.clicked.connect(pick); f.addRow("Color", col)
        bg = QCheckBox(); bg.setChecked(bool(c.get("bg"))); bg.toggled.connect(lambda on: self.set_cap(c, "bg", on)); f.addRow("Background", bg)
        f.addRow("Start", spin(c["start"] + 1, 1, 10 ** 7, lambda v: self.set_cap(c, "start", max(0, v - 1), redraw=True)))
        f.addRow("Length", spin(c["len"], 1, 10 ** 7, lambda v: self.set_cap(c, "len", max(1, v), redraw=True)))
        others = sum(1 for x in self.caps() if captions.row(x) == L) - 1
        ab = QPushButton(f"Apply this look to row {L}"); ab.setEnabled(others > 0)
        ab.setToolTip(f"Give every text clip on row {L} this position, font, size, colour and background (their text and timing stay)")
        ab.clicked.connect(lambda: self.apply_cap_look(c)); lay.addWidget(ab)
        x = QLabel("Drag it in the text rows to move it (up or down to change row), drag its ends to change how long it stays. "
                   "Press 1-4 for another (over the In–Out range); Delete removes it.")
        x.setWordWrap(True); x.setObjectName("dim"); lay.addWidget(x)

    def rename_to(self, t, name):
        if name.strip() and name.strip() != t["name"]:
            self.push_undo(); t["name"] = name.strip(); self.edited()

    def set_tl(self, t, key, v):
        if t[key] != v:
            self.push_undo(); t[key] = v; self.edited()

    def set_clip_field(self, c, key, v):
        s = self.src_by_id(c["src"])
        v = clamp(v, 0, (s["frames"] if s else 10 ** 9) - 1)
        if c[key] == v:
            return
        self.push_undo(); c[key] = v
        if c["in"] > c["out"]:
            c["out" if key == "in" else "in"] = v
        self.edited()

    def update_ui(self, light=False):
        q = self.seq(); has = q["total"] > 0
        if not self.frame_in.hasFocus():
            self.frame_in.setText(str(self.f + 1) if has else "")
        self.frames_lbl.setText(f"/ {q['total']}" if has else "")
        self.tc.setText(timecode(self.f, q["fps"]) if has else "")
        fwd = self.playing and self.dir > 0
        if getattr(self, "_play_icon", None) != fwd:
            self._play_icon = fwd; self.b_play.setIcon(icon("pause" if fwd else "play"))
        self.b_rev.setChecked(self.playing and self.dir < 0)
        if light:
            return
        i, o = self.range()
        self.range_lbl.setText(f"{i + 1}–{o + 1}" if self.has_range() else "")
        self.range_lbl.setVisible(self.has_range())  # empty, it would still leave a gap after Clear in/out
        self.quick_btn.setEnabled(self.has_range() and self.mode in ("src", "tl"))
        self.b_loop.setIcon(icon(self.loop))
        self.b_loop.setToolTip({"loop": "Loop", "pingpong": "Ping-pong", "once": "Play once"}[self.loop] + " — click to change")
        for x in self.src_tools + [self.src_sep]:
            x.setVisible(self.mode == "src")
        for x in self.tl_tools:
            x.setVisible(self.mode == "tl")
        c = self.selected_clip()
        self.speed_box.setEnabled(bool(c))
        self.speed_box.setCurrentIndex(SPEED_STEPS.index(clip_speed(c)) if c and clip_speed(c) in SPEED_STEPS else SPEED_STEPS.index(1))
        self.bottom.setStyleSheet("QWidget#panel{background:#1b2025;}" if self.mode in ("src", "ab") else "")
        self.ab_btn.setChecked(self.mode == "ab"); self.ab_layout.setVisible(self.mode == "ab")
        if self.ab:
            self.ab_layout.setCurrentIndex(0 if self.ab["layout"] == "side" else 1)
        self.fit_strip_height()

    def project_file(self):
        return self.P.get("path") or self.P.get("imported_from")

    def update_title(self):
        name = Path(self.project_file()).stem if self.project_file() else "Untitled"
        self.proj_name.setText(name + ("" if self.saved else " •"))
        self.setWindowTitle(f"{'' if self.saved else '• '}{name} — {APP}")

    # ---------------------------------------------------------------- projects (.kfn)
    def serialize(self):
        keys = ["id", "path", "name", "fps", "frames", "duration", "width", "height", "audio", "codec", "mIn", "mOut"]
        return {"app": "KickFrameNoob", "version": 2, "base": self.P.get("base", 1), "current": self.P["current"],
                "sources": [{k: s.get(k) for k in keys} for s in self.P["sources"]], "timelines": self.P["timelines"]}

    def save_project(self, as_=False):
        path, was = self.P.get("path"), self.project_file()
        if as_ or not path:
            d = str(Path(was).parent) if was else self.settings.value("dir", "")
            name = Path(was).stem if was else "Untitled"
            path, _ = self.ask_file(QFileDialog.getSaveFileName, self, "Save project", str(Path(d) / f"{name}.kfn"), "KickFrame Noob project (*.kfn)")
            if not path:
                return
        p = Path(path).with_suffix(".kfn")
        data = self.serialize()
        for s in data["sources"]:
            try:
                s["rel"] = os.path.relpath(s["path"], p.parent)
            except ValueError:
                pass
        tmp = p.with_suffix(".kfn.tmp")
        try:
            tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8"); os.replace(tmp, p)
        except OSError as ex:  # (a read-only folder, a full disk, the file locked by another program)
            tmp.unlink(missing_ok=True)
            return QMessageBox.warning(self, APP, f"Couldn't save {p.name}:\n{ex.strerror or ex}")
        self.P["path"] = str(p); self.P.pop("imported_from", None); self.saved = True; self.update_title(); self.toast(f"Saved {p.stem}")

    def save_kpro2(self):
        """The edit as a Keyframe Pro project: sources, timelines, clip order and in / out (no speed, mirror or text)."""
        if not any(t["clips"] for t in self.P["timelines"]):
            return self.toast("Put some clips on a timeline first", 1500)
        was = self.project_file()
        d = str(Path(was).parent) if was else self.settings.value("dir", "")
        path, _ = self.ask_file(QFileDialog.getSaveFileName, self, "Save as kpro2", str(Path(d) / f"{Path(was).stem if was else 'Untitled'}.kpro2"),
                                              "Keyframe Pro project (*.kpro2)")
        if not path:
            return
        try:
            out = kpro.save_kpro2(path, self.serialize())
        except Exception as e:
            return self.toast(f"Can't save: {e}", 4000)
        self.toast(f"Saved {Path(out).name} for Keyframe Pro (clip speed, mirror and text aren't included)", 3500)

    def open_project(self):
        if not self.saved and self.P["sources"] and QMessageBox.question(self, APP, "Open another project? Unsaved changes here will be lost.") != QMessageBox.StandardButton.Yes:
            return
        d = str(Path(self.project_file()).parent) if self.project_file() else self.settings.value("dir", "")
        path, _ = self.ask_file(QFileDialog.getOpenFileName, self, "Open project", d, "Projects (*.kfn *.kpro2);;KickFrame Noob project (*.kfn);;"
                                              "Keyframe Pro project (*.kpro2);;All files (*.*)")
        if path:
            self.load_project(path)

    def load_project(self, path, data=None, saved=True):
        p = Path(path) if path else None
        imported = False
        try:
            if data is None:
                data = json.loads(p.read_text(encoding="utf-8"))
                if (data.get("_meta") or {}).get("format") == "kpro2":  # Keyframe Pro: saving makes a .kfn, the .kpro2 is never written to
                    data, imported = kpro.from_kpro2(data), True
            if data.get("app") not in ("KickFrameNoob", "KeyFrameNoob"):  # (KeyFrameNoob: projects saved under the app's old name)
                raise ValueError("Not a KickFrame Noob or Keyframe Pro project")
        except Exception as e:
            return self.toast(f"Can't open: {e}", 4000)
        self.pause(); self.engine.close()
        self.engine = frames.Engine(self.engine.cache.budget, on_frame=lambda s, f: self.bridge.frame_ready.emit(s, f),
                                    max_size=monitor_size())
        sources = []
        for s in data.get("sources", []):
            sp = Path(s.get("path", ""))
            if not sp.is_file() and s.get("rel") and p:
                alt = (p.parent / s["rel"]).resolve()
                if alt.is_file():
                    sp = alt
            try:
                info = frames.probe(sp)
                sources.append({**s, **info, "id": s["id"], "missing": False})
            except Exception:
                sources.append({**s, "missing": True})
        tls = data.get("timelines", [])
        if data.get("imported"):
            self.fill_imported(sources, tls, data["imported"])
        self.P = {"sources": sources, "timelines": tls, "path": str(p) if p and not imported else None, "base": data.get("base", 1),
                  "current": data.get("current") if any(t["id"] == data.get("current") for t in tls) else (tls[0]["id"] if tls else None)}
        if imported:
            self.P["imported_from"] = str(p); saved = False
        self.undo.clear(); self.redo.clear(); self.sel = None; self.keep = {"tl": {}, "src": {}, "ab": 0}; self.src_id = None; self.ab = None; self.removed = {}
        self.saved = saved; self.update_title()
        self.follow_clips(remap=False)
        missing = sum(1 for s in sources if s.get("missing"))
        t0 = self.cur_tl()
        self.set_mode("tl", frame=(t0.pop("frame", 0) or 0) if t0 else 0)
        if imported:
            sk = data["imported"].get("skippedTracks")
            self.toast(f"Opened Keyframe Pro project {p.stem} — Ctrl+S saves it as a KickFrame Noob project"
                       + (f" (only the first track came in; {sk} more skipped)" if sk else ""), 5000)
        if missing:
            self.toast(f"{missing} source{'s are' if missing > 1 else ' is'} missing — right-click it in Sources to relink", 5000)

    def fill_imported(self, sources, tls, imp):
        """A Keyframe Pro project leaves some things to the movies: "out -1" (to the end), and each
        timeline's frame rate and resolution, which follow its first clip."""
        by_id = {s["id"]: s for s in sources}
        for s in sources:
            if not s.get("fps"):
                s["fps"] = imp.get("fps") or 24  # missing movie: a guess until it's relinked
        for t in tls:
            self.fill_open_outs(t["clips"], by_id)
            first = next((by_id[c["src"]] for c in t["clips"] if by_id.get(c["src"]) and by_id[c["src"]].get("frames")), None)
            t["fps"] = first["fps"] if first else imp.get("fps") or 24
            t["width"], t["height"] = (first["width"], first["height"]) if first else (1920, 1080)
            total = sum(clip_len(c, by_id.get(c["src"]), t["fps"]) for c in t["clips"])
            if t.get("rOut") is not None:
                t["rOut"] = min(t["rOut"], total - 1)
            if not t.get("rIn") and (t.get("rOut") is None or t["rOut"] >= total - 1):
                t["rIn"] = t["rOut"] = None  # the whole thing = no range
            if (t.get("frame") or 0) >= total:
                t["frame"] = 0

    @staticmethod
    def fill_open_outs(clips, by_id):
        for c in clips:
            s = by_id.get(c["src"])
            if not s:
                continue
            if s.get("frames") and not s.get("missing"):
                if c["out"] < 0 or c.get("toEnd"):
                    c["out"] = s["frames"] - 1
                c.pop("toEnd", None)
                c["out"] = min(c["out"], s["frames"] - 1); c["in"] = min(c["in"], c["out"])
            elif c["out"] < 0:
                c["out"] = c["in"] + 23; c["toEnd"] = True  # missing: a 1 s stand-in, filled in on relink

    # ---- sources: relink a moved file, remove one
    def relink(self, s):
        d = str(Path(s["path"]).parent) if Path(s["path"]).parent.is_dir() else self.settings.value("dir", "")
        path, _ = self.ask_file(QFileDialog.getOpenFileName, self, f"Find {s['name']}", d, f"Videos (*{' *'.join(sorted(VIDEO_EXTS))});;All files (*.*)")
        if not path:
            return
        try:
            info = frames.probe(path)
        except Exception as e:
            return self.toast(f"Can't read {Path(path).name}: {e}", 4000)
        self.engine.forget(s)
        keep = {k: s.get(k) for k in ("id", "mIn", "mOut")}
        s.clear(); s.update({**info, **keep, "missing": False})
        for t in self.P["timelines"]:
            self.fill_open_outs(t["clips"], {s["id"]: s})
        self.follow_clips()
        self.settings.setValue("dir", str(Path(path).parent))
        self.invalidate(); self.changed(); self.render_panels()
        self.toast(f"Relinked {s['name']}")

    def remove_source(self, s):
        self.remove_sources([s])

    def selected_sources(self):
        return [x for x in (self.src_by_id(it.data(Qt.ItemDataRole.UserRole)) for it in self.src_list.selectedItems()) if x]

    def remove_sources(self, ss):
        """Take these videos out of the project (and their clips out of the timelines). One Ctrl+Z brings them all back."""
        if not ss:
            return self.toast("Select a video in Sources first", 900)
        ids = {s["id"] for s in ss}
        uses = sum(1 for t in self.P["timelines"] for c in t["clips"] if c["src"] in ids)
        what = f"“{ss[0]['name']}”" if len(ss) == 1 else f"These {len(ss)} videos"
        if uses and QMessageBox.question(self, APP, f"{what} {'is' if len(ss) == 1 else 'are'} used {uses}× in your timelines. "
                                                    f"Remove {'it' if len(ss) == 1 else 'them'} and those clips?") != QMessageBox.StandardButton.Yes:
            return
        self.pause(); self.push_undo()
        for t in self.P["timelines"]:
            t["clips"] = [c for c in t["clips"] if c["src"] not in ids]
        for s in ss:
            self.removed[s["id"]] = (s, self.src_index(s))  # Ctrl+Z brings it back (with its clips), in its place
        self.P["sources"] = [x for x in self.P["sources"] if x["id"] not in ids]
        for s in ss:
            self.engine.forget(s)
        if self.ab and ids & {self.ab["a"], self.ab["b"]}:
            self.ab = None
            if self.mode == "ab":
                self.mode = "tl"
        if self.src_id in ids:
            self.src_id = None
            if self.mode == "src":
                self.mode = "tl"
        self.sel = None if not self.selected_clip() else self.sel
        self.edited()
        if not uses:
            self.toast(f"Removed {what if len(ss) == 1 else f'{len(ss)} videos'} — Ctrl+Z brings {'it' if len(ss) == 1 else 'them'} back", 2000)

    def delete_key(self):
        """Delete / Backspace: the selected videos when the Sources list has the keyboard, else the selected clips."""
        if QApplication.focusWidget() is self.src_list and self.src_list.selectedItems():
            return self.remove_sources(self.selected_sources())
        self.delete_clip()

    def src_menu(self, pos):
        it = self.src_list.itemAt(pos)
        s = it and self.src_by_id(it.data(Qt.ItemDataRole.UserRole))
        if not s:
            return
        m = QMenu(self)
        m.addAction("Relink" if s.get("missing") else "Replace", lambda: self.relink(s))
        picked = self.selected_sources() if it.isSelected() else [s]
        picked = picked if s in picked else [s]
        m.addAction("Reload" if len(picked) == 1 else f"Reload {len(picked)} videos", lambda: self.reload_sources(picked))
        m.addAction("Remove" if len(picked) == 1 else f"Remove {len(picked)} videos", lambda: self.remove_sources(picked))
        m.exec(self.src_list.mapToGlobal(pos))

    def reload_sources(self, ss):
        """Right-click > Reload: read these videos from disk again (new length, frames and previews), whether or not
        they look changed. (Switching to another program and back already does this for videos that changed.)"""
        self.pause()
        done, bad = [], []
        for s in ss:
            self.previews.forget(s)
            (done if self.reload_source(s) else bad).append(s)
        gone = [s for s in bad if not Path(s["path"]).is_file()]
        for s in gone:
            self.engine.forget(s); s["missing"] = True
        self.invalidate(); self.f = clamp(self.f, 0, max(0, self.seq()["total"] - 1))
        self.render_panels(); self.viewer.update(); self.strip.update(); self.refresh()
        parts = [(f"Reloaded {done[0]['name']}" if len(done) == 1 else f"Reloaded {len(done)} videos") if done else "",
                 f"Missing now: {', '.join(s['name'] for s in gone[:3])}" if gone else "",
                 f"Couldn't read {', '.join(s['name'] for s in bad if s not in gone)}" if len(bad) > len(gone) else ""]
        self.toast(" · ".join(x for x in parts if x), 2500)

    def new_project(self):
        if not self.saved and self.P["sources"] and QMessageBox.question(self, APP, "Start a new project? Unsaved changes here will be lost.") != QMessageBox.StandardButton.Yes:
            return
        self.load_project(None, {"app": "KickFrameNoob", "sources": [], "timelines": []})

    # ---------------------------------------------------------------- export
    def export_dir(self):
        return self.settings.value("exportDir", str(Path(self.P["path"]).parent) if self.P.get("path") else str(Path.home()))

    def export_segments(self, F, lo=None, hi=None):
        """Each piece of the timeline (or the source) for ffmpeg; lo / hi: only frames lo..hi (Quick export)."""
        q, out = self.seq(), []
        r0 = lo or 0
        for seg in q["segs"]:
            a, b = seg["start"], seg["start"] + seg["len"] - 1
            if lo is not None:
                a, b = max(a, lo), min(b, hi)
                if a > b:
                    continue
            if not seg["src"] or seg["src"].get("missing"):
                raise ValueError(f"Source missing: {seg['src']['name'] if seg['src'] else '?'}")
            sf = self.src_frame(seg, a - seg["start"])
            n = round((b + 1 - r0) * F / q["fps"]) - round((a - r0) * F / q["fps"])
            if n < 1:
                continue
            # (a file whose first picture is stamped late, some AVIs: frame 0 is that picture, `lead` frames in)
            sf += seg["src"].get("lead", 0)
            out.append({"path": seg["src"]["path"], "start": max(0, (sf - 0.25) / seg["src"]["fps"]), "frames": n,
                        "srcFps": seg["src"]["fps"], "audio": bool(seg["src"].get("audio")), "speed": seg["speed"] or 1,
                        "flip": self.mode == "tl" and bool(seg["clip"] and seg["clip"].get("flip")),
                        "sar": seg["src"].get("sar", 1)})
        return out

    # Quick export GIF, made for Excel / PowerPoint: each frame is written as 6/100 s and holds 61.25 ms of the clip
    # (800/49 = 16.3 frames a second), 480 px wide (lighter to draw). Microsoft's programs show any frame of 5/100 s
    # or less for 10/100 s (a 20 fps GIF played at half speed), and hold a 6/100 s frame for 60 to 62.5 ms (Windows'
    # 15.6 ms timer steps, depending on how busy it is): in Excel, 60 ms of clip per frame ran 4% slow (a 10 s clock
    # took 10.4 s) and 62.5 ms slightly fast on lighter frames, so it's halfway: within about 2% either way.
    GIF_FPS, GIF_DELAY, GIF_WIDTH = 800 / 49, 6, 480
    GIF_RAM = 400 * 1024 ** 2  # (a minute of GIF at 480 × 270)

    def quick_export(self, fmt="mp4"):
        """Ctrl+Shift+E / the Quick export menu: pick a folder and name, then the In–Out range is exported with the
        usual settings, no settings window. MP4: the timeline's resolution and frame rate, Standard quality, sound.
        GIF: about 16 fps, timed for Excel / PowerPoint, 480 px wide (or less), looping, no sound. Text if it's shown."""
        if self.mode not in ("src", "tl"):
            return self.toast("Quick export works on a source or a timeline — leave A/B first", 2000)
        if not self.has_range():
            return self.toast("Set In and Out first (I / O), then Quick export that part", 2000)
        if not export.FFMPEG:
            return self.toast("ffmpeg isn't installed, so movies can't be exported", 3000)
        j = getattr(self, "quick_job", None)
        if j is not None and j.state == "running":
            return self.toast(f"Still exporting the last one… {round(j.progress * 100)}%", 1500)
        q = self.seq(); i, o = self.range()
        owner = self.cur_tl()["name"] if self.mode == "tl" else Path(self.src_by_id(self.src_id)["name"]).stem
        F, W, H = q["fps"], (q["w"] or 1920) // 2 * 2, (q["h"] or 1080) // 2 * 2
        if fmt == "gif":
            F = self.GIF_FPS  # (also from a slower timeline: its frames show twice now and then, at true speed)
            if W > self.GIF_WIDTH:
                W, H = self.GIF_WIDTH, max(2, round(H * self.GIF_WIDTH / W / 2) * 2)
            # ffmpeg holds every frame of a GIF in memory until it has picked the colours for all of them
            most = int(self.GIF_RAM / (W * H * 3 * F))
            if (o - i + 1) / q["fps"] > most:
                return self.toast(f"A GIF can be up to {most} seconds long — set a shorter In–Out (this is {(o - i + 1) / q['fps']:.0f} s)", 4000)
        self.pause()
        ext = "." + fmt
        p, _ = self.ask_file(QFileDialog.getSaveFileName, self, f"Quick export {fmt.upper()}", str(Path(self.export_dir()) / f"{owner} {i + 1}-{o + 1}{ext}"),
                                           "GIF animation (*.gif)" if fmt == "gif" else "MP4 movie (*.mp4)")
        if not p:
            return
        out = Path(p) if Path(p).suffix.lower() == ext else Path(p + ext)
        self.settings.setValue("exportDir", str(out.parent))  # next time it starts in the same folder
        try:
            segs = self.export_segments(F, i, o)
            spec = {"out": str(out), "fps": F, "width": W, "height": H, "crf": STANDARD_CRF,
                    "gif_delay": self.GIF_DELAY if fmt == "gif" else None,
                    "audio": fmt == "mp4" and any(sg["audio"] for sg in segs), "speed": "normal", "scrub": False,
                    "segments": segs, "format": fmt}
            if self.mode == "tl" and (self.caps_on or self.anns_on):  # the text and drawings you see, timed from In (in the timeline's own frames)
                t = self.cur_tl(); n = o - i + 1
                part = [{**c, "start": max(c["start"], i) - i, "len": min(c["start"] + c["len"], o + 1) - max(c["start"], i)}
                        for c in self.caps() if c["start"] <= o and c["start"] + c["len"] > i
                        and (self.anns_on if captions.is_ann(c) else self.caps_on)]
                if part:
                    spec["captions"] = (captions.ann_pictures([c for c in part if captions.is_ann(c)], W, H, t["width"], t["height"], q["fps"], n)
                                        + captions.export_pictures(part, W, H, t["width"], t["height"], q["fps"], n))
            self.quick_job = export.export_job(spec)
        except Exception as e:
            return self.toast(f"Quick export didn't start: {e}", 4000)
        self.toast(f"Quick export: {out.name}…", 1500)
        if getattr(self, "quick_timer", None) is None:
            self.quick_timer = QTimer(self); self.quick_timer.timeout.connect(self.quick_poll)
        self.quick_timer.start(500)

    def quick_poll(self):
        j = self.quick_job
        if j.state == "running":
            return self.toast(f"Quick export: {Path(j.final).name} — {round(j.progress * 100)}%", 1500)
        self.quick_timer.stop()
        if j.state == "done":
            self.toast(f"Saved {Path(j.final).name} in {Path(j.final).parent}" + (f" — {j.note}" if j.note else ""), 5000)
        elif j.state != "cancelled":
            self.toast(f"Quick export failed: {(j.error or '').splitlines()[-1] if j.error else '?'}", 6000)

    def open_export(self):
        if self.mode == "ab":
            return self.toast("Export works on a source or a timeline — leave A/B first", 2000)
        if not self.seq()["total"]:
            return self.toast("Nothing to export yet")
        if not export.FFMPEG:
            return QMessageBox.warning(self, APP, "ffmpeg isn't installed, so movies can't be exported.\nInstall it: winget install --id Gyan.FFmpeg -e")
        self.pause(); ExportDialog(self).exec()

    # ---------------------------------------------------------------- keys
    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.MouseMove and getattr(getattr(self, "strip", None), "forced", False) and not self.strip.drag \
                and obj is self.windowHandle():
            under = QApplication.widgetAt(QCursor.pos())  # (off the strip: the cursor of what's there now)
            if under is not self.strip:
                self.strip.forced = False
                self.windowHandle().setCursor(under.cursor() if under is not None else QCursor(Qt.CursorShape.ArrowCursor))
            return False
        if e.type() != QEvent.Type.KeyPress or not self.isActiveWindow() or QApplication.activePopupWidget():
            return False  # (a menu or drop-down list open: its arrows, Enter and Esc are its own)
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QSpinBox, QPlainTextEdit)) or (isinstance(fw, QComboBox) and fw.isEditable()):
            if e.key() == Qt.Key.Key_Escape and not isinstance(fw, QPlainTextEdit):  # (a text's box handles its own Esc)
                fw.clearFocus(); QTimer.singleShot(0, self.deselect_all)  # Esc in a number or name box: done, nothing picked
                return True
            return False  # typing in a box
        return self.key(e)

    def key(self, e):
        k, mods = e.key(), e.modifiers()
        if self.help.isVisible():
            if k in (Qt.Key.Key_Escape, Qt.Key.Key_Question):
                self.help.hide()
            return True
        if k == Qt.Key.Key_Question:
            self.help.open(); return True
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier); shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        K = Qt.Key
        if ctrl:
            acts = {K.Key_Z: lambda: self.undo_redo("redo" if shift else "undo", None), K.Key_Y: lambda: self.undo_redo("redo", None),
                    K.Key_D: self.duplicate_clip, K.Key_V: self.paste, K.Key_C: self.copy_selected}
            if k in acts:
                acts[k](); return True
            return False
        if alt and k in (K.Key_Left, K.Key_Right):
            self.move_clip(-1 if k == K.Key_Left else 1); return True
        step = 10 if shift else 1
        acts = {
            K.Key_Space: self.toggle_play, K.Key_Right: lambda: self.set_frame(self.f + step), K.Key_Left: lambda: self.set_frame(self.f - step),
            K.Key_Up: lambda: self.jump_seconds(-2), K.Key_Down: lambda: self.jump_seconds(2),
            K.Key_PageUp: lambda: self.jump_cut(-1), K.Key_PageDown: lambda: self.jump_cut(1), K.Key_Home: lambda: self.set_frame(self.range()[0]),
            K.Key_End: lambda: self.set_frame(self.range()[1]), K.Key_Delete: self.delete_key, K.Key_Backspace: self.delete_key,
            K.Key_Tab: lambda: self.show_timeline() if self.mode == "src" else self.open_source(self.src_by_id(self.src_id) or (self.P["sources"] or [None])[0]),
            K.Key_Backslash: self.strip.fit_all, K.Key_J: lambda: self.play(-1), K.Key_K: self.pause, K.Key_L: lambda: self.play(1),
            K.Key_I: self.set_in, K.Key_O: self.set_out, K.Key_U: self.clear_range, K.Key_E: lambda: self.add_current("after" if shift else "end"),
            K.Key_Q: lambda: self.trim_to_playhead("in"), K.Key_W: lambda: self.trim_to_playhead("out"), K.Key_S: self.split_clip,
            K.Key_M: lambda: self.flip_btn.toggle() if shift else self.toggle_mirror(),
            K.Key_1: lambda: self.text_on_row(1), K.Key_2: lambda: self.text_on_row(2),
            K.Key_3: lambda: self.text_on_row(3), K.Key_4: lambda: self.text_on_row(4),
            K.Key_A: self.new_annotation,
            K.Key_Escape: self.deselect_all,
            K.Key_P: lambda: (self.left_btn if shift else self.details_btn).toggle(),
            K.Key_Minus: lambda: self.prev_speed.setCurrentIndex(max(0, self.prev_speed.currentIndex() - 1)),
            K.Key_Equal: lambda: self.prev_speed.setCurrentIndex(min(len(PREVIEW_SPEEDS) - 1, self.prev_speed.currentIndex() + 1)),
        }
        if k in acts:
            acts[k](); return True
        return False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.help.isVisible():
            self.help.setGeometry(self.rect())

    # ---- other programs (version control) can replace the videos while you're away
    def app_state(self, st):
        """Switching to another program closes every video file (once playback stops), so version control can
        update them (Windows won't let a program replace a file another one has open). Coming back reloads any
        video that changed meanwhile."""
        if st == Qt.ApplicationState.ApplicationActive:
            if self.away:
                self.away = False; self.come_back()
        elif not self.away:
            self.away = True
            if not self.playing:
                self.let_go()

    def let_go(self):
        if self.let_go_files:
            return
        self.let_go_files = True
        for s in self.P["sources"]:  # how each file is now, to tell on coming back whether it was replaced
            try:
                st = os.stat(s["path"]); s["_stat"] = (st.st_size, st.st_mtime_ns)
            except OSError:
                s["_stat"] = None
        self.engine.release(); self.previews.let_go(True)

    def come_back(self):
        if not self.let_go_files:
            return
        self.let_go_files = False
        self.engine.away = False; self.previews.let_go(False)
        changed, gone = [], []
        for s in self.P["sources"]:
            try:
                st = os.stat(s["path"]); now = (st.st_size, st.st_mtime_ns)
            except OSError:
                now = None
            was = s.get("_stat")
            if s.get("missing"):
                if now is not None:  # back where it was (restored, or synced again)
                    changed.append(s)
            elif now is None:
                gone.append(s)
            elif was is not None and now != was:
                changed.append(s)
        for s in gone:
            self.engine.forget(s); s["missing"] = True
        reloaded = [s for s in changed if self.reload_source(s)]
        if reloaded or gone:
            self.invalidate(); self.f = clamp(self.f, 0, max(0, self.seq()["total"] - 1))
            self.render_panels(); self.viewer.update(); self.strip.update()
            names = [s["name"] for s in reloaded]
            self.toast((f"Updated: {', '.join(names[:3])}{' …' if len(names) > 3 else ''}" if names else "")
                       + (" · " if names and gone else "") + (f"Missing now: {', '.join(s['name'] for s in gone[:3])}" if gone else ""), 4000)
        self.refresh()

    def reload_source(self, s):
        """A video changed on disk: read it again (length, size, frames, previews); clips past its new end are cut
        to it. False if it can't be read (left as it was)."""
        try:
            info = frames.probe(s["path"])
        except Exception:
            return False
        self.engine.forget(s)
        keep = {k: s.get(k) for k in ("id", "mIn", "mOut")}
        s.clear(); s.update({**info, **keep, "missing": False})  # (and a new preview key: they're made afresh)
        last = s["frames"] - 1
        for k in ("mIn", "mOut"):
            if s.get(k) is not None and s[k] > last:
                s[k] = last
        for t in self.P["timelines"]:
            self.fill_open_outs(t["clips"], {s["id"]: s})
        self.follow_clips()
        return True

    def closeEvent(self, e):
        if not self.saved and self.P["sources"]:  # (as New project and Open do: ask before unsaved work is lost)
            self.pause()
            B = QMessageBox.StandardButton
            a = QMessageBox.question(self, APP, "Save your changes before closing?", B.Save | B.Discard | B.Cancel, B.Save)
            if a == B.Cancel or (a == B.Save and (self.save_project(), not self.saved)[1]):
                return e.ignore()  # (cancelled, or the save was cancelled)
        # Stop every background worker and wait for each to finish what it's doing (a second or so at most):
        # left running while Qt and Python shut down, one still making a preview or a frame crashed the app on closing.
        self.pause()
        if self.vb:
            self.vb.stop()
        self.sound.close()
        self.previews.stop()
        self.engine.close()
        for j in list(export.JOBS.values()):
            j.cancel()
        super().closeEvent(e)


# ---- for the playback report: anything on the window's thread that takes over 8 ms while playing
WIN = None


def watched(fn, label):
    def wrapper(*a, **k):
        r = WIN.report if WIN is not None else None
        if r is None:
            return fn(*a, **k)
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            d = time.perf_counter() - t
            if d > 0.008 and WIN.report is not None:
                WIN.report["work"].append((WIN.f, label, round(d * 1000)))
    wrapper.__name__ = fn.__name__
    return wrapper


for _name in ("on_vblank", "on_swap", "tick", "on_frame", "show_ram", "check_ram", "update_ui", "fill_cache", "render_details"):
    setattr(Main, _name, watched(getattr(Main, _name), _name))
Strip.paintEvent = watched(Strip.paintEvent, "strip")
audio.Player.pump = watched(audio.Player.pump, "sound")


def selftest():
    """Used by the .exe build on GitHub: ffmpeg there, a frame read exactly, an export made? 0 = all good."""
    CACHE_DIR.mkdir(exist_ok=True)
    out = CACHE_DIR / "selftest.txt"
    try:
        assert export.FFMPEG, "ffmpeg not found"
        clip = CACHE_DIR / "selftest.mp4"
        subprocess.run([export.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=1", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(clip)], check=True, creationflags=export.NO_WINDOW, timeout=120)
        info = frames.probe(clip)
        assert info["frames"] == 24 and info["fps"] == 24, f"probe gave {info}"
        got = threading.Event()
        eng = frames.Engine(64 * 1024 * 1024, on_frame=lambda s, f: got.set())
        src, img, t0 = {**info, "id": "test"}, None, time.time()
        while img is None and time.time() - t0 < 20:
            img = eng.frame(src, 12); got.wait(0.1); got.clear()
        eng.close()
        assert img is not None and img.width() == 320, "couldn't read frame 13"
        job = export.export_job({"out": str(CACHE_DIR / "selftest_out.mp4"), "fps": 24, "width": 320, "height": 180, "crf": 23,
                                 "audio": False, "speed": "normal", "scrub": False,
                                 "segments": [{"path": str(clip), "start": 0, "frames": 24, "srcFps": 24, "audio": False, "speed": 1, "flip": False}]})
        while job.state == "running":
            time.sleep(0.1)
        assert job.state == "done", f"export: {job.error}"
        out.write_text(f"ok\nffmpeg: {export.FFMPEG}\n", encoding="utf-8")
        return 0
    except Exception as e:
        out.write_text(f"FAILED: {e!r}\n{traceback.format_exc()}", encoding="utf-8")
        return 1


def log_errors():
    """As an .exe there's no console: send output and any crash to cache/log.txt, so there's something to look at."""
    if sys.stdout is not None and not FROZEN:
        faulthandler.enable()  # (run from a console: a hard crash shows where it happened there)
        return
    CACHE_DIR.mkdir(exist_ok=True)
    # log.txt; a second KickFrame Noob open at the same time writes log2.txt (and so on): sharing one file, the
    # newer one emptied it under the older one, which went on writing further along (a gap of blank bytes)
    for n in range(1, 10):
        log = CACHE_DIR / ("log.txt" if n == 1 else f"log{n}.txt")
        try:  # keep the last run's log as log_previous.txt: after a crash, starting again mustn't wipe what happened
            if log.exists() and log.stat().st_size:
                log.replace(log.with_name(log.stem + "_previous.txt"))
            break
        except PermissionError:  # (Windows) still open: another KickFrame Noob is writing it
            continue
        except OSError:
            break
    sys.stdout = sys.stderr = open(log, "w", encoding="utf-8", buffering=1)
    # a hard crash (inside Qt, ffmpeg or Python itself, which no Python error handler sees) still writes
    # where every thread was into the log
    faulthandler.enable(file=sys.stdout, all_threads=True)

    def hook(kind, err, tb):
        print("".join(traceback.format_exception(kind, err, tb)), flush=True)
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def bring_old_settings():
    """The app used to be called KeyframeNoob: the first time under its new name, bring its settings along (window
    layout, folders, zoom, text looks, annotation tools)."""
    new = QSettings()
    if new.allKeys():
        return
    old = QSettings("KeyframeNoob", "KeyframeNoob B")
    for k in old.allKeys():
        new.setValue(k, old.value(k))
    new.sync()


def main():
    # threads take turns on Python's lock every 1 ms (not 5): the frame readers can't hold up the
    # screen long enough to miss a refresh (at 60 fps there's 16.7 ms per refresh)
    sys.setswitchinterval(0.001)
    if sys.platform == "win32":
        # Windows' timer ticks every 15.6 ms unless a program asks for finer (media players do). Python's threads
        # take turns with timed waits, so a thread waiting for its turn could wait a whole tick: inside the app
        # the frame reader decoded ~7x slower than alone (SpeedTest), so letting go of a drag waited longer.
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
    frames.screen_priority()  # the window's thread goes first; frame readers give way (frames.background_priority)
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--speedtest" in sys.argv:  # SpeedTest.bat: how fast this PC jumps around in a video (decoder threads)
        out = CACHE_DIR / "speedtest.txt"
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with open(out, "a", encoding="utf-8") as fh:
            def say(line):
                print(line, flush=True); fh.write(line + "\n"); fh.flush()
            for a in sys.argv[1:]:
                if not a.startswith("--") and Path(a).exists():
                    frames.speed_test(a, say=say)
        print(f"\n(saved in {out})")
        sys.exit(0)
    log_errors()
    QApplication.setOrganizationName("KickFrameNoob"); QApplication.setApplicationName("KickFrameNoob")
    bring_old_settings()
    if USE_GL:  # show each picture at a screen refresh (see the note above class Viewer)
        from PySide6.QtGui import QSurfaceFormat
        fmt = QSurfaceFormat.defaultFormat(); fmt.setSwapInterval(1 if USE_VSYNC and not OS_VBLANK else 0); QSurfaceFormat.setDefaultFormat(fmt)
    if sys.platform == "win32":  # its own taskbar button and icon (run as a script, it would group with Python's)
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KickFrameNoob.Player")
        except Exception:
            pass
    app = QApplication(sys.argv)
    from PySide6.QtGui import QIcon
    if (RES / "icon.ico").is_file():  # (an .ico, not a .png: this repository keeps every .png in Git LFS)
        app.setWindowIcon(QIcon(str(RES / "icon.ico")))
    app.setStyle("Fusion")  # the same look on every PC (Windows 11's own style puts number-box arrows side by side)
    app.setPalette(dark_palette())
    app.setStyleSheet(QSS + spin_qss())
    w = Main(); w.show()
    files = [a for a in sys.argv[1:] if not a.startswith("--") and Path(a).exists()]
    proj = next((a for a in files if Path(a).suffix.lower() in PROJECT_EXTS), None)
    if proj:  # a .kfn double-clicked in Explorer: open that project
        w.load_project(proj)
    elif files:  # a video double-clicked in Explorer: just show it
        w.add_files(files, opened=True)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

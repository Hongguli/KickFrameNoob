"""KickFrame Noob — text captions: their layout and drawing, shared by the viewer and the export
(the export burns in pictures drawn by this same code, so the movie looks exactly like the viewer).

A caption: {"id", "start", "len" (timeline frames), "text", "row" (1 to 4, top to bottom on the timeline; row 1
is drawn on top of the others), "layer" (what versions with two rows read: 1 = row 1, 0 = the rest), "pos" ("bottom-left" / "bottom-center" / "bottom-right" / "top-left" / "top-center" / "top-right"), "font", "size"
(pixels of the video), "color", "bg" (dark box behind it)}."""
import base64
import math

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath

POSITIONS = [("bottom-left", "Bottom, Left"), ("bottom-center", "Bottom, Center"), ("bottom-right", "Bottom, Right"),
             ("top-left", "Top, Left"), ("top-center", "Top, Center"), ("top-right", "Top, Right")]


ROWS = 4
ANN_ROW = ROWS + 1  # annotations (drawings) have a row of their own, under the text rows
DEFAULT_POS = {1: "top-center", 2: "bottom-center", 3: "top-left", 4: "bottom-left"}  # where a row's first text goes


def is_ann(c):
    """An annotation: a drawing held over its frames ("kind": "ann", "marks": [...]), kept with the texts so it's
    moved, trimmed, picked, copied and undone the same way."""
    return c.get("kind") == "ann"


def row(c):
    """1 to 4, top to bottom (5: an annotation). (Texts from before there were four rows only have "layer": 1 = row 1,
    0 = row 2.)"""
    if is_ann(c):
        return ANN_ROW
    r = c.get("row")
    if isinstance(r, int) and 1 <= r <= ROWS:
        return r
    return 1 if c.get("layer") else 2


def set_row(c, r):
    c["row"] = r
    c["layer"] = 1 if r == 1 else 0  # (so a version with two rows still opens it: row 1 there, the rest on row 2)


def draw_order(c):
    """Sort key for drawing: row 4 first, row 1 last (on top)."""
    return -row(c)


def pos(c):
    p = c.get("pos")
    return "top-center" if p == "top" else "bottom-center" if p in ("bottom", None, "") else p


def font_for(c, k=1.0):
    f = QFont(c.get("font") or "Arial")
    f.setPixelSize(max(4, round(c.get("size", 48) * k)))
    return f


def box(c, W, H, k=1.0):
    """Where a caption goes in a W x H picture (k scales its size): its rectangle and wrapped lines."""
    f = font_for(c, k); fm = QFontMetricsF(f)
    size = f.pixelSize()
    padx, pady, lh = size * 0.25, size * 0.06, fm.height()  # the box hugs the text: a little room at the sides, less above and below
    maxw = W * 0.9 - padx * 2
    lines = []
    for para in str(c.get("text") or "").split("\n"):  # long lines wrap at the picture's edge
        line = ""
        for word in para.split(" "):
            nxt = f"{line} {word}" if line else word
            if line and fm.horizontalAdvance(nxt) > maxw:
                lines.append(line); line = word
            else:
                line = nxt
        lines.append(line)
    w = max(fm.horizontalAdvance(l) for l in lines) + padx * 2
    h = len(lines) * lh + pady * 2
    margin = H * 30 / 1080  # clear of the picture's edges: 30 px in a 1080-high picture (and as much for any other size)
    v, side = pos(c).split("-")
    x = margin if side == "left" else W - margin - w if side == "right" else (W - w) / 2
    y = margin if v == "top" else H - margin - h
    return {"rect": QRectF(x, y, w, h), "lines": lines, "font": f, "size": size, "lh": lh, "padx": padx, "pady": pady, "side": side}


def paint(p, c, W, H, k=1.0):
    """Draw a caption into a W x H picture with painter p."""
    b = box(c, W, H, k)
    if not any(l.strip() for l in b["lines"]):
        return
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True); p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    r = b["rect"]
    if c.get("bg"):
        path = QPainterPath(); path.addRoundedRect(r, b["size"] * 0.15, b["size"] * 0.15)
        p.fillPath(path, QColor(0, 0, 0, 204))  # 80%
    p.setFont(b["font"]); p.setPen(QColor(c.get("color") or "#ffffff"))
    fm = QFontMetricsF(b["font"])
    for i, line in enumerate(b["lines"]):
        cy = r.y() + b["pady"] + b["lh"] * (i + 0.5)
        lw = fm.horizontalAdvance(line)  # lines line up with the side the text sits on
        x = r.x() + b["padx"] if b["side"] == "left" else r.right() - b["padx"] - lw if b["side"] == "right" else r.center().x() - lw / 2
        p.drawText(QPointF(x, cy + (fm.ascent() - fm.descent()) / 2), line)
    p.restore()


def export_pictures(caps, W, H, tl_w, tl_h, fps, total):
    """Each caption drawn into a picture just big enough for it, to lay over the exported movie
    (export.py's 'captions': base64 PNG, its spot, and its start / end in seconds). Row 1 last, so on top."""
    k = min(W / tl_w, H / tl_h)
    out = []
    for c in sorted(caps, key=draw_order):
        if is_ann(c) or c["start"] >= total or not str(c.get("text") or "").strip():
            continue
        b = box(c, W, H, k)
        r = b["rect"]
        x0, y0 = math.floor(r.x()) - 2, math.floor(r.y()) - 2
        img = QImage(math.ceil(r.right()) - x0 + 2, math.ceil(r.bottom()) - y0 + 2, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img); p.translate(-x0, -y0); paint(p, c, W, H, k); p.end()
        ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.OpenModeFlag.WriteOnly); img.save(buf, "PNG"); buf.close()
        out.append({"png": base64.b64encode(bytes(ba)).decode(), "x": x0, "y": y0,
                    "start": c["start"] / fps, "end": min(c["start"] + c["len"], total) / fps})
    return out


# ---- annotations: marks drawn on the picture. A mark: {"tool": pen / marker / arrow / line / box / circle, "color",
# "w" (thickness, as a share of the picture's height), "pts": [[x, y], ...] (shares of its width and height: they
# stay put if the timeline's resolution changes; pen and marker: every point; the rest: start and end)}
TOOLS = [("pen", "Pen"), ("marker", "Marker"), ("arrow", "Arrow"), ("line", "Line"), ("box", "Box"), ("circle", "Circle"),
         ("eraser", "Eraser")]
COLORS = ["#ff3b30", "#ffcc00", "#34c759", "#32ade6", "#ffffff", "#000000"]
WIDTH_PX = [4, 8, 14, 22, 32, 46]  # thin to heaviest, in pixels of a 1080-high picture
WIDTHS = [px / 1080 for px in WIDTH_PX]


def mark_pen(m, W, H):
    from PySide6.QtGui import QPen
    marker = m["tool"] == "marker"
    col = QColor(m.get("color") or "#ff3b30")
    if marker:
        col.setAlpha(110)  # see-through
    pen = QPen(col, max(1.0, m.get("w", WIDTHS[1]) * H * (3 if marker else 1)))
    pen.setCapStyle(Qt.PenCapStyle.FlatCap if marker else Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def paint_mark(p, m, W, H):
    from PySide6.QtGui import QPolygonF
    pts = [QPointF(x * W, y * H) for x, y in m.get("pts") or []]
    if not pts:
        return
    pen = mark_pen(m, W, H)
    p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
    t = m["tool"]
    if t in ("pen", "marker"):
        if len(pts) == 1:
            p.drawPoint(pts[0]); return
        path = QPainterPath(pts[0])
        for a, b in zip(pts[1:], pts[2:]):  # smoothed through the points' midpoints
            path.quadTo(a, QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2))
        path.lineTo(pts[-1]); p.drawPath(path)
        return
    a, b = pts[0], pts[-1]
    if t == "box":
        p.drawRect(QRectF(a, b).normalized())
    elif t == "circle":
        p.drawEllipse(QRectF(a, b).normalized())
    else:  # line, arrow
        if t == "arrow":
            L = max(pen.widthF() * 4, H * 0.025); ang = math.atan2(b.y() - a.y(), b.x() - a.x())
            tip = [b, QPointF(b.x() - L * math.cos(ang - 0.45), b.y() - L * math.sin(ang - 0.45)),
                   QPointF(b.x() - L * math.cos(ang + 0.45), b.y() - L * math.sin(ang + 0.45))]
            back = QPointF(b.x() - L * 0.8 * math.cos(ang), b.y() - L * 0.8 * math.sin(ang))
            p.drawLine(a, back)
            p.setBrush(pen.color()); p.setPen(Qt.PenStyle.NoPen); p.drawPolygon(QPolygonF(tip))
        else:
            p.drawLine(a, b)


def paint_marks(p, marks, W, H):
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for m in marks:
        paint_mark(p, m, W, H)
    p.restore()


def mark_outline(m, W, H):
    """The mark as lines, in pixels (to tell if the eraser touches it)."""
    pts = [(x * W, y * H) for x, y in m.get("pts") or []]
    if m["tool"] in ("pen", "marker", "line", "arrow") or len(pts) < 2:
        return pts if m["tool"] in ("pen", "marker") else [pts[0], pts[-1]] if pts else []
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    if m["tool"] == "box":
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, abs(x1 - x0) / 2, abs(y1 - y0) / 2
    return [(cx + rx * math.cos(a * math.pi / 24), cy + ry * math.sin(a * math.pi / 24)) for a in range(49)]


def mark_hit(m, x, y, W, H, tol):
    """Is pixel x, y within tol (plus the mark's own half thickness) of the mark?"""
    line = mark_outline(m, W, H)
    tol += m.get("w", WIDTHS[1]) * H * (3 if m["tool"] == "marker" else 1) / 2
    if len(line) == 1:
        return math.hypot(x - line[0][0], y - line[0][1]) <= tol
    for (ax, ay), (bx, by) in zip(line, line[1:]):
        dx, dy = bx - ax, by - ay
        k = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
        if math.hypot(x - ax - k * dx, y - ay - k * dy) <= tol:
            return True
    return False


def ann_pictures(anns, W, H, tl_w, tl_h, fps, total):
    """Each annotation's drawing as a picture (only as big as the marks), for export.py's 'captions' list. The
    timeline's picture is fitted into W x H (as the movie is), so the marks land where they were drawn."""
    k = min(W / tl_w, H / tl_h); fw, fh = tl_w * k, tl_h * k; ox, oy = (W - fw) / 2, (H - fh) / 2
    out = []
    for c in anns:
        marks = c.get("marks") or []
        if not marks or c["start"] >= total:
            continue
        big = QImage(int(W), int(H), QImage.Format.Format_ARGB32_Premultiplied); big.fill(Qt.GlobalColor.transparent)
        p = QPainter(big); p.setClipRect(QRectF(ox, oy, fw, fh)); p.translate(ox, oy); paint_marks(p, marks, fw, fh); p.end()
        r = _used_rect(big)
        if r is None:
            continue
        img = big.copy(r)
        ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.OpenModeFlag.WriteOnly); img.save(buf, "PNG"); buf.close()
        out.append({"png": base64.b64encode(bytes(ba)).decode(), "x": r.x(), "y": r.y(),
                    "start": c["start"] / fps, "end": min(c["start"] + c["len"], total) / fps})
    return out


def _used_rect(img):
    """The smallest rectangle holding every pixel that isn't see-through (None: nothing drawn)."""
    import numpy as np
    from PySide6.QtCore import QRect
    a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, 3:img.width() * 4:4]  # alpha
    ys, xs = np.nonzero(a.any(axis=1))[0], np.nonzero(a.any(axis=0))[0]
    if not len(ys):
        return None
    return QRect(int(xs[0]), int(ys[0]), int(xs[-1] - xs[0] + 1), int(ys[-1] - ys[0] + 1))

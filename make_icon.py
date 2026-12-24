# Draws KickFrame Noob's icon (icon.ico, 16-256 px): python make_icon.py .   (needs Pillow and a heavy font)
# An amber square with "Kn" (KickFrame Noob) on it, in a dark rounded frame. Small sizes (16-32 px) get a bigger square and
# letters, so they stay readable.
import sys
from PIL import Image, ImageDraw, ImageFont

FONTS = ["/usr/share/fonts/opentype/inter/InterDisplay-Black.otf",  # Inter Display Black (the one used)
         "C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/arialbd.ttf"]  # stand-ins on Windows
N = 1024


def font(size):
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    raise SystemExit("no heavy font found: add one to FONTS")


TEXT = "Kn"


def draw(sq, letters):
    """sq: the amber square's share of the icon; letters: the letters' size against the square."""
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    m = 40  # the dark rounded frame
    d.rounded_rectangle([m, m, N - m, N - m], radius=210, fill=(36, 42, 52, 255))
    d.rounded_rectangle([m, m, N - m, N - m], radius=210, outline=(70, 80, 96, 255), width=14)
    s = int(N * sq); a = (N - s) // 2; b = a + s; rr = int(s * 0.12)
    d.rounded_rectangle([a, a, b, b], radius=rr, fill=(176, 108, 22, 255))  # the square's darker rim
    k = int(s * 0.045)
    d.rounded_rectangle([a + k, a + k, b - k, b - k], radius=rr - k, fill=(247, 178, 59, 255))  # its face
    hl = Image.new("RGBA", (N, N), (0, 0, 0, 0)); hd = ImageDraw.Draw(hl)  # a lighter band across the top
    hd.rounded_rectangle([a + k, a + k, b - k, a + k + int(s * 0.30)], radius=rr - k, fill=(255, 214, 128, 255))
    hd.rectangle([a + k, a + k + int(s * 0.18), b - k, a + k + int(s * 0.30)], fill=(0, 0, 0, 0))
    im.alpha_composite(hl)
    size = int(s * letters)
    while True:  # as big as fits: the letters stay inside the square
        f = font(size); l, t, r, bt = d.textbbox((0, 0), TEXT, font=f)
        if r - l <= s * 0.74 or size < 10:
            break
        size -= 8
    d.text(((N - (r - l)) / 2 - l, (N - (bt - t)) / 2 - t + s * 0.02), TEXT, font=f, fill=(31, 36, 44, 255))
    return im


big, small = draw(0.78, 0.56), draw(0.86, 0.62)
sizes = [256, 128, 64, 48, 32, 24, 16]
imgs = [(big if s >= 48 else small).resize((s, s), Image.LANCZOS) for s in sizes]
imgs[0].save(f"{sys.argv[1] if len(sys.argv) > 1 else '.'}/icon.ico", sizes=[(s, s) for s in sizes], append_images=imgs[1:])

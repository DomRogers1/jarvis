"""Generate the Jarvis arc-reactor icon set from one Pillow drawing.

Draws the reactor directly with Pillow primitives (no SVG rasterizer needed),
supersampled then downscaled for clean edges. Writes:
  src/app/localai.ico            -> PyInstaller exe / taskbar icon (multi-res)
  src/app/localai/ui/tray.png    -> 64px tray icon
  src/app/localai/ui/icon-256.png-> reference / large PNG
The scalable SVG master (icon.svg) is written separately by the build step.

Run:  python tools/make_icon.py
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "src" / "app"
UI = APP / "localai" / "ui"

NAVY = (10, 15, 26, 255)
BEZEL = (21, 94, 117, 255)
TEAL_DK = (14, 42, 53, 255)
CYAN = (34, 211, 238, 255)
CYAN_LT = (103, 232, 249, 255)
CORE_LT = (165, 243, 252, 255)
WHITE = (224, 253, 255, 255)


def draw(size: int, detailed: bool = True) -> Image.Image:
    ss = 8 if size <= 64 else 4           # supersample factor
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2
    R = S * 0.48

    def ring(rr, fill=None, outline=None, w=0.0):
        d.ellipse((c - rr, c - rr, c + rr, c + rr),
                  fill=fill, outline=outline, width=max(1, int(w)))

    ring(R, fill=NAVY)                                   # dark disc
    ring(R, outline=BEZEL, w=S * 0.015)
    ring(R * 0.88, outline=BEZEL, w=S * 0.05)            # outer bezel
    if detailed:                                         # segmented HUD tick ring
        n = 24
        r_in, r_out = R * 0.70, R * 0.82
        for i in range(n):
            a = 2 * math.pi * i / n
            d.line((c + r_in * math.cos(a), c + r_in * math.sin(a),
                    c + r_out * math.cos(a), c + r_out * math.sin(a)),
                   fill=CYAN, width=max(1, int(S * 0.012)))
    else:
        ring(R * 0.76, outline=CYAN, w=S * 0.06)         # simplified for tiny sizes
    ring(R * 0.60, outline=CYAN_LT, w=max(1, int(S * 0.013)))   # inner ring
    ring(R * 0.44, fill=TEAL_DK)                         # core well
    rt = R * 0.30                                        # triskelion triangle
    pts = [(c + rt * math.cos(-math.pi / 2 + 2 * math.pi * k / 3),
            c + rt * math.sin(-math.pi / 2 + 2 * math.pi * k / 3)) for k in range(3)]
    d.line([pts[0], pts[1], pts[2], pts[0]], fill=CORE_LT,
           width=max(1, int(S * 0.03)), joint="curve")
    ring(R * 0.10, fill=WHITE)                           # bright center
    return img.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = {s: draw(s, detailed=(s >= 48)) for s in sizes}

    ico = APP / "localai.ico"
    try:
        imgs[256].save(ico, format="ICO",
                       append_images=[imgs[s] for s in sizes if s != 256])
    except TypeError:   # older Pillow without append_images for ICO
        imgs[256].save(ico, format="ICO", sizes=[(s, s) for s in sizes])

    imgs[64].save(UI / "tray.png")
    imgs[256].save(UI / "icon-256.png")
    print("wrote", ico)
    print("wrote", UI / "tray.png")
    print("wrote", UI / "icon-256.png")
    # report embedded ico sizes
    with Image.open(ico) as im:
        print("ico sizes:", sorted(im.ico.sizes()) if hasattr(im, "ico") else "n/a")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Draw the STEMwerk toolbar icons for REAPER.

Each file holds three states side by side: normal, mouse over, pressed. Every size (100%, 150%
and 200%) is drawn on its own, so lines stay sharp, and the corners are really transparent.
Needs: cairosvg, numpy, opencv-python, Pillow.
"""
import argparse, io, math
from pathlib import Path
import cairosvg, cv2, numpy as np
from PIL import Image


def oversample(size):
    return 16 if size <= 64 else 4


RED, CYAN, PURPLE, GREEN, ORANGE, YELLOW, WHITE = "#ff5a3c", "#22bdf5", "#a855ff", "#5fe048", "#ff9a2e", "#ffdf45", "#f4f4f7"
# neon frame of the logo, clockwise from the top
STOPS = [(0, "#ff9ad0"), (45, "#ff9a3c"), (80, "#ffb52e"), (105, "#c8e81e"), (140, "#35e05a"), (180, "#10d8b0"),
         (215, "#12b8ff"), (255, "#3b7bff"), (285, "#b24dff"), (320, "#ff45d8"), (360, "#ff9ad0")]

def rgb(h): return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], "float32")

def frame(size, state):
    n = size * oversample(size); u = 60 / n
    yy, xx = (np.mgrid[0:n, 0:n].astype("float32") + .5) * u - 30
    q = np.hypot(np.maximum(abs(xx) - 18.2, 0), np.maximum(abs(yy) - 18.2, 0)) - 11.2   # rounded square
    ang = np.degrees(np.arctan2(xx, -yy)) % 360
    neon = np.stack([np.interp(ang, [s[0] for s in STOPS], [rgb(s[1])[c] for s in STOPS]) for c in range(3)], -1).astype("float32")
    t = np.clip((yy + 30) / 60, 0, 1)[..., None]
    top, bottom = {0: ("#10205a", "#040a2a"), 1: ("#23409c", "#0c1a58"), 2: ("#070d2c", "#101e54")}[state]
    bg = rgb(top) * (1 - t) + rgb(bottom) * t
    if state == 2: bg = bg * .62 + neon * .38                                           # pressed: lit from inside
    glow = np.exp(-np.maximum(-q, 0) / (2.0 if state else 1.5))[..., None] * {0: .30, 1: .55, 2: .55}[state]
    img = bg * (1 - glow) + neon * glow
    lw = max({0: 1.7, 1: 2.2, 2: 2.8}[state], 60 / size * (1.0 if state == 0 else 1.25))
    line = {0: .92, 1: 1.0, 2: 1.0}[state]
    edge = (q > -lw)[..., None]
    lit = neon + (255 - neon) * {0: 0, 1: .22, 2: .35}[state]
    img = np.where(edge, lit * line, img)
    return img, (q <= 0).astype("float32")[..., None]

DEFS = f'''<defs><linearGradient id="w" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#d5d6de"/></linearGradient>
<linearGradient id="b" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#0c69ad"/><stop offset=".45" stop-color="#35b0f5"/><stop offset="1" stop-color="#0c69ad"/></linearGradient>
<linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8af05a"/><stop offset="1" stop-color="#3cbf2c"/></linearGradient></defs>'''

def mic(cx, cy, s):
    return f'''<g transform="translate({cx} {cy}) scale({s})"><rect x="-6.5" y="-18" width="13" height="23" rx="6.5" fill="url(#w)"/>
<path d="M-11,-4 V-1 a11,11 0 0 0 22,0 V-4" fill="none" stroke="{WHITE}" stroke-width="2.9" stroke-linecap="round"/>
<path d="M0,10 V16 M-7,16.6 H7" fill="none" stroke="{WHITE}" stroke-width="2.9" stroke-linecap="round"/></g>'''

def bars(cx, cy, hs, col, step, w):
    n = len(hs)
    return "".join(f'<path d="M{cx + (i - (n - 1) / 2) * step:.2f},{cy - h} V{cy + h}" stroke="{col}" stroke-width="{w}" stroke-linecap="round"/>' for i, h in enumerate(hs))

def drum(cx, cy, s):
    return f'''<g transform="translate({cx} {cy}) scale({s})"><path d="M-15,-19 L-1.5,-6 M15,-19 L1.5,-6" stroke="{WHITE}" stroke-width="3" stroke-linecap="round"/>
<path d="M-14,-4 V10 a14,5.4 0 0 0 28,0 V-4 Z" fill="url(#b)"/><path d="M-14,9.6 a14,5.4 0 0 0 28,0" fill="none" stroke="{WHITE}" stroke-width="3" stroke-linecap="round"/>
<path d="M-6.4,1 V14 M6.4,1 V14" stroke="{WHITE}" stroke-width="1.9"/><ellipse cx="0" cy="-4" rx="14" ry="5.4" fill="{WHITE}" stroke="#bfc2d0" stroke-width="1.1"/></g>'''

def bass(cx, cy, s):
    return f'''<g transform="translate({cx} {cy}) rotate(38) scale({s})">
<rect x="-1.9" y="-25" width="3.8" height="27" fill="#d9dbe4"/><path d="M-2.4,-31.5 q2.4,-2 4.8,0 l.9,7.6 h-6.6 z" fill="url(#g)"/>
<path d="M-4.8,-30 h2.4 M-4.9,-26.6 h2.2 M2.4,-30 h2.4 M2.7,-26.6 h2.2" stroke="{GREEN}" stroke-width="1.9" stroke-linecap="round"/>
<path d="M-9.6,-6.5 C-11.5,-1.5 -7.2,.5 -9.2,5 C-12.6,12 -9,19.6 0,19.6 C9,19.6 12.4,12 9.4,5 C7.6,.8 10.6,-1 8,-4.6 C6.2,-6.8 4.6,-3 2.6,-1.8 H-2.6 C-5,-2.6 -7,-10.4 -9.6,-6.5 Z" fill="url(#g)"/>
<path d="M-3.4,3.4 h6.8 M-3.4,11.6 h6.8" stroke="#12331a" stroke-width="2.6" stroke-linecap="round"/></g>'''

def pads(x, y, dx, dy, r):
    return "".join(f'<circle cx="{x + (i % 2) * dx}" cy="{y + (i // 2) * dy}" r="{r}" fill="{c}"/><circle cx="{x + (i % 2) * dx}" cy="{y + (i // 2) * dy}" r="{r * .3}" fill="#081030" opacity=".6"/>'
                   for i, c in enumerate((RED, ORANGE, YELLOW, GREEN, CYAN, PURPLE)))

def arrow(x, y): return f'<path d="M{x},{y} h4.6" stroke="{WHITE}" stroke-width="2.7"/><path d="M{x + 3.8},{y - 4} l5.2,4 l-5.2,4 z" fill="{WHITE}"/>'

def echoes(cx, cy):
    out = ""
    for r, o, c in ((19, 1, RED), (25.6, .72, PURPLE), (32.2, .45, CYAN)):
        x, y = r * math.cos(.68), r * math.sin(.68)
        out += f'<path d="M{cx + x:.2f},{cy - y:.2f} A{r},{r} 0 0 1 {cx + x:.2f},{cy + y:.2f}" fill="none" stroke="{c}" stroke-width="3.1" stroke-linecap="round" opacity="{o}"/>'
    return out

def gear():
    teeth = "".join(f'<rect x="-4.3" y="-20.5" width="8.6" height="9" rx="1.8" transform="rotate({a})"/>' for a in range(0, 360, 45))
    return f'''<g transform="translate(30 30)"><g fill="url(#w)">{teeth}</g><circle r="12.2" fill="none" stroke="#e9eaf0" stroke-width="7"/>
<path d="M-5,.4 L-1.4,4.2 L5.4,-3.8" fill="none" stroke="{GREEN}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></g>'''

def tracks(small):
    """Four colored tracks: the four stems."""
    out = ""
    hs = [2, 4, 2.4, 4.4, 2.6, 1.8] if small else [1.6, 3.2, 2, 4.3, 2.6, 4.2, 2.2, 3.4, 1.8]
    for i, c in enumerate((RED, CYAN, PURPLE, GREEN)):
        y = 12.9 + i * 11.4
        out += f'<circle cx="12.4" cy="{y}" r="3.7" fill="{c}"/><rect x="19.6" y="{y - 4.9}" width="31.4" height="9.8" rx="2.6" fill="{c}" opacity=".26"/>' + bars(35.3, y, hs, c, 4.7 if small else 3.15, 2.6 if small else 1.75)
    return out

def explode(small):
    out = "".join(f'<rect x="9.6" y="{17.6 + i * 8.9}" width="15" height="7.2" rx="1.9" fill="{WHITE}"/><path d="M12.6,{21.2 + i * 8.9} h9" stroke="#1a2a5c" stroke-width="2.2" stroke-dasharray="{"" if small else "1.4 1"}"/>' for i in range(3))
    for i, c in enumerate((RED, CYAN, PURPLE, GREEN)):
        y = 13.6 + i * 10.9
        out += f'<path d="M26,30 C31,30 29.5,{y} 34,{y}" fill="none" stroke="{WHITE}" stroke-width="1.7"/><rect x="35" y="{y - 4}" width="15.4" height="8" rx="4" fill="{c}"/>'
    return out

GLYPHS = {
    "setup": lambda k: gear(),
    "all_stems": tracks,
    "vocals_only": lambda k: mic(30, 30.4, 1.0) + bars(12.6, 29, [3, 7, 3.6], RED, 4.1, 2.6) + bars(47.4, 29, [3.6, 7, 3], RED, 4.1, 2.6),
    "drums_only": lambda k: drum(30, 32.2, .98) + bars(11, 32, [3, 6.4], CYAN, 4, 2.4) + bars(49, 32, [6.4, 3], CYAN, 4, 2.4),
    "bass_only": lambda k: bass(27.4, 33.4, .86) + bars(12.4, 24, [2.6, 6, 3.2], GREEN, 4, 2.4) + bars(47.6, 38, [3.2, 6, 2.6], GREEN, 4, 2.4),
    "karaoke": lambda k: mic(30, 30.4, 1.0) + f'<path d="M14.6,45.4 L45.4,14.6" stroke="#0a1440" stroke-width="8.4" stroke-linecap="round"/><path d="M14.6,45.4 L45.4,14.6" stroke="{RED}" stroke-width="4.6" stroke-linecap="round"/>',
    "kit_split": lambda k: bars(16.6, 30, [3.4, 9, 13, 6], WHITE, 4, 2.6) + arrow(26, 30) + pads(39.8, 19.6, 9.6, 10.4, 4.2),
    "direct_kit": lambda k: drum(16.4, 32, .62) + arrow(27, 30) + pads(40.4, 19.6, 9.4, 10.4, 4.1),
    "vocals_hq": lambda k: mic(30, 25.4, .92) + f'<rect x="14" y="35.6" width="32" height="16" rx="4.6" fill="{RED}" stroke="#0a1440" stroke-width="1.6"/><text x="30" y="48.4" font-family="Montserrat" font-weight="800" font-size="14" text-anchor="middle" fill="#fff">HQ</text>',
    "vocals_dereverb": lambda k: mic(19.6, 30.4, .96) + echoes(13.6, 28),
    "explode_takes": explode,
}

def logo(path):
    """The lettering of the app logo, cut out of its dark background."""
    a = np.array(Image.open(path).convert("RGB")).astype("float32")
    al = np.clip((a.max(-1) - 95) / 90, 0, 1)
    al[:135] = 0; al[391:] = 0; al[:, :62] = 0; al[:, 466:] = 0; al[278:][np.ptp(a[278:], -1) > 45] = 0   # cut the neon ring off
    n, lab, st, _ = cv2.connectedComponentsWithStats((al > .5).astype("uint8"))
    keep = np.isin(lab, [i for i in range(1, n) if st[i][2] < 420 and st[i][4] > 2500 and 125 < st[i][1] < 330 and st[i][3] < 170])
    keep = cv2.dilate(keep.astype("uint8"), np.ones((5, 5)))
    al = al * keep;
    y, x = np.where(al > .3); c = np.dstack([a * al[..., None], al * 255])[y.min():y.max() + 1, x.min():x.max() + 1]
    return c / 255

def glyph(name, size, scale, lettering):
    n = size * oversample(size)
    if name == "main":
        w = int(n * .80 * min(scale, 1.03)); h = int(w * lettering.shape[0] / lettering.shape[1]); im = np.zeros((n, n, 4), "float32")
        r = cv2.resize(lettering, (w, h), interpolation=cv2.INTER_AREA if w < lettering.shape[1] else cv2.INTER_CUBIC); y, x = (n - h) // 2, (n - w) // 2; im[y:y + h, x:x + w] = r
        return np.clip(im, 0, 1)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 60" width="{n}" height="{n}">{DEFS}<g transform="translate(30 30) scale({scale}) translate(-30 -30)">{GLYPHS[name](size <= 30)}</g></svg>'
    g = np.array(Image.open(io.BytesIO(cairosvg.svg2png(svg.encode()))).convert("RGBA")).astype("float32") / 255
    return np.dstack([g[..., :3] * g[..., 3:], g[..., 3:]])

def strip(name, size, lettering):
    out = []
    for state in range(3):
        img, mask = frame(size, state)
        g = glyph(name, size, .93 if state == 2 else 1.0, lettering)
        sh = cv2.GaussianBlur(g[..., 3], (0, 0), size * oversample(size) / 60 * 1.1)[..., None] * .55     # soft shadow
        img = img * (1 - sh); img = img * (1 - g[..., 3:]) + g[..., :3] * 255 * {0: .97, 1: 1.0, 2: 1.0}[state]
        pm = cv2.resize(np.dstack([img * mask, mask * 255]).astype("float32"), (size, size), interpolation=cv2.INTER_AREA)
        a = pm[..., 3:] / 255; out.append(np.dstack([np.where(a > 0, pm[..., :3] / np.maximum(a, 1e-3), 0), pm[..., 3:]]))
    return Image.fromarray(np.clip(np.hstack(out).round(), 0, 255).astype("uint8"), "RGBA")

NAMES = ["setup", "main", "all_stems", "vocals_only", "drums_only", "bass_only", "karaoke", "kit_split", "direct_kit", "vocals_hq", "vocals_dereverb", "explode_takes"]
ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--logo", default=ROOT / "installer/assets/stemwerk.png")
    p.add_argument("--output", type=Path, default=ROOT / "scripts/reaper/assets/toolbar_icons")
    a = p.parse_args()
    lettering = logo(a.logo)

    def save(image, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, optimize=True)

    for name in NAMES:
        for size in (30, 45, 60):
            save(strip(name, size, lettering), a.output / f"strips_{size * 3}x{size}" / f"stemwerk_{name}_{size * 3}x{size}.png")
        for size in (24, 30, 36, 48, 64):
            save(strip(name, size, lettering).crop((0, 0, size, size)), a.output / "single" / f"stemwerk_{name}_{size}.png")
        save(strip(name, 256, lettering).crop((0, 0, 256, 256)), a.output / f"stemwerk_{name}.png")


if __name__ == "__main__":
    main()

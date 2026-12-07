"""Read and type on the KICC EasyPay (JoongAng PAY) TouchEn mTranskey keypad.

The keypad is a 4x3 grid (10 digits + 2 blanks, shuffled every time) above a bottom row
[backspace | 삭제 | 확인]. We screenshot the popup (sized 440x900), find the grid lines, classify each
cell against digit templates and click cell centres with real mouse events.

Templates: data/keypad_templates.npz ships the 10 digit glyphs (28x20 floats, nothing else).
Extra verified references (multi-reference matching) can be added with add_reference(); they are
stored per user in state/keypad_extra.npz.

Safety: unless all 10 digits are each found exactly once with good confidence, nothing is typed.
"""
from __future__ import annotations

import time

import numpy as np

from .common import DATA_DIR, P

TEMPLATES = DATA_DIR / "keypad_templates.npz"
SIZE = (20, 28)
MIN_SCORE = 0.80


def _cv2():
    import cv2
    return cv2


def _lines(mask_2d, axis, frac):
    hits = np.where(mask_2d.mean(axis=axis) > frac)[0]
    out = []
    for h in hits:
        if not out or h - out[-1][-1] > 2:
            out.append([h])
        else:
            out[-1].append(h)
    return [int(np.mean(g)) for g in out]


def find_grid(gray):
    """(row_lines, col_lines) of the digit area: 4 row lines, 5 col lines."""
    H, W = gray.shape
    lower = gray[H // 2:]
    rows = [r + H // 2 for r in _lines((lower < 215).astype(float), 1, 0.8)]
    best = None
    for i in range(len(rows) - 4):
        seg = rows[i:i + 4]
        gaps = np.diff(seg)
        if gaps.min() > 30 and gaps.max() - gaps.min() <= 3:
            best = seg
            break
    if best is None:
        raise RuntimeError(f"keypad grid rows not found: {rows}")
    band = gray[best[0]:best[-1]]
    cols = _lines((band < 215).astype(float), 0, 0.9)
    if len(cols) < 5 and len(cols) >= 3:
        step = int(np.median(np.diff(cols)))
        while len(cols) < 5 and cols[0] - step >= -2:
            cols.insert(0, max(cols[0] - step, 0))
        while len(cols) < 5:
            cols.append(min(cols[-1] + step, W - 1))
    if len(cols) != 5:
        raise RuntimeError(f"keypad grid cols not found: {cols}")
    return best, cols


def _glyph(cell):
    cv2 = _cv2()
    m = (cell < 160).astype(np.uint8)
    m[:3, :] = 0
    m[-3:, :] = 0
    m[:, :3] = 0
    m[:, -3:] = 0
    ys, xs = np.nonzero(m)
    if len(ys) < 15:
        return None
    g = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    return cv2.resize(g, SIZE, interpolation=cv2.INTER_AREA)


def cells(gray):
    rows, cols = find_grid(gray)
    out = []
    for r in range(3):
        for c in range(4):
            y0, y1, x0, x1 = rows[r] + 2, rows[r + 1] - 1, cols[c] + 2, cols[c + 1] - 1
            out.append(((x0 + x1) // 2, (y0 + y1) // 2, gray[y0:y1, x0:x1]))
    return out, rows, cols


def load_templates(extra=True):
    """{digit: [glyph, ...]}: shipped templates + per-user extra references."""
    z = np.load(TEMPLATES)
    t = {k: [z[k]] for k in z.files if not k.startswith("x")}
    paths = [P.state_dir / "keypad_extra.npz"] if extra else []
    for p in paths:
        if p.exists():
            zx = np.load(p)
            for k in zx.files:
                if k.startswith("x"):
                    t.setdefault(k[1], []).append(zx[k])
    return t


def add_reference(png, layout):
    """Store the glyphs of a VERIFIED keypad screenshot (layout = 12 digits/None, row by row)."""
    cv2 = _cv2()
    path = P.state_dir / "keypad_extra.npz"
    z = dict(np.load(path)) if path.exists() else {}
    cs, _, _ = cells(cv2.imread(str(png), cv2.IMREAD_GRAYSCALE))
    for (x, y, cell), d in zip(cs, layout):
        g = _glyph(cell)
        if d is None:
            assert g is None, "blank cell has ink"
            continue
        n = sum(1 for k in z if k.startswith(f"x{d}_"))
        z[f"x{d}_{n}"] = g
    np.savez(path, **z)


def _score(a, b):
    a = a - a.mean()
    b = b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-9))


def read_layout(gray, templates=None):
    """-> ({digit: (x, y)}, (ok_x, ok_y), details). Raises if not confident."""
    T = templates or load_templates()
    cs, rows, cols = cells(gray)
    pos, details = {}, []
    for x, y, cell in cs:
        g = _glyph(cell)
        if g is None:
            details.append(None)
            continue
        scores = sorted(((max(_score(g, tt) for tt in ts), d) for d, ts in T.items()), reverse=True)
        (s1, d1), (s2, _) = scores[0], scores[1]
        details.append((d1, round(s1, 3), round(s2, 3)))
        if s1 < MIN_SCORE or s1 - s2 < 0.05:
            raise RuntimeError(f"unsure about key at ({x},{y}): {scores[:3]}")
        if d1 in pos:
            raise RuntimeError(f"digit {d1} found twice")
        pos[d1] = (x, y)
    if sorted(pos) != list("0123456789"):
        raise RuntimeError(f"digits found: {sorted(pos)}")
    step = rows[3] - rows[2]
    ok = ((cols[2] + cols[4]) // 2, rows[3] + step // 2)      # 확인 spans the last two columns
    return pos, ok, details


def render_synthetic(layout, templates=None, W=440, H=900, top=520, cell_h=70, scale=2, noise=0, seed=0):
    """Draw a fake keypad screenshot (for tests): 12 cells (digits/None) row by row, grid lines,
    and a bottom row. Glyphs come from the shipped templates."""
    cv2 = _cv2()
    T = templates or load_templates(extra=False)
    rng = np.random.default_rng(seed)
    img = np.full((H, W), 255, np.uint8)
    rows = [top + i * cell_h for i in range(5)]
    cols = [0, 110, 220, 330, W - 1]
    for y in rows:
        img[y:y + 2, :] = 180
    for x in cols:
        img[rows[0]:rows[3], max(0, x - 1):x + 1] = 180
    for idx, d in enumerate(layout):
        if d is None:
            continue
        r, c = divmod(idx, 4)
        g = T[str(d)][0]
        big = cv2.resize(g, (SIZE[0] * scale, SIZE[1] * scale), interpolation=cv2.INTER_NEAREST)
        ink = (big > 0.5)
        cy = (rows[r] + rows[r + 1]) // 2
        cx = (cols[c] + cols[c + 1]) // 2
        y0, x0 = cy - ink.shape[0] // 2, cx - ink.shape[1] // 2
        patch = img[y0:y0 + ink.shape[0], x0:x0 + ink.shape[1]]
        patch[ink] = 40
    if noise:
        img = np.clip(img.astype(int) + rng.integers(-noise, noise + 1, img.shape), 0, 255).astype(np.uint8)
    return img


def enter_pin(page, pin: str, shot_prefix: str, log=print, press_ok=True):
    """Type `pin` on the keypad in `page` (the EasyPay popup). Returns True if typed."""
    cv2 = _cv2()
    page.wait_for_timeout(800)
    page.screenshot(path=shot_prefix + "_keypad.png")
    gray = cv2.imread(shot_prefix + "_keypad.png", cv2.IMREAD_GRAYSCALE)
    pos, ok, details = read_layout(gray)
    log(f"keypad layout read: {details}")
    for ch in pin:
        x, y = pos[ch]
        page.mouse.click(x, y)
        time.sleep(0.25)
    page.screenshot(path=shot_prefix + "_typed.png")
    if press_ok:
        page.mouse.click(*ok)
    return True

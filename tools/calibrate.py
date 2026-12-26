# /// script
# requires-python = ">=3.10"
# dependencies = ["bleak", "pillow", "numpy", "scipy"]
# ///
"""Measure the YMP-04's byte substitution table from photos of printed charts.

  uv run tools/calibrate.py print                 # prints two labels
  uv run tools/calibrate.py solve chart1.png chart2.png \\
      --corners1 X,Y X,Y X,Y X,Y --corners2 X,Y X,Y X,Y X,Y

Each chart shows all 256 byte values, in a different order, between two rows of
marker dashes. Photograph each label from straight above at 2 px/dot or more.
The corners are the centres of the four outermost marker dashes, listed
clockwise as seen in the photo, starting anywhere.

Method: model the photo as a perspective view of the chart blurred by a Gaussian,
solve by least squares for the 8 dots printed per value, then pick the best
one-to-one table. Alternate that with refining the perspective.
"""
import argparse
import asyncio
import random
import sys
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from PIL import Image, ImageOps
from scipy.ndimage import binary_dilation, gaussian_filter, map_coordinates
from scipy.optimize import least_squares, linear_sum_assignment
from scipy.sparse.linalg import lsqr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yell_print import ENCODE, connect_and  # noqa: E402

COLS, CELL_ROWS, CELL, MARK, GAP = 12, 22, 11, 8, 6
W, H = COLS * 8, CELL_ROWS * CELL + 2 * (MARK + GAP)
PATTERNS = ((np.arange(256)[:, None] >> np.arange(7, -1, -1)) & 1).astype(float)


def order(seed):
    v = list(range(256))
    random.Random(seed).shuffle(v)
    return v + [0x00, 0xFF, 0xF0, 0x0F] * 2      # fill the last row


def chart(seed):
    """Raw raster bytes, H rows of COLS bytes."""
    v = np.array(order(seed), np.uint8).reshape(CELL_ROWS, COLS)
    row = lambda value, n: np.full((n, COLS), value, np.uint8)
    return np.vstack([row(255, MARK), row(0, GAP), v.repeat(CELL, 0), row(0, GAP), row(255, MARK)])


def chart_image(seed):
    return ImageOps.invert(Image.frombytes("1", (W, H), chart(seed).tobytes()).convert("L"))


async def print_charts(pr):
    for seed in (1, 2):
        await pr.print_image(chart_image(seed), encode=False)
        await asyncio.sleep(1)


def homography(src, dst):
    a, b = [], []
    for (x, y), (u, v) in zip(src, dst):
        a += [[x, y, 1, 0, 0, 0, -x * u, -y * u], [0, 0, 0, x, y, 1, -x * v, -y * v]]
        b += [u, v]
    return np.append(np.linalg.solve(np.array(a, float), b), 1).reshape(3, 3)


class Photo:
    """One chart photo. Warp parameters: 8 corner offsets, dash phase, 4 paper-curl terms."""

    def __init__(self, path, corners, seed):
        im = 255 - np.asarray(ImageOps.exif_transpose(Image.open(path)).convert("L"), float)
        c = np.array(corners, float)
        x0, y0 = np.maximum(c.min(0) - 15, 0).astype(int)
        x1, y1 = (c.max(0) + 15).astype(int)
        self.im, self.base = im[y0:y1, x0:x1], c - [x0, y0]
        self.high = self.im - gaussian_filter(self.im, 25)
        self.p, self.values = np.zeros(13), np.array(order(seed))
        cols = (chart(seed).astype(int)[:, :, None] * 8 + np.arange(8)).ravel()
        self.select = sp.csr_matrix((np.ones(H * W), (np.arange(H * W), cols)), shape=(H * W, 2048))
        h, w = self.im.shape
        y, x = np.mgrid[-1:1:h * 1j, -1:1:w * 1j]
        self.poly = np.stack([(x**i * y**j).ravel() for i in range(4) for j in range(6 - i)], 1)

    def locate(self, p, X, Y):
        u = p[8]
        m = homography([(u, 4), (88 + u, 4), (88 + u, H - 4), (u, H - 4)], self.corners + p[:8].reshape(4, 2))
        w = m[2, 0] * X + m[2, 1] * Y + 1
        t = 2 * Y / H - 1
        b = 1 - t * t
        return ((m[0, 0] * X + m[0, 1] * Y + m[0, 2]) / w + b * (p[9] + p[11] * t),
                (m[1, 0] * X + m[1, 1] * Y + m[1, 2]) / w + b * (p[10] + p[12] * t))

    def profile(self, turn, phase):
        """Quick look: normalised brightness of the 8 dots for every value."""
        self.corners = np.roll(self.base, turn, 0)
        p = np.zeros(13)
        p[8] = phase
        X, Y = np.meshgrid(np.arange(W) + .5, MARK + GAP + np.arange(CELL_ROWS) * CELL + CELL / 2)
        x, y = self.locate(p, X, Y)
        cells = sum(map_coordinates(self.high, [y + d * (y[1, 0] - y[0, 0]), x + d * (x[1, 0] - x[0, 0])],
                                    order=1, mode="nearest") for d in (-.22, 0, .22)).reshape(-1, 8)
        out, n = np.zeros((256, 8)), np.bincount(self.values, minlength=256)
        np.add.at(out, self.values, cells)
        out = out / n[:, None]
        out -= out.mean(0)
        return out / np.linalg.norm(out)

    def blur(self, p, sigma):
        Y, X = np.mgrid[0:H, 0:W] + .5
        px, py = self.locate(p, X, Y)
        ix, iy = np.round(px).astype(int), np.round(py).astype(int)
        h, w = self.im.shape
        dot = np.arange(H * W).reshape(H, W)
        r, c, v = [], [], []
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                x, y = ix + dx, iy + dy
                ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
                r.append((y * w + x)[ok])
                c.append(dot[ok])
                v.append(np.exp(-((x - px)**2 + (y - py)**2) / (2 * sigma**2))[ok] / (2 * np.pi * sigma**2))
        return sp.csr_matrix((np.concatenate(v), (np.concatenate(r), np.concatenate(c))), shape=(h * w, H * W))

    def mask(self, p):
        Y, X = np.mgrid[0:H, 0:W] + .5
        px, py = self.locate(p, X, Y)
        m = np.zeros(self.im.shape, bool)
        m[np.clip(np.round(py).astype(int), 0, m.shape[0] - 1),
          np.clip(np.round(px).astype(int), 0, m.shape[1] - 1)] = True
        return binary_dilation(m, iterations=2).ravel()

    def refine(self, dots, sigma):
        ink, m = self.select @ dots.ravel(), self.mask(self.p)
        q = np.linalg.qr(self.poly[m])[0]
        flat = lambda a: a - q @ (q.T @ a)
        y = flat(self.im.ravel()[m] / 100)

        def residual(d):
            v = flat((self.blur(self.p + d, sigma) @ ink)[m])
            return np.r_[v * (v @ y) / (v @ v) - y, d * .3]
        self.p = self.p + least_squares(residual, np.zeros(13), diff_step=.02, x_scale=.3, max_nfev=6).x


def solve_dots(photos, sigma, lam=.15):
    a, b = [], []
    for i, ph in enumerate(photos):
        m = ph.mask(ph.p)
        light = [sp.csr_matrix((m.sum(), q.poly.shape[1])) for q in photos]
        light[i] = sp.csr_matrix(ph.poly[m] * 3)
        a.append(sp.hstack([(ph.blur(ph.p, sigma) @ ph.select)[m]] + light))
        b.append(ph.im.ravel()[m] / 100)
    a, b = sp.vstack(a).tocsr(), np.concatenate(b)
    extra = a.shape[1] - 2048
    reg = sp.diags(np.r_[np.full(2048, lam), np.zeros(extra)])
    z = lsqr(sp.vstack([a, reg]).tocsr(), np.r_[b, np.full(2048, .4 * lam), np.zeros(extra)], iter_lim=150)[0]
    return z[:2048].reshape(256, 8), np.linalg.norm(a @ z - b) / np.linalg.norm(b - b.mean())


def assign(dots):
    """Best one-to-one table value -> pattern, and the dots it implies."""
    lo, hi = np.percentile(dots, 20), np.percentile(dots, 85)
    for _ in range(4):
        cost = ((dots[:, None] - (lo + (hi - lo) * PATTERNS))**2).sum(2)
        table = linear_sum_assignment(cost)[1]
        black = PATTERNS[table] > 0
        lo, hi = dots[~black].mean(), dots[black].mean()
    return table, lo + (hi - lo) * PATTERNS[table]


def solve(photos, log=print):
    looks = [[(t, u, ph.profile(t, u)) for t in range(4) for u in np.arange(0, 8, .5)] for ph in photos]
    score, a, b = max(((float((x[2] * y[2]).sum()), x[:2], y[:2]) for x in looks[0] for y in looks[1]),
                      key=lambda s: s[0])
    log(f"alignment: charts correlate at {score:.2f}")
    for ph, (turn, phase) in zip(photos, (a, b)):
        ph.corners = np.roll(ph.base, turn, 0)
        ph.p[8] = phase
    sigma = 1.2
    for step in range(9):
        if step == 3:
            sigma = min((.7, .9, 1.1, 1.3), key=lambda s: solve_dots(photos, s)[1])
        dots, res = solve_dots(photos, sigma)
        ideal = assign(dots)[1]
        log(f"step {step + 1}/9: residual {res:.3f}")
        for ph in photos:
            ph.refine((dots + ideal) / 2, sigma)
    table = assign(solve_dots(photos, sigma)[0])[0]
    single = [assign(solve_dots([ph], sigma, .2)[0])[0] for ph in photos]
    return table, float((PATTERNS[single[0]] == PATTERNS[single[1]]).mean())


def point(s):
    x, y = s.split(",")
    return float(x), float(y)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("print")
    s = sub.add_parser("solve")
    s.add_argument("chart1")
    s.add_argument("chart2")
    for n in "12":
        s.add_argument(f"--corners{n}", nargs=4, type=point, required=True, metavar="X,Y")
    a = p.parse_args()
    if a.cmd == "print":
        return asyncio.run(connect_and(print_charts))
    table, agree = solve([Photo(a.chart1, a.corners1, 1), Photo(a.chart2, a.corners2, 2)])
    print(f"charts solved separately agree on {agree:.1%} of dots (50% = chance)")
    print(f"self-inverse entries: {(table[table] == np.arange(256)).sum()}/256")
    encode = np.argsort(table).astype(np.uint8).tobytes()
    print(f"entries matching yell_print.ENCODE: {sum(x == y for x, y in zip(encode, ENCODE))}/256")
    print("ENCODE = bytes.fromhex(")
    for i in range(0, 256, 32):
        print(f'    "{encode[i:i + 32].hex()}"')
    print(")")


if __name__ == "__main__":
    main()

"""X5 雙魚眼拼接：校準投影 + 沿接縫的視差對齊（DP）+ 亮度匹配 + 窄接縫"""
from pathlib import Path

import cv2
import numpy as np

import strip as st

P = np.load(Path(__file__).with_name("lens.npy"))


def _exp(w):
    return cv2.Rodrigues(np.asarray(w, float))[0]


RB = _exp(P[5:8])
SEAM = 89.85
WARP = 15.0  # 幾何修正往兩側淡出的角度
FEATHER = 0.5
PPD, PMAX, DP = 8, 4.5, 0.125
NPHI = 2880
TH0, TH1 = 85.0, 95.0
PH = np.arange(NPHI) * 360 / NPHI
# 機身遮擋：A 可用上限、B 可用下限（度）
LIM_A = np.interp(PH, [0, 48, 60, 70, 82, 100, 110, 120, 134, 360], [97, 97, 96.2, 94, 91.8, 91.8, 93.4, 95.6, 97, 97])
LIM_B = np.interp(PH, [0, 48, 60, 70, 80, 100, 110, 120, 134, 360], [84, 84, 84, 86.6, 87.9, 87.9, 87, 85, 84, 84])
_tab_th = np.linspace(0, np.pi * 0.62, 4096)


def _proj(d, size, flip):
    c = (P[3:5] if flip else P[1:3]) * size / 1920
    return st.project(d @ RB if flip else d, size, P[0], c, flip)


def _strip_maps(size, _c={}):  # noqa: B006 刻意當快取
    if size not in _c:
        t, p = np.meshgrid(np.deg2rad(np.arange(TH0, TH1, 1 / PPD)), np.deg2rad(PH), indexing="ij")
        d = np.stack([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)], -1)
        _c[size] = _proj(d, size, False), _proj(d, size, True)
    return _c[size]


def analyse(left, right):
    """單格：回傳 (視差代價 [φ, p], 對數亮度差 [φ, 3])"""
    ma, mb = _strip_maps(left.shape[0])
    a = cv2.remap(left, *ma, cv2.INTER_LINEAR).astype(np.float32)
    b = cv2.remap(right, *mb, cv2.INTER_LINEAR).astype(np.float32)
    pad = 40

    def hp(x):
        y = cv2.copyMakeBorder(cv2.GaussianBlur(x, (0, 0), 1.0), 0, 0, pad, pad, cv2.BORDER_WRAP)
        return np.concatenate([x / 2.5, np.gradient(y, axis=1)[:, pad:-pad], np.gradient(y, axis=0)[:, pad:-pad]], 2)

    g0 = int((SEAM - 1 - TH0) * PPD), int((SEAM + 1 - TH0) * PPD)
    g = np.log(a[g0[0] : g0[1]].mean(0) + 4) - np.log(b[g0[0] : g0[1]].mean(0) + 4)
    gs = np.median(g, 0)
    fa, fb = hp(a * np.exp(-gs / 2)), hp(b * np.exp(gs / 2))
    ps = np.arange(-0.5, PMAX, DP * 2)
    us = np.arange(-2.2, 2.21, 1 / PPD)
    cost = np.empty((len(ps), NPHI), np.float32)
    for i, p in enumerate(ps):
        ta, tb = SEAM + us + p / 2, SEAM + us - p / 2
        ra, rb = np.round((ta - TH0) * PPD).astype(int), np.round((tb - TH0) * PPD).astype(int)
        e = np.minimum(np.abs(fa[ra] - fb[rb]).mean(2), 25)
        ok = ((ta[:, None] < LIM_A) & (tb[:, None] > LIM_B)).astype(np.float32)
        num = cv2.blur(cv2.copyMakeBorder((e * ok).sum(0, keepdims=True), 0, 0, pad, pad, cv2.BORDER_WRAP), (13, 1))[0, pad:-pad]
        den = cv2.blur(cv2.copyMakeBorder(ok.sum(0, keepdims=True), 0, 0, pad, pad, cv2.BORDER_WRAP), (13, 1))[0, pad:-pad]
        cost[i] = np.where(den > 3, num / np.maximum(den, 1), 25)
    return cost[:, ::4].T, (a[:, ::4], b[:, ::4])


def solve(costs, gains, sigma_t=1.5):
    """整段：時間平滑後沿方位角做 Viterbi，回傳每格 (p[φ], gain[φ,3])"""
    c = np.stack(costs)
    n = len(c)
    k = np.exp(-0.5 * (np.arange(-4, 5) / sigma_t) ** 2)
    k /= k.sum()
    c = sum(w * c[np.clip(np.arange(n) + j, 0, n - 1)] for j, w in zip(range(-4, 5), k, strict=True))
    ps = np.arange(-0.5, PMAX, DP * 2)
    m = len(ps)
    pen = 2.2 * np.minimum(np.abs(np.subtract.outer(np.arange(m), np.arange(m))), 5)
    prior = 0.12 * np.abs(ps - 0.3)
    out = []
    for f in range(n):
        u = np.vstack([c[f, -60:], c[f], c[f, :60]]) + prior
        acc, bp = u[0], []
        for row in u[1:]:
            q = acc[:, None] + pen
            j = q.argmin(0)
            bp.append(j)
            acc = q[j, np.arange(m)] + row
        s = [acc.argmin()]
        for j in bp[::-1]:
            s.append(j[s[-1]])
        out.append(ps[np.array(s[::-1])][60:-60])
    p = np.stack(out)
    p = sum(w * p[np.clip(np.arange(n) + j, 0, n - 1)] for j, w in zip(range(-4, 5), k, strict=True))

    def circ(x, s):
        r = int(s * 4)
        y = np.concatenate([x[-r:], x, x[:r]])
        kk = np.exp(-0.5 * (np.arange(-r, r + 1) / s) ** 2)
        kk /= kk.sum()
        return np.apply_along_axis(lambda v: np.convolve(v, kk, "same"), 0, y)[r:-r]

    p = np.stack([circ(np.interp(np.arange(NPHI), np.arange(0, NPHI, 4), x, period=NPHI)[:, None], 6)[:, 0] for x in p])
    # 對齊後才比亮度：取接縫兩側同一物體的列，並以方位角中位數排除殘餘錯位
    us = np.arange(-1.5, 1.51, 0.25)
    col = np.arange(NPHI // 4)
    g = []
    for q, (a, b) in zip(p[:, ::4], gains, strict=True):
        ta, tb = SEAM + us[:, None] + q / 2, SEAM + us[:, None] - q / 2
        ok = (ta < LIM_A[::4]) & (tb > LIM_B[::4])
        ia, ib = (np.clip(np.round((t - TH0) * PPD).astype(int), 0, len(a) - 1) for t in (ta, tb))
        w = ok[..., None] + 1e-6
        x = np.log((a[ia, col] * w).sum(0) / w.sum(0) + 8) - np.log((b[ib, col] * w).sum(0) / w.sum(0) + 8)
        r = 20
        y = np.concatenate([x[-r:], x, x[:r]])
        x = np.median(np.lib.stride_tricks.sliding_window_view(y, 2 * r + 1, axis=0), -1)
        g.append(np.stack([np.interp(np.arange(NPHI), np.arange(0, NPHI, 4), x[:, c], period=NPHI) for c in range(3)], 1))
    g = np.stack(g)
    k2 = np.ones(7) / 7
    g = sum(w * g[np.clip(np.arange(n) + j, 0, n - 1)] for j, w in zip(range(-3, 4), k2, strict=True))
    g = np.clip(np.stack([circ(x, 45) for x in g]), -0.35, 0.35)
    return p.astype(np.float32), g.astype(np.float32)


def sample(left, right, ray, r_cv, w, h, p=None, g=None, interp=cv2.INTER_CUBIC):
    d = ray @ r_cv.T.astype(np.float32)
    th = np.rad2deg(np.arccos(np.clip(d[:, 2], -1, 1))).astype(np.float32)
    ph = np.arctan2(d[:, 1], d[:, 0])
    t = th - SEAM
    dp = np.zeros_like(t)
    if p is not None:
        ix = np.rad2deg(ph) % 360 * NPHI / 360
        i0 = ix.astype(int) % NPHI
        fr = (ix - np.floor(ix)).astype(np.float32)
        pv = p[i0] * (1 - fr) + p[(i0 + 1) % NPHI] * fr
        x = np.clip(np.abs(t) / WARP, 0, 1)
        dp = pv / 2 * (1 - x) ** 2 * (1 + 2 * x)
    size = left.shape[0]

    def pick(im, sgn, flip):
        tt = np.deg2rad(th + sgn * dp)
        v = np.stack([np.sin(tt) * np.cos(ph), np.sin(tt) * np.sin(ph), np.cos(tt)], 1)
        u, q = _proj(v, size, flip)
        o = cv2.remap(im, u.reshape(h, w), q.reshape(h, w), interp, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        if g is not None:
            f = np.cos(np.clip(np.abs(t) / 60, 0, 1) * np.pi / 2) ** 2
            o *= np.exp(-sgn * g[i0] / 2 * f[:, None]).reshape(h, w, 3).astype(np.float32)
        return o

    m = np.clip(0.5 - t / (2 * FEATHER), 0, 1).reshape(h, w, 1)
    return np.clip(pick(left, 1, False) * m + pick(right, -1, True) * (1 - m) + 0.5, 0, 255).astype(np.uint8)

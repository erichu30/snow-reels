"""正式輸出用的接縫：避開握自拍棒的手

兩顆鏡頭在自拍棒方向只重疊約 4 度，固定接縫（stitch.SEAM）正好切過拳頭。這裡改成：
每個方位角自選接縫位置（時間平滑）→ 剩餘錯位用光流補 → 多層混合 → 補掉手掌中間的亮斑。
p、g 來自 stitch.solve，path 來自 seam_path。"""
import threading

import cv2
import numpy as np

import stitch as sx

U = np.arange(-2.5, 2.51, 1 / 8)  # 接縫可偏移的角度
NC = sx.NPHI // 4
PHC = np.arange(NC) * 360 / NC
_tl = threading.local()


def _flow(a, b):
    """光流物件不能跨執行緒共用（會算出 NaN 或當掉），每條執行緒各一個"""
    if not hasattr(_tl, "d"):
        _tl.d = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        _tl.d.setFinestScale(0)
    return _tl.d.calc(a, b, None)


def _dp(p, t):
    x = np.clip(np.abs(t) / sx.WARP, 0, 1)
    return p / 2 * (1 - x) ** 2 * (1 + 2 * x)


def seam_cost(left, right, p, g):
    ma, mb = sx._strip_maps(left.shape[0])
    a = cv2.remap(left, *ma, cv2.INTER_LINEAR).astype(np.float32)[:, ::4]
    b = cv2.remap(right, *mb, cv2.INTER_LINEAR).astype(np.float32)[:, ::4]
    q, gg = p[::4], g[::4]
    d = _dp(q[None], U[:, None])
    ta, tb = sx.SEAM + U[:, None] + d, sx.SEAM + U[:, None] - d
    ia, ib = (np.clip(np.round((t - sx.TH0) * sx.PPD).astype(int), 0, len(a) - 1) for t in (ta, tb))
    c = np.arange(NC)
    e = np.abs(a[ia, c] * np.exp(-gg / 2) - b[ib, c] * np.exp(gg / 2)).mean(2)
    e = cv2.blur(np.hstack([e[:, -8:], e, e[:, :8]]), (7, 5))[:, 8:-8]
    bad = (ta > sx.LIM_A[::4] - 0.35) | (tb < sx.LIM_B[::4] + 0.35)
    return e + bad * 60 + 0.8 * np.abs(U)[:, None]


def seam_path(costs):
    """(格, u, φ) → 每格每個 φ 的接縫偏移角"""
    c = np.stack(costs)
    n = len(c)
    k = np.exp(-0.5 * (np.arange(-5, 6) / 2.5) ** 2)
    k /= k.sum()
    c = sum(w * c[np.clip(np.arange(n) + j, 0, n - 1)] for j, w in zip(range(-5, 6), k, strict=True))
    m = len(U)
    pen = 1.5 * np.abs(np.subtract.outer(np.arange(m), np.arange(m))).astype(np.float32)
    out = []
    for f in range(n):
        u = np.hstack([c[f][:, -60:], c[f], c[f][:, :60]]).T
        acc, bp = u[0], []
        for row in u[1:]:
            q = acc[:, None] + pen
            j = q.argmin(0)
            bp.append(j)
            acc = q[j, np.arange(m)] + row
        s = [int(acc.argmin())]
        for j in bp[::-1]:
            s.append(j[s[-1]])
        out.append(U[np.array(s[::-1])][60:-60])
    out = np.stack(out)
    out = sum(w * out[np.clip(np.arange(n) + j, 0, n - 1)] for j, w in zip(range(-5, 6), k, strict=True))
    z = np.hstack([out[:, -6:], out, out[:, :6]]).astype(np.float32)
    return cv2.GaussianBlur(z, (9, 1), 0)[:, 6:-6]


def _band(a, b, m, lv=4):
    ga, gb, gm = [a], [b], [m]
    for _ in range(lv):
        ga.append(cv2.pyrDown(ga[-1]))
        gb.append(cv2.pyrDown(gb[-1]))
        gm.append(cv2.pyrDown(gm[-1]))
    o = None
    for i in range(lv, -1, -1):
        w = gm[i][..., None]
        if i == lv:
            o = ga[i] * w + gb[i] * (1 - w)
        else:
            s = ga[i].shape[1::-1]
            la, lb = ga[i] - cv2.pyrUp(ga[i + 1], dstsize=s), gb[i] - cv2.pyrUp(gb[i + 1], dstsize=s)
            o = cv2.pyrUp(o, dstsize=s) + la * w + lb * (1 - w)
    return o


def sample(left, right, ray, r_cv, w, h, p, g, path, stick=True):
    """stick：補手掌亮斑。拍風景時要關，否則夜空裡的天燈會被當成亮斑抹掉"""
    d = ray @ r_cv.T.astype(np.float32)
    th = np.rad2deg(np.arccos(np.clip(d[:, 2], -1, 1))).astype(np.float32)
    ph = np.arctan2(d[:, 1], d[:, 0])
    deg = np.rad2deg(ph) % 360
    t = th - sx.SEAM

    def at(v, n):
        ix = deg * n / 360
        i0 = ix.astype(int) % n
        f = (ix - np.floor(ix)).astype(np.float32)
        return v[i0] * (1 - f) + v[(i0 + 1) % n] * f

    dp = _dp(at(p, sx.NPHI), t).astype(np.float32)
    s = at(path, NC)
    ix = (deg * sx.NPHI / 360).astype(int) % sx.NPHI
    f = np.cos(np.clip(np.abs(t) / 60, 0, 1) * np.pi / 2) ** 2
    size = left.shape[0]

    def pick(im, sgn, flip):
        tt = np.deg2rad(th + sgn * dp)
        v = np.stack([np.sin(tt) * np.cos(ph), np.sin(tt) * np.sin(ph), np.cos(tt)], 1)
        u, q = sx._proj(v, size, flip)
        o = cv2.remap(im, u.reshape(h, w), q.reshape(h, w), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        return o * np.exp(-sgn * g[ix] / 2 * f[:, None]).reshape(h, w, 3).astype(np.float32)

    a, b = np.clip(pick(left, 1, False), 0, 255), np.clip(pick(right, -1, True), 0, 255)
    va = (th + dp < at(sx.LIM_A.astype(np.float32), sx.NPHI) - 0.25).reshape(h, w)
    vb = (th - dp > at(sx.LIM_B.astype(np.float32), sx.NPHI) + 0.25).reshape(h, w)
    rel = (t - s).reshape(h, w)
    rows = np.flatnonzero((np.abs(rel) < 8).any(1))
    if not len(rows):
        return np.clip(np.where((rel < 0)[..., None], a, b) + 0.5, 0, 255).astype(np.uint8)
    both = va & vb
    a2, b2 = np.where(va[..., None], a, b), np.where(vb[..., None], b, a)
    ga, gb = (cv2.cvtColor(np.clip(x, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY) for x in (a2, b2))
    ga, gb = (cv2.createCLAHE(3, (16, 9)).apply(x) for x in (ga, gb))
    fl = _flow(ga, gb)
    wt = cv2.GaussianBlur(both.astype(np.float32), (0, 0), 3)
    fl = cv2.GaussianBlur(np.clip(fl, -8, 8) * both[..., None], (0, 0), 3) / np.maximum(wt, 0.05)[..., None]
    fade = (np.clip(1 - np.abs(rel) / 6, 0, 1) ** 1.5 * np.clip(wt * 2, 0, 1)).astype(np.float32)[..., None]
    x, y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    fl = fl * fade / 2
    a2 = cv2.remap(a2, x - fl[..., 0], y - fl[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    b2 = cv2.remap(b2, x + fl[..., 0], y + fl[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    m = np.clip(0.5 - rel / 0.5, 0, 1).astype(np.float32)
    o = _band(a2.astype(np.float32), b2.astype(np.float32), m)
    assert np.isfinite(o).all()
    o = np.clip(o + 0.5, 0, 255).astype(np.uint8)
    return o if not stick else _stick(o, t.reshape(h, w), deg.reshape(h, w).astype(np.float32))


def _stick(o, t, deg):
    """自拍棒從手掌穿出的亮斑：四周是暗手套時，用周圍顏色補上（只壓暗，不動其他畫面）"""
    r = np.hypot(t, deg - 90.5)
    ys, xs = np.nonzero(r < 5)
    if len(ys) < 200:
        return o
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    c, q = o[y0:y1, x0:x1], r[y0:y1, x0:x1]
    ring = c[(q > 2.6) & (q < 3.6)]
    if len(ring) < 30 or np.median(ring.mean(1)) > 75:
        return o
    m = np.clip((2.9 - q) / 1.0, 0, 1)[..., None]
    dark = np.minimum(c, np.percentile(ring, 60, 0)).astype(np.float32)
    keep = (q > 2.4) & (q < 4.5) & (c.mean(2) < np.percentile(ring.mean(1), 80))
    k = cv2.GaussianBlur(keep.astype(np.float32), (0, 0), 6)
    fill = cv2.GaussianBlur(c.astype(np.float32) * keep[..., None], (0, 0), 6) / np.maximum(k, 1e-3)[..., None]
    hi = np.maximum(c - fill * 1.12 - 3, 0)
    out = o.copy()
    out[y0:y1, x0:x1] = np.clip(np.where(k[..., None] > 0.01, c - hi * m, dark * m + c * (1 - m)) + 0.5, 0, 255).astype(np.uint8)
    return out

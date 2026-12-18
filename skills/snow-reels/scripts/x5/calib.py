"""用影像光流估計鏡頭轉動，求 IMU->鏡頭 的旋轉、時間差與魚眼焦距"""

import struct
import sys

import cv2
import numpy as np

from imu import load, records


def exposure_times(path):
    pos, size = records(path)[0x400]
    with open(path, "rb") as f:
        f.seek(pos)
        b = f.read(size)
    return np.array([struct.unpack("<Q", b[i : i + 8])[0] for i in range(0, size, 16)], float)


def unproject(p, f, c=416.0):
    d = p - c
    r = np.linalg.norm(d, axis=1)
    th = r / f
    s = np.where(r > 0, np.sin(th) / np.maximum(r, 1e-6), 0)
    return np.c_[d * s[:, None], np.cos(th)]


def kabsch(a, b):
    u, _, vt = np.linalg.svd(b.T @ a)
    d = np.diag([1, 1, np.sign(np.linalg.det(u @ vt))])
    return u @ d @ vt


RNG = np.random.default_rng(0)


def ransac(a, b, thr=0.003):
    best = np.zeros(len(a), bool)
    for _ in range(80):
        k = RNG.choice(len(a), 3, replace=False)
        s = np.linalg.norm(a @ kabsch(a[k], b[k]).T - b, axis=1) < thr
        if s.sum() > best.sum():
            best = s
    return best


def robust_fit(g, w):
    best = (9, None)
    for _ in range(60):
        k = RNG.choice(len(g), 4, replace=False)
        r = kabsch(g[k], w[k])
        e = np.median(np.linalg.norm(g @ r.T - w, axis=1))
        if e < best[0]:
            best = (e, r)
    r = best[1]
    for _ in range(5):
        e = np.linalg.norm(g @ r.T - w, axis=1)
        r = kabsch(g[e <= np.median(e)], w[e <= np.median(e)])
    return r


def rvec(r):
    return cv2.Rodrigues(r)[0].ravel()


def main():
    f = 416 / np.deg2rad(100)
    for path in sys.argv[1:]:
        t, _acc, gyr, step, _ = load(path)
        ex = exposure_times(path)
        cap = cv2.VideoCapture(path)
        fps = cap.get(5)
        n = int(cap.get(7))
        print(path[-12:], "step", step, "imu", t[0], t[-1], "expo", ex[0], ex[-1], len(ex), "frames", n, "fps", fps)
        mask = np.zeros((832, 832), np.uint8)
        cv2.circle(mask, (416, 416), 330, 255, -1)
        mask[560:] = 0
        prev, ws, ts = None, [], []
        for i in range(min(n, 900)):
            ok, im = cap.read()
            if not ok:
                break
            g = cv2.cvtColor(im[:, :832], cv2.COLOR_BGR2GRAY)
            if prev is not None:
                p = cv2.goodFeaturesToTrack(prev, 300, 0.005, 8, mask=mask)
                if p is not None and len(p) > 20:
                    q, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, p, None, winSize=(31, 31), maxLevel=4)
                    k = st.ravel() == 1
                    a, b = unproject(p[k, 0], f), unproject(q[k, 0], f)
                    sel = ransac(a, b)
                    if sel.sum() >= max(25, 0.4 * len(a)):
                        r = kabsch(a[sel], b[sel])
                        ws.append(-rvec(r) * fps)
                        ts.append((i - 0.5) / fps)
            prev = g
        ws, ts = np.array(ws), np.array(ts) * 1e6
        best = None
        cs = np.vstack([np.zeros(3), np.cumsum(gyr, 0)])
        for off in np.arange(-300e3, 300e3, 10e3):
            c = ex[0] + off + ts
            i0 = np.clip(np.searchsorted(t, c - 5e5 / fps), 0, len(t) - 1)
            i1 = np.clip(np.searchsorted(t, c + 5e5 / fps), 1, len(t))
            gw = (cs[i1] - cs[i0]) / np.maximum(i1 - i0, 1)[:, None]
            r = robust_fit(gw, ws)
            e = np.linalg.norm(gw @ r.T - ws, axis=1)
            w = e <= np.quantile(e, 0.7)
            s = np.median(e)
            if best is None or s < best[0]:
                best = (s, off, r, np.corrcoef((gw @ r.T)[w].ravel(), ws[w].ravel())[0, 1], (ws[w] * (gw @ r.T)[w]).sum() / ((gw @ r.T)[w] ** 2).sum())
        s, off, r, cc, sc = best
        print(f"  n={len(ws)} med_err={s:.3f} off={off / 1e3:.0f}ms corr={cc:.4f} scale={sc:.3f}\n", r.round(3))


if __name__ == "__main__":
    main()

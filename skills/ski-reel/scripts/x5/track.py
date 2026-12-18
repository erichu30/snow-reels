"""逐段校準時間差 + YOLO 追蹤人物，輸出每段的平滑視線方向"""

import sys
from pathlib import Path

import cv2
import numpy as np

import reframe as rf
from calib import kabsch, ransac, rvec, unproject
from edl import EDL, VIEW

# 候選編號 -> 時間差 ms
OFFSETS = {}


def interp(tt, r, q):
    i = np.clip(np.searchsorted(tt, q) - 1, 0, len(tt) - 2)
    a = ((q - tt[i]) / (tt[i + 1] - tt[i]))[:, None, None]
    u, _, vt = np.linalg.svd(r[i] * (1 - a) + r[i + 1] * a)
    return u @ vt


def main():
    from ultralytics import YOLO

    src, out, weights = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    F = 416 / np.deg2rad(100) * 1.045
    VW, VH, VF = 480, 854, 120
    model = YOLO(weights)
    ray = rf.rays(VW, VH, VF)
    ff = (VW / 2) / (2 * np.tan(np.deg2rad(VF) / 4))
    mask = np.zeros((832, 832), np.uint8)
    cv2.circle(mask, (416, 416), 330, 255, -1)
    mask[560:] = 0

    for no, clip, t0, dur, _speed in EDL:
        if len(sys.argv) > 4 and str(no) not in sys.argv[4:]:
            continue
        p = str(next(src.glob(f"*_{clip}.lrv")))
        tt, rs, _, gyr = rf.orientation(p, step=2)
        ex0 = rf.frame0(p) - rf.OFFSET_US
        cap = cv2.VideoCapture(p)
        fps, n = cap.get(5), int(cap.get(7))
        k0, k1 = max(0, int((t0 - 2.5) * fps)), min(n, int((t0 + dur + 2.5) * fps))
        cap.set(cv2.CAP_PROP_POS_FRAMES, k0)
        frames = [im for ok, im in (cap.read() for _ in range(k1 - k0)) if ok]
        # 時間差
        ws, ks, prev = [], [], None
        for j, im in enumerate(frames):
            g = cv2.cvtColor(im[:, :832], cv2.COLOR_BGR2GRAY)
            if prev is not None:
                q0 = cv2.goodFeaturesToTrack(prev, 300, 0.005, 8, mask=mask)
                if q0 is not None and len(q0) > 20:
                    q1, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, q0, None, winSize=(31, 31), maxLevel=4)
                    s = st.ravel() == 1
                    a, b = unproject(q0[s, 0], F), unproject(q1[s, 0], F)
                    if len(a) > 20:
                        sel = ransac(a, b)
                        if sel.sum() >= max(25, 0.4 * len(a)):
                            ws.append(-rvec(kabsch(a[sel], b[sel])) * fps)
                            ks.append(k0 + j - 0.5)
            prev = g
        off, err = 172e3, np.nan
        if len(ws) > 40:
            ws, ks = np.array(ws), np.array(ks)
            cs = np.vstack([np.zeros(3), np.cumsum(gyr, 0)])
            grid = np.arange(40e3, 261e3, 1e3)  # 每支檔案不同，實測 101 到 195ms；範圍太窄會退回預設值，快轉時地平線歪掉
            es = []
            for o in grid:
                c = ex0 + o + ks / fps * 1e6
                xs = [np.array([np.interp(c + d, tt, cs[1:, m]) for m in range(3)]).T for d in (-5e5 / fps, 5e5 / fps)]
                es.append(np.median(np.linalg.norm((xs[1] - xs[0]) / (1000 / fps / 2) - ws, axis=1)))
            es = np.convolve(np.pad(es, 2, mode="edge"), np.ones(5) / 5, "valid")
            i = int(np.argmin(es))
            if es[i] < 0.35 and 2 < i < len(grid) - 3:
                off, err = grid[i], es[i]
        off = OFFSETS.get(no, off / 1e3) * 1e3  # sweep.py 精掃的結果優先
        # 人物追蹤
        kk = np.arange(k0, k0 + len(frames))
        r = interp(tt, rs, ex0 + off + kk / fps * 1e6)
        body = np.array([0, 0.8, 0.6])
        base = rf.smooth(r @ body, 15)
        dirs, hs = np.full((len(frames), 3), np.nan), []
        for j, im in enumerate(frames):
            if no in VIEW:
                hd = base[j][:2] / np.linalg.norm(base[j][:2])
                e, y = np.deg2rad(VIEW[no])
                hd = np.array([hd[0] * np.cos(y) - hd[1] * np.sin(y), hd[0] * np.sin(y) + hd[1] * np.cos(y)])
                dirs[j] = np.r_[hd * np.cos(e), np.sin(e)]
                hs.append(0.5)
                continue
            f = base[j] / np.linalg.norm(base[j])
            el = np.clip(np.arcsin(f[2]), np.deg2rad(-35), np.deg2rad(10))
            hd = f[:2] / np.linalg.norm(f[:2])
            rwv = rf.view_matrix(np.r_[hd * np.cos(el), np.sin(el)])
            v = rf.sample(im[:, :832], im[:, 832:], ray, r[j].T @ rwv, VW, VH)
            res = model.predict(v, classes=[0], conf=0.25, verbose=False, device="mps", imgsz=864)[0].boxes
            if len(res):
                b = res.xyxy.cpu().numpy()
                x0, y0, x1, y1 = b[np.argmax((b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]))]
                if y1 - y0 < 0.1 * VH:
                    continue
                u, w = (x0 + x1) / 2 - VW / 2, (y0 + y1) / 2 - VH / 2
                rho = np.hypot(u, w)
                th = 2 * np.arctan(rho / (2 * ff))
                dirs[j] = rwv @ np.array([u * np.sin(th) / max(rho, 1e-6), w * np.sin(th) / max(rho, 1e-6), np.cos(th)])
                hs.append(max((y1 - y0) / VH / 0.31, (x1 - x0) / VW / 0.33))
        good = ~np.isnan(dirs[:, 0])
        for m in range(3):
            dirs[:, m] = np.interp(kk, kk[good], dirs[good, m])
        d = rf.smooth(dirs, 19)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        hfov = np.clip(4 * np.rad2deg(np.arctan(np.tan(np.deg2rad(VF) / 4) * np.percentile(hs, 70))), 100, 172)
        np.savez(out / f"{no:02d}.npz", off=off, hfov=hfov, t=kk / fps, d=d)
        print(f"{no:2d} {clip} off={off / 1e3:.0f}ms err={err:.3f} det={good.mean():.0%} h={np.median(hs):.2f} hfov={hfov:.0f}", flush=True)


if __name__ == "__main__":
    main()

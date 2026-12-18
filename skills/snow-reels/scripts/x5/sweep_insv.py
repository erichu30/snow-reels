"""掃時間差，找背景抖動最小的值（直接用原始 .insv）"""

import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import reframe as rf
from edl import EDL
from track import interp

W, H = 360, 640


def run(a):
    no, clip, t0, dur, src, out = a
    p = str(next(Path(src).glob(f"VID_*_00_{clip}.insv")))
    z = np.load(f"{out}/{no:02d}.npz")
    fps = cv2.VideoCapture(p).get(5)
    t0, dur = max(0, t0 - 0.6), dur + 1.2
    k0, cnt = int(np.ceil(t0 * fps)), round(dur * fps)
    fc = "[0:v:1]scale=832:832:flags=area[a];[0:v:0]scale=832:832:flags=area[b];[a][b]hstack"
    buf = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{(k0 - 0.5) / fps:.5f}", "-i", p, "-filter_complex", fc, "-fps_mode", "passthrough", "-frames:v", str(cnt), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    ims = np.frombuffer(buf, np.uint8).reshape(-1, 832, 1664, 3)[::2]
    ts = (k0 + 2 * np.arange(len(ims))) / fps
    tt, rs, _, _ = rf.orientation(p, step=2)
    d = np.stack([np.interp(ts, z["t"], z["d"][:, m]) for m in range(3)], 1)
    ray = rf.rays(W, H, 100)
    cur0 = float(z["off"]) / 1e3
    res = []
    for off in np.arange(cur0 - 24, cur0 + 25, 2):
        r = interp(tt, rs, rf.frame0(p) - rf.OFFSET_US + off * 1e3 + ts * 1e6)
        prev, mv = None, []
        for k, im in enumerate(ims):
            f = np.r_[d[k, :2] / np.linalg.norm(d[k, :2]), 0.15]
            g = cv2.cvtColor(rf.sample(im[:, :832], im[:, 832:], ray, r[k].T @ rf.view_matrix(f), W, H), cv2.COLOR_BGR2GRAY)
            if prev is not None:
                q = cv2.goodFeaturesToTrack(prev[: H // 2], 200, 0.01, 6)
                if q is not None and len(q) > 15:
                    n, s, _ = cv2.calcOpticalFlowPyrLK(prev, g, q, None, winSize=(21, 21), maxLevel=3)
                    mv.append(np.median((n - q)[s.ravel() == 1][:, 0], 0) * 3)
            prev = g
        mv = np.array(mv)
        e = mv[1:-1] - (mv[:-2] + mv[1:-1] + mv[2:]) / 3
        res.append((np.median(np.abs(e), 0).sum(), off))
    cur = float(z["off"]) / 1e3
    return no, clip, cur, res


if __name__ == "__main__":
    with ProcessPoolExecutor(4) as ex:
        for no, clip, cur, res in ex.map(run, [(*e[:4], sys.argv[1], sys.argv[2]) for e in EDL]):
            print(no, clip, f"now={cur:.0f}", " ".join(f"{o}:{e:.1f}" for e, o in res), "best", min(res)[1], flush=True)

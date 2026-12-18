"""從原始 .insv 輸出各片段 1080x1920 30fps"""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import reframe as rf
import seam
import stitch as sx
from edl import EDL, VIEW
from track import interp

D, out = Path(sys.argv[1]), Path(sys.argv[2])
only = {int(x) for x in sys.argv[3:]}
# 原檔的時間差 ms，由 sweep_insv.py 求得（與預覽檔可能差一格）
OFF_INSV = {int(k): v for k, v in json.loads(Path("off.json").read_text()).items()}
# 取景：人物大小、垂直位置、視角上限（config.json 的 frame360）
VIEW360 = json.loads(Path("view.json").read_text())
W, H = 1080, 1920

for no, clip, t0, dur, speed in EDL:
    if only and no not in only:
        continue
    p = str(next(D.glob(f"VID_*_00_{clip}.insv")))
    cap = cv2.VideoCapture(p)
    FPS, S = cap.get(5), int(cap.get(3))
    z = np.load(out / f"{no:02d}.npz")
    k0 = int(np.ceil(t0 * FPS))
    step = round(FPS / 30) if speed == 1 else 1
    count = round(dur * FPS)
    tt, rs, _, _ = rf.orientation(p, step=2)
    ts = (k0 + np.arange(count)) / FPS
    r = interp(tt, rs, rf.frame0(p) - rf.OFFSET_US + OFF_INSV[no] * 1e3 + ts * 1e6)
    d = np.stack([np.interp(ts, z["t"], z["d"][:, m]) for m in range(3)], 1)
    hfov, tilt, yaw = rf.framing(VIEW360, float(z["hfov"]), W, H)
    ray = rf.rays(W, H, hfov)
    el = np.clip(np.arcsin(d[:, 2] / np.linalg.norm(d, axis=1)) + tilt, np.deg2rad(-60), np.deg2rad(45))
    hd = d[:, :2] / np.linalg.norm(d[:, :2], axis=1, keepdims=True)
    hd = hd * np.cos(yaw) + np.c_[hd[:, 1], -hd[:, 0]] * np.sin(yaw)  # 正值往右轉
    fwd = np.c_[hd * np.cos(el)[:, None], np.sin(el)]
    dec = subprocess.Popen(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-ss",
            f"{(k0 - 0.5) / FPS:.5f}",
            "-i",
            p,
            "-filter_complex",
            "[0:v:1][0:v:0]hstack",
            "-fps_mode",
            "passthrough",  # 否則有時會把第一格重複，整段晚一格
            "-frames:v",
            str(count),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ],
        stdout=subprocess.PIPE,
    )
    enc = rf.writer(str(out / f"seg{no:02d}.mp4"), W, H, 30, crf=12)

    def look(buf, S=S):
        im = np.frombuffer(buf, np.uint8).reshape(S, S * 2, 3)
        return sx.analyse(im[:, :S], im[:, S:])

    def cost(a, S=S):
        buf, pk, gk = a
        im = np.frombuffer(buf, np.uint8).reshape(S, S * 2, 3)
        return seam.seam_cost(im[:, :S], im[:, S:], pk, gk)

    def job(a, ray=ray, r=r, fwd=fwd, S=S, stick=no not in VIEW):
        k, buf, pk, gk, path = a
        im = np.frombuffer(buf, np.uint8).reshape(S, S * 2, 3)
        return seam.sample(im[:, :S], im[:, S:], ray, r[k].T @ rf.view_matrix(fwd[k]), W, H, pk, gk, path, stick).tobytes()

    def frames(dec=dec, step=step, S=S):
        k = 0
        while len(buf := dec.stdout.read(S * S * 6)) == S * S * 6:
            if k % step == 0:
                yield k, buf
            k += 1

    made = 0
    with ThreadPoolExecutor(6) as ex:
        fs = list(frames())
        an = list(ex.map(look, [b for _, b in fs]))
        pp, gg = sx.solve([x[0] for x in an], [x[1] for x in an])
        paths = seam.seam_path(list(ex.map(cost, [(b, pp[m], gg[m]) for m, (_, b) in enumerate(fs)])))
        np.savez(out / f"st{no:02d}.npz", p=pp, g=gg)
        for q in range(0, len(fs), 12):
            for b in ex.map(job, [(*fs[m], pp[m], gg[m], paths[m]) for m in range(q, min(q + 12, len(fs)))]):
                enc.stdin.write(b)
                made += 1
    enc.stdin.close()
    if enc.wait() or made != len(fs) or not made:
        raise SystemExit(f"{clip} 輸出失敗：{made}／{len(fs)} 格")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(t0), "-t", str(dur), "-i", p, "-vn", "-ac", "2", "-ar", "48000", str(out / f"seg{no:02d}.wav")], check=True)
    print(f"{no:2d} {clip} frames={made} hfov={hfov:.0f}", flush=True)

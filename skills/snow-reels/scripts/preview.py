"""候選預覽：每段 2.5 秒，左上角燒上編號，串成一支可播放的短片

  preview.py out.mp4 --plan plan.json            看目前排好的順序
  preview.py out.mp4 --ids 3 7 12                看指定候選
  preview.py out.mp4 --top 20 [--kind 360|phone]  看分數最高的候選
"""
import argparse
import json
import subprocess
from argparse import Namespace
from pathlib import Path

import cv2

import common as cm
import pick

W, H, FPS = 540, 960, 30


def frames(r, w=W, h=H):
    f = cm.frames360(r["path"], FPS, r["t0"], r["dur"], w, h, smooth_s=0.7, person=r["h"]) if cm.is360(r) else cm.phone_frames(r["path"], FPS, r["t0"], r["dur"], w, h)
    return f


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("out")
    q.add_argument("--plan")
    q.add_argument("--ids", type=int, nargs="*")
    q.add_argument("--top", type=int, default=20)
    q.add_argument("--kind", choices=["360", "phone", "x5"], help="x5 是 360 的舊名")
    a = q.parse_args()
    if a.plan:
        rows = [s["cand"] for s in json.loads(Path(a.plan).read_text()) if s["cand"]]
    else:
        rows = pick.load(cm.db(), Namespace(lock=dict(enumerate(a.ids or [])), ban=[], only=[], since=None, until=None, picks=None))
        if a.ids:
            by = {r["id"]: r for r in rows}
            rows = [by[i] for i in a.ids if i in by]
        else:
            rows = sorted((r for r in rows if not a.kind or (cm.is360(r) if a.kind in ("360", "x5") else r["kind"] == a.kind)), key=lambda r: -r["score"])[: a.top]
    if not rows:
        raise SystemExit("沒有候選可預覽")
    enc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-movflags", "+faststart", a.out], stdin=subprocess.PIPE)
    bad = []
    for r in rows:
        n = 0
        for v in frames(r):
            v = v.copy()
            for txt, pos, size, th in ((f"#{r['id']}", (20, 80), 2.4, 6), (("360" if cm.is360(r) else "phone") + " " + r["day"][5:] + (" JUMP" if r["type"] == "jump" else ""), (22, 122), 0.95, 2)):
                cv2.putText(v, txt, pos, 0, size, (0, 0, 0), th + 6, cv2.LINE_AA)
                cv2.putText(v, txt, pos, 0, size, (255, 255, 255), th, cv2.LINE_AA)
            enc.stdin.write(v.tobytes())
            n += 1
        if n < FPS:
            bad.append(r["id"])
        print(f"#{r['id']} {n} 格", flush=True)
    enc.stdin.close()
    if enc.wait() or bad:
        raise SystemExit(f"預覽有問題：編碼碼 {enc.returncode}、格數不足的候選 {bad}")


if __name__ == "__main__":
    main()

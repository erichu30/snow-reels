"""任何 360 相機：讀相機 App 匯出的全景影片（equirectangular，寬高 2:1 的 .mp4／.mov）

Insta360 X5 的原始檔有陀螺儀，能自己拉水平、找跳躍、修手上的接縫（見 x5/）。其他相機改讀 App 匯出的全景影片：
- 匯出時要開水平校正（各家叫法不同：水平鎖定、防抖、FlowState…），這裡不再校正水平。
- 人在哪個方向，用人物偵測直接在全景畫面上找，跟著最像本人（雪衣顏色）、最大的那個人。
- 沒有陀螺儀，跳躍偵測不到，要人工看。
座標同 x5/reframe.py：世界座標 z 朝上；全景畫面正中央是 +x，畫面往右是向右轉。
"""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import common as cm

SW, SH = 1664, 832  # 量測、預覽、草稿讀取的解析度
TRACK_FPS = 4
VIDEO = (".mp4", ".mov", ".m4v")
_YOLO = None


def info(p):
    """(寬, 高, fps, 秒數)"""
    r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,avg_frame_rate:format=duration", "-of", "json", str(p)], capture_output=True, text=True, check=True).stdout)
    s = r["streams"][0]
    a, b = s["avg_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), int(a) / max(int(b), 1), float(r["format"]["duration"])


def is_pano(p):
    """寬高 2:1、寬 1920 以上的影片才當全景；App 剪好的一般 16:9、9:16 影片不算"""
    if Path(p).suffix.lower() not in VIDEO or Path(p).name.startswith("._"):
        return False
    try:
        w, h, *_ = info(p)
    except (subprocess.CalledProcessError, KeyError, ValueError, IndexError, json.JSONDecodeError):
        return False
    return h > 0 and abs(w / h - 2) < 0.02 and w >= 1920


def direction(u, v, w, h):
    """全景畫面的像素 → 世界座標視線（單位向量）"""
    lon = (np.asarray(u, float) + 0.5) / w * 2 * np.pi - np.pi
    lat = np.pi / 2 - (np.asarray(v, float) + 0.5) / h * np.pi
    return np.stack([np.cos(lat) * np.cos(lon), -np.cos(lat) * np.sin(lon), np.sin(lat)], -1)


def lookup(im, d, w, h):
    """世界座標視線 d (N,3) → 從全景畫面取樣成 (h, w, 3) 的畫面"""
    H, W = im.shape[:2]
    lon = np.arctan2(-d[:, 1], d[:, 0])
    lat = np.arcsin(np.clip(d[:, 2], -1, 1))
    mx = np.mod((lon / (2 * np.pi) + 0.5) * W - 0.5, W).astype(np.float32).reshape(h, w)
    my = np.clip((0.5 - lat / np.pi) * H - 0.5, 0, H - 1).astype(np.float32).reshape(h, w)
    pad = np.concatenate([im, im[:, :2]], 1)  # 最右邊接回最左邊，正後方不會有縫
    return cv2.remap(pad, mx, my, cv2.INTER_CUBIC)


def _model():
    global _YOLO
    if _YOLO is None:
        from ultralytics import YOLO

        _YOLO = YOLO(cm.yolo())
    return _YOLO


def track(p, t0=0.0, dur=None):
    """每秒 4 次在全景畫面上找人 → (相對 t0 的秒數, 方向 (n,3))

    跟著最像本人、最大的那個人，也偏向上一次的方向，不會跳到旁邊經過的人。
    找不到人的時候沿用上一次的方向；整段都沒有人就朝正前方。"""
    pad = SW // 8
    seek = ["-ss", f"{t0:.3f}"] + (["-t", f"{dur:.3f}"] if dur else [])
    ts, ds, prev = [], [], None
    for i, im in enumerate(cm.raw(p, f"fps={TRACK_FPS}:round=down,scale={SW}:{SH}", SW, SH, seek)):
        big = np.concatenate([im[:, -pad:], im, im[:, :pad]], 1)  # 左右各接一段，跨過正後方的人也框得完整
        boxes = _model().predict(big, classes=[0], conf=0.25, verbose=False, device="mps", imgsz=1280)[0].boxes.xyxy.cpu().numpy()
        best, top = None, 0.0
        for b in boxes:
            d = direction(((b[0] + b[2]) / 2 - pad) % SW, (b[1] + b[3]) / 2, SW, SH)
            s = (b[3] - b[1]) / SH * (0.3 + cm.is_me(big, b))
            if prev is not None:
                s *= np.exp(-np.arccos(np.clip(d @ prev, -1, 1)) / 0.6)
            if s > top:
                best, top = d, s
        prev = best if best is not None else prev
        ts.append(i / TRACK_FPS)
        ds.append(prev)
    first = next((d for d in ds if d is not None), np.array([1.0, 0.0, 0.0]))
    ds = [first if d is None else d for d in ds] or [first]
    return np.array(ts or [0.0]), np.array(ds, float)


def aim(tt, dd, smooth_s):
    """追蹤結果 → 依時間取方向的函式"""
    import reframe as rf  # 在 x5/，common 載入後才找得到

    if smooth_s and len(dd) > 2:
        dd = rf.smooth(dd, max(2, round(smooth_s * TRACK_FPS)))
    dd = dd / np.linalg.norm(dd, axis=1, keepdims=True)

    def at(t):
        f = np.array([np.interp(t, tt, dd[:, k]) for k in range(3)])
        return f / np.linalg.norm(f)

    return at


def frames(p, fps, t0=0.0, dur=None, w=cm.VW, h=cm.VH, smooth_s=0.0, person=None, look=None, view=None, size=(SW, SH)):
    """全景 → 朝向滑行者的直式視角，參數同 common.x5_frames

    fps=None：逐格讀原始格率（24/25fps 加速到 30 時用）。view：取景頁調好的 {"yaw","tilt","hfov"} 或開闊取景設定。"""
    import reframe as rf  # 在 x5/，common 載入後才找得到

    at = aim(*track(p, t0, dur), smooth_s)
    hfov, tilt, yaw = 120.0, 0.0, 0.0
    if person or view:
        fit = 4 * np.rad2deg(np.arctan(np.tan(np.deg2rad(120) / 4) * (person or 0.35) / 0.31))
        hfov, tilt, yaw = rf.framing(view or cm.CFG["frame360"], float(np.clip(fit, 100, 172)), w, h)
    if look:
        hfov, tilt, yaw = 105.0, 0.0, 0.0
    ray = rf.rays(w, h, hfov)
    step = 1 / (fps or info(p)[2])
    seek = ["-ss", f"{t0:.3f}"] + (["-t", f"{dur:.3f}"] if dur else [])
    vf = (f"fps={fps}:round=down," if fps else "") + f"scale={size[0]}:{size[1]}:flags=lanczos"

    def job(x):
        i, im = x
        f = at(i * step)
        a = np.arctan2(f[1], f[0]) - yaw  # yaw 正值往右轉
        el = float(np.clip(np.clip(np.arcsin(f[2]), np.deg2rad(-35), np.deg2rad(10)) + tilt, np.deg2rad(-60), np.deg2rad(45)))
        if look:
            a, el = a + np.pi + np.deg2rad(look[0]), np.deg2rad(look[1])
        fwd = np.array([np.cos(a) * np.cos(el), np.sin(a) * np.cos(el), np.sin(el)])
        return lookup(im, ray @ rf.view_matrix(fwd).T.astype(np.float32), w, h)

    with ThreadPoolExecutor(6) as ex:  # 一格要算幾百萬條視線，分給 6 個執行緒
        batch = []
        for x in enumerate(cm.raw(p, vf, *size, seek)):
            batch.append(x)
            if len(batch) == 12:
                yield from ex.map(job, batch)
                batch = []
        yield from ex.map(job, batch)


def render(r, n, out, t0):
    """正式輸出：1080x1920、n 格、未調色，帶原本的現場音。和 render.x5 的輸出格式相同

    r：path、h（人物大小，沒有就用一般大小）、look、view。24/25fps 逐格用，等於加速到 30，和手機一致。"""
    import reframe as rf  # 在 x5/，common 載入後才找得到

    p = r["path"]
    w0, _, f, _ = info(p)
    fast = 23 <= f <= 25.5
    sec = n / (f if fast else 30)
    size = (min(w0, 3840), min(w0, 3840) // 2)
    tmp = Path(out).with_suffix(".v.mp4")
    enc = rf.writer(str(tmp), 1080, 1920, 30, crf=12)
    k, last = 0, None
    for v in frames(p, None if fast else 30, t0, sec + 0.2, 1080, 1920, smooth_s=1.5 if r.get("look") else 0.7, person=r.get("h") or 0.35, look=r.get("look"), view=r.get("view"), size=size):
        if k >= n:
            break
        enc.stdin.write(v.tobytes())
        k, last = k + 1, v
    if last is None:
        raise RuntimeError(f"{Path(p).name} 從 {t0:.1f} 秒起讀不到畫面")
    for _ in range(n - k):  # 影片尾巴不夠就停格
        enc.stdin.write(last.tobytes())
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError("編碼失敗")
    tempo = ["-af", f"atempo={30 / f:.5f}"] if fast else []
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(tmp), "-ss", f"{t0:.3f}", "-t", f"{sec + 0.2:.3f}", "-i", str(p), "-map", "0:v", "-map", "1:a?", *tempo, "-c:v", "copy", "-c:a", "pcm_s16le", str(out)], check=True)
    tmp.unlink()


def page_video(r, a, dur, mp4, w, h, fps, x264, fov):
    """挑片頁用：人物轉到正中央的整顆 360 影片（只轉水平方向）。回傳頁面需要的資料，格式同 page.x5"""
    import reframe as rf  # 在 x5/，common 載入後才找得到

    p = r["path"]
    at = aim(*track(p, a, dur), 0.7)
    num = int(dur * fps)
    if not mp4.exists():
        tmp = mp4.with_suffix(".tmp.mp4")
        enc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", "30000/1001", "-i", "pipe:0", "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-crf", "25", "-maxrate", "3200k", "-bufsize", "6400k", "-g", "30", *x264, str(tmp)], stdin=subprocess.PIPE)
        k = 0
        for k, im in enumerate(cm.raw(p, f"fps={fps}:round=down,scale={w}:{h}:flags=lanczos", w, h, ["-ss", f"{a:.3f}", "-t", f"{dur:.3f}"]), 1):
            if k > num:
                break
            f = at((k - 1) / fps)
            u = (-np.arctan2(-f[1], f[0]) / (2 * np.pi)) * w  # 人的經度 → 往中間移的像素
            enc.stdin.write(np.roll(im, round(u), axis=1).tobytes())
        enc.stdin.close()
        if enc.wait() or k < num - 3:
            raise RuntimeError(f"只有 {k}/{num} 格")
        tmp.rename(mp4)
    ts = np.arange(0, num / fps, 0.1)
    el = [round(float(np.rad2deg(np.arcsin(at(t)[2]))), 1) for t in ts]
    _, tilt = rf.open_view(fov, 9, 16, scale=1.0, y=0.6)
    return {"a": a, "dur": num / fps, "pitch": round(float(np.rad2deg(tilt)), 1), "el": el, "marks": []}

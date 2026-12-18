"""共用：設定、資料庫、單一標準的量測（手機與 360 都先變成同尺寸的人物視角）"""
import argparse
import json
import math
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "x5"))

import paths  # noqa: F401  # 補上 Homebrew、pixi 的 ffmpeg 位置（在 x5/，上一行加進搜尋路徑後才找得到）


def _config():
    """設定檔位置。舊名 ski-reel 的設定資料夾和環境變數還認得，新的優先"""
    env = os.environ.get("SNOW_REELS_CONFIG") or os.environ.get("SKI_REEL_CONFIG")
    if env:
        return Path(env).expanduser()
    new, old = Path("~/.config/snow-reels/config.json").expanduser(), Path("~/.config/ski-reel/config.json").expanduser()
    return old if old.is_file() and not new.exists() else new


CONFIG = _config()


def broken():
    """設定檔或它所在的資料夾是壞掉的捷徑（例如私人 repo 搬走了）→ 那個捷徑；沒壞回傳 None"""
    for p in (CONFIG, *CONFIG.parents):
        if p.is_symlink() and not p.exists():
            return p
    return None



NO_LIMIT = ("不限", "不設上限", "無上限", "none", "null")


def limit(v):
    """360 段數上限：正整數，或「不限」（存成 null）"""
    if str(v).strip().lower() in NO_LIMIT:
        return None
    try:
        n = int(v)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"「{v}」不行：寫 1 以上的數字，不要上限就寫「不限」")
    return n


# 360 相機。x5 讀原始檔，能用陀螺儀防抖、修手上的接縫、找跳躍；其他相機讀 App 匯出的全景影片（pano.py）
CAMS360 = {
    "x5": {"name": "Insta360 X5", "files": "原始檔 .insv＋.lrv（放在同一層）", "tested": True},
    "other": {"name": "其他 360 相機", "files": "相機 App 匯出的全景影片（寬高 2:1 的 .mp4／.mov，匯出時開水平校正）", "tested": False},
}
KINDS360 = ("x5", "pano")  # 資料庫裡的種類：X5 原始檔、全景影片


def is360(r):
    """候選或檔案是不是 360（r 可以是種類字串或有 kind 的資料）"""
    return (r if isinstance(r, str) else r["kind"]) in KINDS360


def kind360(p):
    """360 檔案 → 種類：X5 原始檔（LRV／VID）是 x5，其他都當 App 匯出的全景影片"""
    return "x5" if Path(p).suffix.lower() in (".lrv", ".insv") else "pano"


def frames360(p, fps, t0=0, dur=None, w=None, h=None, **k):
    """任何 360 檔 → 朝向滑行者的直式視角；參數同 x5_frames（turn 只有 X5 量得到）"""
    w, h = w or VW, h or VH
    if kind360(p) == "x5":
        return x5_frames(p, fps, t0, dur, w, h, **k)
    import pano

    k.pop("turn", None)
    return pano.frames(p, fps, t0, dur, w, h, **k)


def settings():
    """內建預設＋使用者自己的設定。個人資料只放在 CONFIG，不寫進 skill 資料夾，更新 skill 才不會被蓋掉"""
    d = json.loads((HERE / "config.default.json").read_text())
    u = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
    if "x5_roots" in u:  # 舊版設定：只支援 Insta360 X5，360 資料夾叫 x5_roots
        u.setdefault("360_roots", u["x5_roots"])
        if u["x5_roots"]:
            u.setdefault("cam360", "x5")
    if "data" not in u:  # 舊版預設資料夾是 ~/ski-reels；升級後沒設定過就繼續用舊的，片段清單和模型才不會「不見」
        old, new = Path("~/ski-reels").expanduser(), Path(d["data"]).expanduser()
        if old.is_dir() and not new.exists():
            d["data"] = "~/ski-reels"
    o = d | u | {"frame360": d["frame360"] | u.get("frame360", {})}
    o.pop("x5_roots", None)
    if o["cam360"] not in CAMS360:
        raise SystemExit(f"設定的 cam360「{o['cam360']}」不認得，要寫 {' 或 '.join(CAMS360)}（見 references/setup.md）")
    o.setdefault("catalog", f"{o['data']}/catalog/catalog.sqlite")
    o.setdefault("yolo", f"{o['data']}/models/yolo11n.pt")
    if o["outfit"]:
        o["outfit"] = {"me_min": 0.5} | o["outfit"]
    return o


CFG = settings()
VW, VH, RATE, WIN = 480, 854, 2, 2.5  # 視角尺寸、取樣 fps、候選長度(秒)


def data(*a):
    return Path(CFG["data"]).expanduser().joinpath(*a)


def yolo():
    p = Path(CFG["yolo"]).expanduser()
    if not p.is_file():
        raise SystemExit(f"找不到人物偵測模型 {p}，先跑 start.py model")
    return str(p)


def roots(key):
    ps = [Path(p).expanduser() for p in CFG[key]]
    if not ps:
        raise SystemExit(f"還沒設定 {key}，先跑 start.py init（見 references/setup.md）")
    for p in ps:
        if not p.is_dir():
            raise SystemExit(f"找不到 {p}（外接硬碟或 NAS 沒連上？）")
    return ps


def db():
    p = Path(os.environ.get("SNOW_REELS_DB") or os.environ.get("SKI_REEL_DB") or CFG["catalog"]).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    c.executescript(
        """create table if not exists files(path text primary key, size int, kind text, day text, dur real, hlg int, status text, lat real, lon real, cam text);
        create table if not exists cands(id integer primary key autoincrement, path text, kind text, type text, day text, t0 real, dur real,
          h real, me real, sharp real, steady real, action real, air real, air_t real, fall int, snow real, board real,
          unique(path, t0));"""
    )
    if "ts" not in {r[1] for r in c.execute("pragma table_info(files)")}:
        c.execute("alter table files add column ts text")  # 拍攝時間 HH:MM，舊資料庫自動補欄
    return c


def area(lat, lon):
    """所在雪場的名稱；不在任何設定的雪場範圍就回 None"""
    for a in CFG["areas"]:
        dy, dx = (lat - a["lat"]) * 111, (lon - a["lon"]) * 111 * math.cos(math.radians(lat))
        if math.hypot(dx, dy) <= a["km"]:
            return a["name"]
    return None


def excluded(p):
    return any(x in str(p) for x in CFG["exclude"])


def snow_frac(v):
    x = cv2.cvtColor(cv2.resize(v, (96, 170)), cv2.COLOR_BGR2HSV)
    return float(((x[..., 1] < 70) & (x[..., 2] > 130)).mean())


def body(v, b):
    """人框 → 外套和雪褲的 HSV 像素"""
    x0, y0, x1, y1 = b
    w, h = x1 - x0, y1 - y0
    x = cv2.cvtColor(v, cv2.COLOR_BGR2HSV)

    def part(a, z):
        return x[int(y0 + a * h) : int(y0 + z * h) + 1, int(x0 + 0.2 * w) : int(x1 - 0.2 * w) + 1].reshape(-1, 3).astype(int)

    return part(0.14, 0.48), part(0.58, 0.86)


def wear(x, o):
    """像素有多少比例落在設定的顏色範圍；色相起點大於終點代表跨過紅色"""
    ok = np.ones(len(x), bool)
    for i, k in enumerate("hsv"):
        if o.get(k):
            a, z = o[k]
            ok &= (x[:, i] >= a) & (x[:, i] <= z) if a <= z else (x[:, i] >= a) | (x[:, i] <= z)
    return ok.mean()


def is_me(v, b):
    """外套和雪褲符合 outfit 設定的程度，0–1。沒設定穿著就不認人，一律當 1"""
    o = CFG["outfit"]
    if not o:
        return 1.0
    up, lo = body(v, b)
    if not len(up) or not len(lo):
        return 0.0
    return float(min(1, wear(up, o["jacket"]) / 0.3) * min(1, wear(lo, o["pants"]) / 0.45))


def detect(model, v):
    """回傳 (人框或 None, 有沒有板)"""
    r = model.predict(v, classes=[0, 30, 31, 36], conf=0.25, verbose=False, device="mps", imgsz=640)[0].boxes
    c, x = r.cls.cpu().numpy(), r.xyxy.cpu().numpy()
    ps = x[c == 0]
    if not len(ps):
        return None, False
    me = [is_me(v, b) for b in ps]
    h = (ps[:, 3] - ps[:, 1]) / VH
    b = ps[int(np.argmax(h * (0.3 + np.array(me))))]
    bd = any(s[0] < b[2] and s[2] > b[0] and s[3] > b[1] + 0.6 * (b[3] - b[1]) for s in x[c != 0])
    return b, bd


def raw(p, vf, w, h, seek=()):
    """逐格解碼（串流，不把整支影片放進記憶體）"""
    pr = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-hwaccel", "videotoolbox", *seek, "-i", str(p), "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h * 3
    try:
        while len(b := pr.stdout.read(n)) == n:
            yield np.frombuffer(b, np.uint8).reshape(h, w, 3)
    finally:
        pr.kill()
        pr.stdout.close()
        pr.wait()


def phone_frames(p, fps, t0=0, dur=None, w=VW, h=VH):
    seek = ["-ss", f"{t0:.3f}"] + (["-t", f"{dur:.3f}"] if dur else [])
    return raw(p, f"fps={fps}:round=down,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}", w, h, seek)


def has_snow(p, dur):
    """只跳到三個時間點各抽一格，不必解整支；沒雪就不再打開"""
    for q in (1 / 6, 1 / 2, 5 / 6):
        for v in phone_frames(p, 30, dur * q, 0.2):
            if snow_frac(v) >= 0.12:
                return True
            break
    return False


def x5_frames(p, fps, t0=0, dur=None, w=VW, h=VH, smooth_s=0.0, turn=None, person=None, look=None):
    """LRV 雙魚眼 → 水平穩定、朝向滑行者的直式視角；turn 若給 list 會填入每格轉彎量

    person：候選的人物高度；有給就套用和正式輸出相同的開闊取景（掃描量測時不給，維持固定視角）
    look：（方位, 仰角）度，鏡頭轉開拍風景；方位 0 是滑行者的正對面，右為負"""
    import reframe as rf

    tt, rs, _, gyr = rf.orientation(str(p), step=10)
    f0 = rf.frame0(str(p))
    body = rs @ np.array([0, 0.8, 0.6])
    if smooth_s:
        body = rf.smooth(body, round(smooth_s * 100))
    hfov, tilt = 120, 0.0
    if person:
        fit = 4 * np.rad2deg(np.arctan(np.tan(np.deg2rad(120) / 4) * person / 0.31))
        hfov, tilt = rf.open_view(float(np.clip(fit, 100, 172)), w, h, **CFG["frame360"])
    if look:
        hfov, tilt = 105, 0.0
    ray = rf.rays(w, h, hfov)
    seek = ["-ss", f"{t0:.3f}"] + (["-t", f"{dur:.3f}"] if dur else [])
    for i, im in enumerate(raw(p, f"fps={fps}:round=down,scale=1664:832", 1664, 832, seek)):
        j = min(np.searchsorted(tt, f0 + (t0 + i / fps) * 1e6), len(tt) - 1)
        f = body[j] / np.linalg.norm(body[j])
        el = np.clip(np.arcsin(f[2]), np.deg2rad(-35), np.deg2rad(10))
        hd = f[:2] / max(np.linalg.norm(f[:2]), 1e-6)
        if look:
            a, el = np.arctan2(hd[1], hd[0]) + np.pi + np.deg2rad(look[0]), np.deg2rad(look[1])
            hd = np.array([np.cos(a), np.sin(a)])
        if turn is not None:
            g = gyr[j : j + round(100 / fps)]
            turn.append(float(np.linalg.norm(g.mean(0))) if len(g) else 0.0)
        yield rf.sample(im[:, :832], im[:, 832:], ray, rs[j].T @ rf.view_matrix(np.r_[hd * np.cos(el + tilt), np.sin(el + tilt)]), w, h)


def analyse(model, frames):
    """每格量測 → (n, 9)：cx cy h 高寬比 me 人物清晰度 有板 雪比例 全畫面清晰度"""
    out = []
    for v in frames:
        b, bd = detect(model, v)
        q = [np.nan] * 6
        if b is not None:
            w, h = b[2] - b[0], b[3] - b[1]
            g = cv2.cvtColor(v[int(b[1]) : int(b[3]) + 1, int(b[0]) : int(b[2]) + 1], cv2.COLOR_BGR2GRAY)
            q = [(b[0] + b[2]) / 2 / VW, (b[1] + b[3]) / 2 / VH, h / VH, h / max(w, 1), is_me(v, b), cv2.Laplacian(g, cv2.CV_64F).var()]
        out.append([*q, bd, snow_frac(v), cv2.Laplacian(cv2.cvtColor(v, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()])
    return np.array(out, float).reshape(-1, 9)


def windows(m, turn=None, board_needed=True, snow_min=0.12):
    """所有合格的滑行視窗（會互相重疊，由呼叫端挑不重疊的）"""
    k, out = round(WIN * RATE), []
    for a in range(len(m) - k + 1):
        q = m[a : a + k]
        ok = ~np.isnan(q[:, 2])
        if ok.mean() < 0.8 or np.nanmedian(q[:, 2]) < 0.13 or q[:, 7].mean() < snow_min or (board_needed and q[:, 6].mean() < 0.4):
            continue
        q2 = q[ok]
        jerk = np.abs(np.diff(q2[:, :2], 2, axis=0)).mean() if len(q2) > 2 else 1
        if turn is not None:
            act = float(np.mean(turn[a : a + k])) + 0.3 * np.std(q2[:, 3])
        else:
            act = np.std(np.log(q2[:, 2])) + 0.5 * np.std(q2[:, 3]) + np.abs(np.diff(q2[:, 0])).mean()
        tail = m[a : a + k + RATE, 3]  # 多看 1 秒：接著跌倒的也標記
        out.append({"t": a / RATE, "type": "ride", "h": float(np.median(q2[:, 2])), "me": float(np.median(q2[:, 4])), "sharp": float(np.median(q2[:, 5])), "steady": float(-jerk), "action": float(act), "fall": int(np.nanmin(tail) < 0.85), "snow": float(q[:, 7].mean()), "board": float(q[:, 6].mean())})
    return out


def scenery(m, snow_min=0.2):
    """沒有明顯人物的雪景視窗（纜椅、山景）"""
    k, out = round(WIN * RATE), []
    for a in range(len(m) - k + 1):
        q = m[a : a + k]
        if (np.nan_to_num(q[:, 2]) > 0.12).mean() > 0.2 or q[:, 7].mean() < snow_min:
            continue
        s = q[:, 8]
        out.append({"t": a / RATE, "type": "scenery", "h": 0.0, "me": 0.0, "sharp": float(np.median(s)), "steady": float(-np.std(np.log(s + 1))), "action": 0.0, "fall": 0, "snow": float(q[:, 7].mean()), "board": 0.0})
    return out


def jumps(t, acc, f0):
    """IMU 失重（|acc|/中位數 <0.5）持續 ≥0.16 秒 → [(起點秒, 騰空秒)]"""
    u = 1e6 if np.median(np.diff(t)) > 100 else 1e3
    dt = np.median(np.diff(t)) / u
    k = max(1, round(0.04 / dt))
    a = np.linalg.norm(acc, axis=1)
    s = np.convolve(a / np.median(a), np.ones(k) / k, "same")
    e = np.diff(np.r_[0, (s < 0.5).astype(int), 0])
    return [((t[b] * 1e6 / u - f0) / 1e6, (c - b) * dt) for b, c in zip(np.flatnonzero(e == 1), np.flatnonzero(e == -1), strict=True) if (c - b) * dt >= 0.16]

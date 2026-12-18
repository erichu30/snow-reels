"""第一次使用：檢查這台 Mac、寫個人設定、量雪衣顏色、下載人物偵測模型

  start.py check
      逐項檢查並說明怎麼修；不改任何東西
  start.py init [--phone 資料夾…] [--360 資料夾…] [--camera x5|其他] [--photos 資料夾…] [--resort 名稱 緯度 經度 [公里]]
                [--exclude 字串…] [--data 資料夾] [--movies 資料夾] [--name 名字…] [--max360 3|不限]
      寫入個人設定；只改有給的項目。--resort 一次一個，重複執行可加多個；同名會取代
      --camera：360 相機是 Insta360 X5 寫 x5（讀原始檔），其他 360 相機寫「其他」（讀 App 匯出的全景影片）。--x5 是 --360 的舊名
  start.py outfit 照片…
      從本人的照片量外套和雪褲的顏色（每張取最大的人），存進設定並輸出檢查圖；--clear 取消認人
  start.py model
      從 Ultralytics 的 GitHub 下載 yolo11n.pt（5.4MB，AGPL-3.0 授權）
"""
import argparse
import hashlib
import json
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import common as cm

URL = "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt"
SHA = "0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1"
PORT = 19501
EDITS = "https://edits.instagram.com/desktop/"
UNSET = object()  # 沒給 --max360（不能用字串：argparse 會把字串預設值也拿去轉換）
PIXI = ('這台沒有 Homebrew，用 pixi 裝（不用密碼，AI 可以代跑，先問使用者）：curl -fsSL https://pixi.sh/install.sh | PIXI_NO_TELEMETRY=1 sh ，'
        '再 ~/.pixi/bin/pixi global install "ffmpeg[build=gpl*]" exiftool 。詳見 references/setup.md 第 1 節')


def own():
    return json.loads(cm.CONFIG.read_text()) if cm.CONFIG.is_file() else {}


def write(d):
    if b := cm.broken():
        raise SystemExit(f"{b} 是壞掉的捷徑（指到 {b.readlink()}，那裡已經不存在），沒有寫入。"
                         "私人 repo 搬走了就重跑它的 install.sh；不用了就刪掉這個捷徑再跑一次")
    cm.CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = cm.CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    tmp.chmod(0o600)
    tmp.replace(cm.CONFIG)
    print("已寫入", cm.CONFIG)


def listening(port):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def check(_):
    c, bad = cm.CFG, 0

    def line(ok, what, fix="", need=True):
        nonlocal bad
        bad += need and not ok
        print(f"{'好　' if ok else '缺　' if need else '注意'}　{what}" + ("" if ok or not fix else f"\n　　　→ {fix}"))

    print("== 這台 Mac")
    line(sys.platform == "darwin" and platform.machine() == "arm64", "Apple 晶片的 Mac", "影片解碼和人物偵測只支援 Apple 晶片的 Mac")
    brew = shutil.which("brew") or next((b for b in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if Path(b).is_file()), None)
    for x in ("ffmpeg", "ffprobe", "exiftool"):
        line(shutil.which(x), x, f"{brew} install {'exiftool' if x == 'exiftool' else 'ffmpeg'}" if brew else PIXI)
    if ff := shutil.which("ffmpeg"):
        enc = subprocess.run([ff, "-hide_banner", "-encoders"], check=False, capture_output=True, text=True).stdout
        acc = subprocess.run([ff, "-hide_banner", "-hwaccels"], check=False, capture_output=True, text=True).stdout
        if "/.pixi/" in ff:
            fix = "pixi 裝的要 GPL 版：~/.pixi/bin/pixi global remove ffmpeg 後再 ~/.pixi/bin/pixi global install \"ffmpeg[build=gpl*]\""
        elif brew and Path(ff).resolve().is_relative_to(Path(brew).resolve().parents[1]):
            fix = f"{brew} reinstall ffmpeg"
        else:
            fix = f"這個 ffmpeg 不是 Homebrew 或 pixi 裝的；改用 {f'{brew} install ffmpeg' if brew else 'pixi（見 references/setup.md 第 1 節）'}，並把它放到 PATH 前面"
        line(" libx264 " in enc and "videotoolbox" in acc, f"ffmpeg 有 x264 編碼和硬體解碼（{ff}）", "這個 ffmpeg 少了必要功能。" + fix)
    line(Path("/Applications/Edits.app").is_dir() or Path("~/Applications/Edits.app").expanduser().is_dir(), "Edits", f"到官方網頁 {EDITS} 下載（免費），拖進「應用程式」資料夾，打開後照畫面完成設定")
    line(listening(PORT), f"Edits 的自動化服務（127.0.0.1:{PORT}）", "Edits 沒開，或還沒開啟：Edits → 設定 → Automation → 開啟 Enable Automation Server，再照 references/setup.md 第 2 節接到 AI 助手；改過連接埠就忽略這行", need=False)
    line((cm.HERE.parents[1] / "color-style/scripts/grade.py").is_file(), "color-style skill", "要和 snow-reels 放在同一層資料夾")
    line(Path(c["yolo"]).expanduser().is_file(), "人物偵測模型", "start.py model")
    print("== 個人設定")
    if b := cm.broken():
        line(False, f"{b} 是壞掉的捷徑（指到 {b.readlink()}）", "私人 repo 搬走了就重跑它的 install.sh；不用了就刪掉這個捷徑")
    line(cm.CONFIG.is_file(), str(cm.CONFIG), "start.py init")
    line(c["phone_roots"] or c["360_roots"], "素材資料夾", "start.py init --phone … 或 --360 …")
    if c["360_roots"]:
        cam = cm.CAMS360[c["cam360"]]
        line(True, f"360 相機：{cam['name']}，讀{cam['files']}", "")
        line(cam["tested"], "這種 360 相機用真的檔案測過", "還沒有人用真的檔案完整跑過；第一次先剪一兩段看結果，有問題告訴 AI 助手", need=False)
    for k in ("phone_roots", "360_roots", "photo_roots"):
        for p in c.get(k, []):
            line(Path(p).expanduser().is_dir(), f"{k}：{p}", "外接硬碟或 NAS 沒連上，或路徑打錯")
    line(c.get("photo_roots") or c["phone_roots"], "照片資料夾（快閃版用；沒設定就找手機影片的資料夾）", "start.py init --photos …", need=False)
    line(c["areas"], f"雪場 {len(c['areas'])} 個", "沒設定也能用，但有地點的手機影片會全部被略過。start.py init --resort …", need=False)
    line(c["outfit"], "雪衣顏色", "沒設定就不分辨是不是本人。start.py outfit 照片…", need=False)
    line((cm.CONFIG.parent / "偏好.md").is_file(), "剪輯偏好", "讓 AI 助手照 references/setup.md 問你並寫好", need=False)
    d = Path(c["data"]).expanduser()
    while not d.exists():
        d = d.parent
    free = shutil.disk_usage(d).free / 1e9
    line(free > 10, f"可用空間 {free:.0f}GB", "建議留 10GB 以上", need=False)
    print("可以開始" if not bad else f"還缺 {bad} 項")
    return bool(bad)


def camera(v):
    """360 相機的寫法 → 設定值"""
    v = str(v).strip().lower().replace(" ", "")
    if v in ("x5", "insta360x5", "insta360-x5"):
        return "x5"
    if v in ("其他", "other", "pano", "全景"):
        return "other"
    raise argparse.ArgumentTypeError(f"「{v}」不認得：Insta360 X5 寫 x5，其他 360 相機寫「其他」")


def folder(p):
    p = Path(p).expanduser().resolve()
    if not p.is_dir():
        raise SystemExit(f"找不到資料夾 {p}")
    return str(p)


def init(a):
    d = own()
    if "x5_roots" in d:  # 舊版設定改成新名稱
        d.setdefault("360_roots", d["x5_roots"])
        if d.pop("x5_roots"):
            d.setdefault("cam360", "x5")
    for k, v in (("phone_roots", a.phone), ("360_roots", a.r360), ("photo_roots", a.photos)):
        if v is not None:
            d[k] = [folder(p) for p in v]
    if a.camera:
        d["cam360"] = a.camera
    if a.r360 and "cam360" not in d:
        print("注意：還沒說 360 相機是哪一種，先當成「其他」（讀 App 匯出的全景影片）。Insta360 X5 要加 --camera x5")
    for p in d.get("360_roots", []) if a.r360 and d.get("cam360") == "x5" else []:
        if not any(Path(p).glob("LRV_*.lrv")):
            print(f"注意：{p} 裡沒有 LRV_*.lrv。要填直接放著 .insv 和 .lrv 的那一層，兩種檔案都要複製")
    if a.exclude is not None:
        d["exclude"] = [x for x in a.exclude if x.strip()]  # 空字串會排除全部
    if a.name is not None:
        d["names"] = a.name
    if a.max360 is not UNSET:
        d["max360"] = a.max360  # None＝不設上限
    for k in ("data", "movies"):
        if getattr(a, k):
            d[k] = str(Path(getattr(a, k)).expanduser().resolve())
    if a.resort:
        if len(a.resort) not in (3, 4):
            raise SystemExit("--resort 要寫：名稱 緯度 經度 [公里]")
        n, (lat, lon, km) = a.resort[0], [float(x) for x in (*a.resort[1:], 15)[:3]]
        if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 < km <= 100):
            raise SystemExit("緯度在 -90 到 90、經度在 -180 到 180、公里在 100 以內；順序是先緯度再經度")
        d["areas"] = [x for x in d.get("areas", []) if x["name"] != n] + [{"name": n, "lat": lat, "lon": lon, "km": km}]
    write(d)
    print(json.dumps(d, ensure_ascii=False, indent=2))


def span(x):
    """像素 → 顏色範圍。黑白灰的色相沒有意義，只看飽和度和亮度"""
    import numpy as np

    s, v = np.median(x[:, 1]), np.median(x[:, 2])
    a, z = np.percentile(x[:, 2], [8, 92])
    if v < 55:  # 黑色：飽和度也不可靠
        return {"v": [0, int(z + 30)]}, "黑色或很深的顏色"
    o = {"v": [int(max(70 if s < 60 else 25, a - 60)), 255 if s < 60 else int(min(255, z + 60))]}  # 同一件衣服在陽光和陰影下差很多
    if s < 60:
        return o | {"s": [0, int(max(75, np.percentile(x[:, 1], 85)))]}, "白色、灰色或很淡的顏色"
    t = np.deg2rad(x[:, 0] * 2.0)
    m = np.angle((np.exp(1j * t) * x[:, 1]).sum())
    far = np.rad2deg(np.abs(np.angle(np.exp(1j * (t - m))))) / 2
    c, w = np.rad2deg(m) / 2 % 180, min(30, max(12, np.percentile(far, 80)))
    return o | {"h": [int(c - w) % 180, int(c + w) % 180], "s": [int(max(30, np.percentile(x[:, 1], 10) - 15)), 255]}, f"有彩度的顏色，色相約 {c * 2:.0f} 度"


def cutout(im, b):
    """把人框裡的背景塗黑（純黑 0,0,0 代表不要）"""
    import cv2
    import numpy as np

    x0, y0, x1, y1 = [int(v) for v in b]
    m = np.full(im.shape[:2], cv2.GC_BGD, np.uint8)
    m[y0 : y1 + 1, x0 : x1 + 1] = cv2.GC_PR_FGD
    cv2.grabCut(im, m, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
    o = np.maximum(im, 1)
    o[(m != cv2.GC_FGD) & (m != cv2.GC_PR_FGD)] = 0
    return o


def main_color(xs):
    """衣服的主要顏色：背包、護膝、手套多半是黑的，其他顏色夠多就不算黑色"""
    import numpy as np

    g = np.random.default_rng(0)
    x = np.concatenate([g.choice(q, 4000) for q in xs]).astype(np.uint8)  # 每張取一樣多，不讓大張的蓋過小張的
    lit = x[:, 2] >= 40
    if lit.mean() < 0.3:
        return x[~lit]
    x = x[lit]
    tint = x[:, 1] >= 50
    return x[tint] if tint.mean() >= 0.5 else x[~tint]


def outfit(a):
    d = own()
    if a.clear:
        d.pop("outfit", None)
        return write(d)
    if not a.photos:
        raise SystemExit("給 2 到 5 張看得到全身、穿著這季雪衣的照片")
    import cv2
    import numpy as np
    from ultralytics import YOLO

    model, ups, los, tiles, used = YOLO(cm.yolo()), [], [], [], []
    for f in a.photos:
        with tempfile.TemporaryDirectory() as t:  # 用 macOS 內建的 sips 轉檔，HEIC 也能讀
            j = Path(t) / "x.jpg"
            subprocess.run(["sips", "-s", "format", "jpeg", "-Z", "1600", str(Path(f).expanduser()), "--out", str(j)], check=True, capture_output=True)
            im = cv2.imread(str(j))
        b = model.predict(im, classes=[0], conf=0.4, verbose=False, device="mps")[0].boxes.xyxy.cpu().numpy()
        if not len(b):
            print("找不到人，略過：", f)
            continue
        b = b[np.argmax((b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]))]
        up, lo = cm.body(cutout(im, b), b)
        up, lo = up[up.any(1)], lo[lo.any(1)]
        if min(len(up), len(lo)) < 200:
            print("人太小或被擋住，略過：", f)
            continue
        used.append(f)
        ups.append(up)
        los.append(lo)
        x0, y0, x1, y1 = b.astype(int)
        h = y1 - y0
        for p, q in ((0.14, 0.48), (0.58, 0.86)):
            cv2.rectangle(im, (int(x0 + 0.2 * (x1 - x0)), int(y0 + p * h)), (int(x1 - 0.2 * (x1 - x0)), int(y0 + q * h)), (0, 0, 255), 3)
        c = im[y0 : y1 + 1, x0 : x1 + 1]
        tiles.append(cv2.resize(c, (max(1, int(c.shape[1] * 480 / c.shape[0])), 480)))
    if not ups:
        raise SystemExit("每張都找不到人，換別的照片")

    mu, ml = main_color(ups), main_color(los)
    (j, jn), (p, pn) = span(mu), span(ml)
    swatch = np.vstack([np.full((240, 120, 3), cv2.cvtColor(np.median(q, 0).astype(np.uint8)[None, None], cv2.COLOR_HSV2BGR)[0, 0], np.uint8) for q in (mu, ml)])
    d["outfit"] = {"jacket": j, "pants": p, "me_min": 0.5}
    cm.CFG["outfit"] = d["outfit"]
    print("外套：", jn, j)
    print("雪褲：", pn, p)
    for f, up, lo in zip(used, ups, los, strict=True):
        print(f"　{Path(f).name} 像本人的分數 {min(1, cm.wear(up, j) / 0.3) * min(1, cm.wear(lo, p) / 0.45):.2f}")
    if "h" not in j and "h" not in p:
        print("注意：外套和雪褲都沒有明顯顏色，穿黑白灰的人都可能被當成本人，挑片時要看圖確認")
    out = cm.data("穿著檢查.jpg")
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imencode(".jpg", np.hstack([*tiles, swatch]))[1].tofile(str(out))
    write(d)
    print("打開檢查圖：", out, "\n紅框要落在本人的外套和雪褲上；最右邊兩個色塊是量到的外套色（上）和雪褲色（下）。不對就換沒背背包、衣服沒被擋住的照片重跑")


def model(_):
    p = Path(cm.CFG["yolo"]).expanduser()
    if p.is_file():
        return print("已經有了：", p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(URL, timeout=60) as r:
        b = r.read(50_000_000)
    if hashlib.sha256(b).hexdigest() != SHA:
        raise SystemExit("下載的檔案和測試過的版本不同，沒有存檔")
    p.write_bytes(b)
    print("已存到", p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    s.add_parser("check")
    s.add_parser("model")
    p = s.add_parser("init")
    for k in ("phone", "photos", "exclude", "name", "resort"):
        p.add_argument(f"--{k}", nargs="*")
    p.add_argument("--360", "--x5", dest="r360", nargs="*", help="360 影片的資料夾（--x5 是舊名）")
    p.add_argument("--camera", type=camera, help="360 相機：x5 或「其他」")
    p.add_argument("--data")
    p.add_argument("--movies")
    p.add_argument("--max360", type=cm.limit, default=UNSET, help="360 最多幾段；不要上限就寫「不限」")
    p = s.add_parser("outfit")
    p.add_argument("photos", nargs="*")
    p.add_argument("--clear", action="store_true")
    a = ap.parse_args()
    sys.exit({"check": check, "init": init, "outfit": outfit, "model": model}[a.cmd](a))


if __name__ == "__main__":
    main()

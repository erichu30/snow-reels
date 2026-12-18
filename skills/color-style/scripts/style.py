"""辨識調色、存成風格、套用到影片或照片

  style.py measure 檔案 [--crop x,y,w,h] > stats.json     本機影片／照片／截圖 → 統計（連結用 measure.js）
  style.py fit 名稱 stats.json --label 中文名 --source 網址  統計 → 初版參數，存進 ~/.config/color-style/styles/
  style.py set 名稱 key=value …                          微調，例：sat=0.7 mid=0.02,0,-0.015
  style.py list | show 名稱
  style.py sheet out.jpg 檔案… [--styles a b] [--snow] [--dusk]    原圖與各風格並排
  style.py apply 名稱 輸入 輸出 [--snow] [--dusk]          套用到影片或照片
  style.py cube 名稱 out.cube                            匯出 LUT 給其他剪輯軟體
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

import grade as g

PHOTO = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic")
KEYS = {"y": 8, "sh": 3, "mid": 3, "hi": 3, "sat": 1, "cool": 1, "warm": 1, "sky": 1, "soft": 1, "bloom": 1, "grain": 1}


def info(p):
    r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,color_transfer:format=duration", "-of", "json", str(p)], capture_output=True, text=True, check=True).stdout)
    s = r["streams"][0]
    return float(r["format"].get("duration") or 0), "arib" in s.get("color_transfer", "")


def sdr(hlg):
    return f"scale=in_color_matrix=bt2020,format=gbrp16le,lut3d={g.HLG}," if hlg else ""


def still(p, t=None, long=960):
    """解一格成 SDR；ffmpeg 會套用直拍旋轉"""
    _, hlg = info(p)
    seek = ["-ss", f"{t:.3f}"] if t is not None else []
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "f.png"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *seek, "-i", str(p), "-frames:v", "1", "-vf", f"{sdr(hlg)}scale={long}:{long}:force_original_aspect_ratio=decrease,format=rgb24", str(f)], check=True)
        return cv2.imread(str(f))


def stills(p, n):
    if Path(p).suffix.lower() in PHOTO:
        return [still(p)]
    dur, _ = info(p)
    return [still(p, dur * (k + 0.5) / n) for k in range(n)]


def stat(bgr):
    x = bgr.reshape(-1, 3)[:, ::-1].astype(float)
    y = x @ g.W
    o = np.argsort(y)
    x, y, n = x[o], y[o], len(y)
    mx = x.max(1)
    sat = np.divide(mx - x.min(1), mx, out=np.zeros(n), where=mx > 0)

    def ms(m):
        return round(float(sat[m].mean()), 3) if m.sum() > n * 0.03 else None

    def part(a, b):
        return [round(float(v), 1) for v in x[int(n * a) : int(n * b)].mean(0)]

    lit = y > 25
    return {"y": [round(float(y[int(n * k)])) for k in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)], "sh": part(0, 0.2), "mid": part(0.4, 0.6), "hi": part(0.85, 0.99), "sat": ms(sat > -1), "warm": ms(lit & (x[:, 0] > x[:, 2])), "cool": ms(lit & (x[:, 2] > x[:, 0]))}


def fit(frames):
    """統計 → 初版參數。亮度分布與主體有關，所以只取部分強度，最後一定要看圖微調"""
    med = {k: np.median([f[k] for f in frames], 0) for k in ("y", "sh", "mid", "hi")}

    def mean(k, d):
        v = [f[k] for f in frames if f.get(k) is not None]
        return float(np.median(v)) if v else d

    lo = float(np.clip(med["y"][0] / 255, 0.005, 0.12))
    hi = float(np.clip(np.quantile([f["y"][6] for f in frames], 0.7) / 255, 0.78, 0.985))
    gm = float(np.clip((np.log(max(med["y"][3], 8) / 255) / np.log(0.42)) ** 0.6, 0.85, 1.45))
    curve = [round(lo + (hi - lo) * x**gm, 3) for x in g.X]

    def tint(k, s):
        v = med[k] / 255
        return [round(float(q), 3) for q in np.clip((v - v @ g.W) * s, -0.03, 0.03)]

    # 近黑像素的飽和度是雜訊，所以看較亮像素裡比較濃的那一側
    sat = float(np.median([max(f.get("warm") or 0, f.get("cool") or 0) or f["sat"] for f in frames]))
    return {"y": curve, "sat": round(float(np.clip(0.35 + sat, 0.3, 1.1)), 2), "cool": round(float(np.clip(mean("cool", 0.3) / 0.35, 0.3, 1.1)), 2), "warm": round(float(np.clip(mean("warm", 0.35) / 0.32, 0.6, 1.45)), 2), "sky": round(-0.3 * (gm - 1), 3), "sh": tint("sh", 0.4), "mid": tint("mid", 0.4), "hi": tint("hi", 0.4), "soft": 0.92, "bloom": 0.05, "grain": 4}


def path(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise SystemExit("風格名稱只用小寫英數與連字號；中文名放 --label")
    return g.MINE / f"{name}.json"


def write(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    s = json.dumps(d, ensure_ascii=False, indent=1)
    p.write_text(re.sub(r"\[[^\[\]{}]*\]", lambda m: re.sub(r"\s+", " ", m[0]), s))


def base(fs, snow):
    return g.snow(fs) if snow else g.NEUTRAL


def cmd_measure(a):
    fs = stills(a.args[0], 16)
    if a.crop:
        x, y, w, h = map(int, a.crop.split(","))
        im = cv2.imread(a.args[0])  # 截圖用原始像素座標
        if im is None:
            raise SystemExit("--crop 只用在截圖或照片")
        fs = [im[y : y + h, x : x + w]]
        if not fs[0].size:
            raise SystemExit("--crop 超出畫面")
    print(json.dumps({"kind": "file", "frames": [stat(f) for f in fs]}))


def cmd_fit(a):
    p = path(a.args[0])
    if g.find(p.stem) and not a.force:
        raise SystemExit(f"{p.stem} 已存在；換名稱，或確定要覆蓋時加 --force")
    d = json.loads(Path(a.args[1]).read_text())
    if not d.get("frames"):
        raise SystemExit(f"沒有統計資料：{d.get('error')}")
    write(p, {"label": a.label or a.args[0], "source": a.source, "added": datetime.date.today().isoformat(), "notes": a.notes, "params": fit(d["frames"]), "stats": d["frames"]})
    print(p)
    cmd_show(a)


def cmd_set(a):
    p = path(a.args[0])
    g.load(a.args[0])
    d = json.loads(g.find(p.stem).read_text())  # 改內建風格時另存一份到自己的資料夾
    for kv in a.args[1:]:
        k, _, v = kv.partition("=")
        q = [float(x) for x in v.split(",")] if v else []
        if KEYS.get(k) != len(q):
            raise SystemExit(f"{kv}：可調 {KEYS}（數字＝需要幾個值）")
        d["params"][k] = q if len(q) > 1 else q[0]
    if a.notes:
        d["notes"] = a.notes
    write(p, d)
    cmd_show(a)


def cmd_list(_):
    for n in g.names():
        d = json.loads(g.find(n).read_text())
        print(f"{n:16s} {d['label']}  {d.get('notes') or ''}  {d.get('source') or ''}")


def cmd_show(a):
    for k, v in g.load(a.args[0]).items():
        print(f"  {k:6s} {v}")


def table(name, s, dusk=False):
    return g.lut(s, g.load(name), dusk)


def paint(im, t, p):
    """numpy 近似（含柔焦與光暈），只給並排圖用"""
    q = im.astype(np.float32) / 255 * (g.N - 1)
    i = np.clip(q.astype(int), 0, g.N - 2)
    f = q - i
    o = np.zeros_like(im, np.float32)
    for k in range(8):
        e = np.array([k >> 2 & 1, k >> 1 & 1, k & 1])
        w = np.prod(np.where(e, f, 1 - f), -1, keepdims=True)
        j = i + e
        o += w * t[j[..., 0], j[..., 1], j[..., 2]][..., ::-1]
    s = min(im.shape[:2]) / 1080
    o = o * p["soft"] + cv2.GaussianBlur(o, (0, 0), 9 * s) * (1 - p["soft"])
    b = cv2.GaussianBlur(o, (0, 0), 34 * s)
    return (np.clip(o * (1 - p["bloom"]) + (1 - (1 - o) * (1 - b)) * p["bloom"], 0, 1) * 255).astype(np.uint8)


def cmd_sheet(a):
    rows = []
    for p in a.args[1:]:
        for im in stills(p, a.frames):
            s = base([im], a.snow)
            h = 420
            cell = [im, *(paint(im, table(n, s, a.dusk), g.load(n)) for n in a.styles or g.names())]
            out = []
            for n, c in zip(["original", *(a.styles or g.names())], cell, strict=True):
                c = cv2.resize(c, (round(c.shape[1] * h / c.shape[0]), h), interpolation=cv2.INTER_AREA)
                c[:28] = 0
                cv2.putText(c, n, (6, 20), 0, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
                out.append(c)
            rows.append(np.hstack(out))
    w = max(r.shape[1] for r in rows)
    cv2.imwrite(a.args[0], np.vstack([np.pad(r, ((0, 0), (0, w - r.shape[1]), (0, 0))) for r in rows]), [cv2.IMWRITE_JPEG_QUALITY, 90])
    print(a.args[0])


def cmd_apply(a):
    name, src, dst = a.args[0], Path(a.args[1]), Path(a.args[2])
    if dst.exists():
        raise SystemExit(f"{dst} 已存在，不覆蓋")
    p, photo = g.load(name), src.suffix.lower() in PHOTO
    _, hlg = info(src)
    fs = stills(src, 6)
    s = base(fs, a.snow)
    with tempfile.TemporaryDirectory() as d:
        cube = Path(d) / "l.cube"
        g.save(cube, g.lut(s, p, a.dusk))
        r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(src)], capture_output=True, text=True, check=True).stdout)["streams"][0]
        fc = f"[0:v]{sdr(hlg)}format=gbrp[g];{g.chain(cube, p, min(r['width'], r['height']) / 1080, not photo)}"
        enc = ["-frames:v", "1", "-q:v", "2"] if photo else ["-map", "0:a?", "-c:a", "copy", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-color_range", "tv", "-movflags", "+faststart"]
        if photo:
            fc = fc.removesuffix("[v]") + ",scale=out_range=pc,format=yuvj420p[v]"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", str(src), "-filter_complex", fc, "-map", "[v]", *enc, str(dst)], check=True)
    print(dst)


def cmd_cube(a):
    g.save(a.args[1], table(a.args[0], g.NEUTRAL))
    print(a.args[1], "（只含顏色與明暗；柔焦、光暈、顆粒不在 LUT 裡）")


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    need = {"measure": 1, "fit": 2, "set": 2, "list": 0, "show": 1, "sheet": 2, "apply": 3, "cube": 2}
    q.add_argument("cmd", choices=list(need))
    q.add_argument("args", nargs="*")
    q.add_argument("--crop")
    q.add_argument("--label")
    q.add_argument("--source")
    q.add_argument("--notes")
    q.add_argument("--force", action="store_true")
    q.add_argument("--styles", nargs="*")
    q.add_argument("--frames", type=int, default=3)
    q.add_argument("--snow", action="store_true", help="雪景：先用雪的顏色統一曝光與白平衡")
    q.add_argument("--dusk", action="store_true", help="黃昏／夜燈：保留暖色、不拉亮")
    a = q.parse_args()
    if len(a.args) < need[a.cmd]:
        q.error(f"{a.cmd} 參數不足")
    globals()[f"cmd_{a.cmd}"](a)


if __name__ == "__main__":
    sys.exit(main())

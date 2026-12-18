"""快閃版：照片和影片對著拍點快切。先選歌、取拍點，再排素材。做法見 references/flash.md

  flash.py beats 名稱 --t0 秒 --beats 秒… | --file 拍點.txt [--song 歌名]
      存 Edits 給的拍點。t0＝成片從歌曲第幾秒開始
  flash.py photos 名稱 2026-01 2026-03
      依拍攝月份列照片：只讀拍攝資訊，不打開畫面
  flash.py show 名稱 [狀態…]
      列出照片（resort / nogps / elsewhere / screen；要 / 不要）
  flash.py thumbs 名稱 [--ids 編號…] [--status resort nogps]
      做縮圖：勾選頁 index.html 給使用者，編號總表 sheet_NN.jpg 給 AI 看
  flash.py mark 名稱 要 1 2 5-8 不要 3 4
      記下使用者的選擇（直接貼勾選頁複製的那一行也可以）
  flash.py check 名稱
      檢查時間軸 timeline.json，列出每個鏡頭的起訖格數
  flash.py sort 名稱
      "sort": true 的段落：照片依亮度重排，讓相鄰的明暗接近
  flash.py draft 名稱
      無聲草稿（540x960，左上角標鏡頭編號）和 sheet.jpg
  flash.py render 名稱 --look 風格
      正式輸出到 ~/Movies/snow-reels_名稱/：每段一個檔（尾端多 6 格）＋整支 _joined.mp4
"""
import argparse
import hashlib
import itertools
import json
import random
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import common as cm
import cut360
import pano
import render as rd
from render import grade

FPS, TAIL = 30, 6
PHOTO = (".jpg", ".jpeg", ".heic", ".heif", ".png")
SRGB = "/System/Library/ColorSync/Profiles/sRGB Profile.icc"
ZOOM = [1.0, 1.04]  # 照片預設慢慢推近


def home(name):
    if not re.fullmatch(r"[^/\\.][^/\\]*", name):
        raise SystemExit("名稱不能有 / 或以 . 開頭")
    d = cm.data("快閃", name)
    d.mkdir(parents=True, exist_ok=True)
    return d


def jload(p, default=None):
    if not p.is_file():
        if default is None:
            raise SystemExit(f"找不到 {p}")
        return default
    return json.loads(p.read_text())


def jsave(p, d):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
    tmp.replace(p)


# ── 拍點 ──────────────────────────────────────────────


def cmd_beats(a):
    xs = [float(x) for x in a.beats or []]
    if a.file:
        xs += [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", Path(a.file).expanduser().read_text())]
    b = sorted({round(x, 3) for x in xs if x > a.t0})
    if len(b) < 4:
        raise SystemExit("t0 之後至少要有 4 個拍點")
    g = float(np.median(np.diff(b)))
    if np.max(np.diff(b)) > 3 * g:
        print("注意：有拍點間隔特別長，可能漏了拍點，請再查一次 beatMarkers")
    jsave(home(a.name) / "beats.json", {"song": a.song, "t0": a.t0, "beats": b})
    print(f"{len(b)} 拍，每拍約 {g:.2f} 秒（約 {60 / g:.0f} BPM、{g * FPS:.0f} 格）；第一拍在成片第 {(b[0] - a.t0) * FPS:.0f} 格")


def frame(t, t0):
    return round((t - t0) * FPS)


# ── 照片清單 ──────────────────────────────────────────


def photo_roots():
    key = "photo_roots" if cm.CFG.get("photo_roots") else "phone_roots"
    return cm.roots(key)


def photo_files(root, m0, m1):
    def ok(f):
        return f.suffix.lower() in PHOTO and not f.name.startswith("._") and not cm.excluded(f)

    if any(d.is_dir() and re.fullmatch(r"20\d\d", d.name) for d in root.iterdir()):  # 年/月 分好的資料夾
        out, (y, m) = [], map(int, m0.split("-"))
        while f"{y}-{m:02d}" <= m1:
            d = root / f"{y}" / f"{m:02d}"
            out += [f for f in d.rglob("*") if ok(f)] if d.is_dir() else []
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out, False
    return [f for f in root.rglob("*") if ok(f)], True


def photo_meta(paths):
    paths = [p for p in paths if "\n" not in p and "\r" not in p and not p.startswith("-")]
    if not paths:
        return {}
    keys = ["DateTimeOriginal", "CreateDate", "Make", "Model", "GPSLatitude", "GPSLongitude", "ImageWidth", "ImageHeight"]
    r = subprocess.run(["exiftool", "-j", "-n", *[f"-{k}" for k in keys], "-@", "-"], input="\n".join(paths), capture_output=True, text=True, check=False).stdout
    return {x["SourceFile"]: x for x in json.loads(r or "[]")}


def cmd_photos(a):
    from scan import area, day_of

    m0, m1 = a.months
    if not all(re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", x) for x in (m0, m1)):
        raise SystemExit("月份要寫成 2026-12")
    fs = []
    for root in photo_roots():
        fs += photo_files(root, m0, m1)[0]
    print(f"讀 {len(fs)} 張的拍攝資訊…", flush=True)
    info = photo_meta([str(f) for f in fs])
    f_json = home(a.name) / "photos.json"
    old = {p["path"]: p.get("pick") for p in jload(f_json, [])}
    out, seen, n = [], set(), Counter()
    for f in sorted(fs, key=str):
        r = info.get(str(f), {})
        day = day_of(r)
        if not day or not m0 <= day[:7] <= m1:
            continue
        key = (r.get("DateTimeOriginal"), f.stat().st_size)
        if key in seen:  # 同一張存了兩份
            continue
        seen.add(key)
        lat, lon = r.get("GPSLatitude"), r.get("GPSLongitude")
        gps = isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and (lat or lon)
        cam = f"{r.get('Make') or ''} {r.get('Model') or ''}".strip()
        st = "screen" if not cam else "nogps" if not gps else "resort" if area(lat, lon) else "elsewhere"
        n[st] += 1
        out.append({"id": len(out) + 1, "path": str(f), "day": day, "time": str(r.get("DateTimeOriginal") or "")[11:16], "status": st,
                    "lat": lat if gps else None, "lon": lon if gps else None, "w": r.get("ImageWidth"), "h": r.get("ImageHeight"), "cam": cam, "pick": old.get(str(f))})
    jsave(f_json, out)
    for k, v in sorted(n.items()):
        print(k, v)
    days = Counter((p["day"], p["status"]) for p in out if p["status"] in ("resort", "nogps"))
    for (d, s), v in sorted(days.items()):
        print(f"  {d} {s:6s} {v} 張")
    print(f"共 {len(out)} 張，存在 {f_json}；還沒打開任何照片。先給使用者看日期和數量、問有沒有不能開的，同意範圍後才 thumbs")


def photos(name):
    return jload(home(name) / "photos.json", [])


def cmd_show(a):
    for p in photos(a.name):
        if not a.status or p["status"] in a.status or p.get("pick") in a.status:
            print(f"{p['id']:5d} {p['status']:9s} {p['day']} {p['time']:5s} {Path(p['path']).name:28s} {p['cam']:20s} {p.get('pick') or ''}")


def sips(src, out, size):
    subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "88", "-m", SRGB, "-Z", str(size), str(src), "--out", str(out)], check=True, capture_output=True)


def thumb(d, p):
    t = d / "縮圖" / f"{p['id']}.jpg"
    if not t.is_file():
        t.parent.mkdir(exist_ok=True)
        sips(p["path"], t, 360)
    return t


PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>挑照片</title><style>
body{font:14px -apple-system,sans-serif;margin:0;background:#111;color:#eee}header{position:sticky;top:0;background:#222;padding:8px;z-index:1}
#g{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px;padding:8px}
.c{position:relative;cursor:pointer;border:4px solid transparent;border-radius:6px;overflow:hidden;background:#000}
.c img{width:100%;height:200px;object-fit:contain;display:block}.c span{position:absolute;left:4px;top:2px;text-shadow:0 0 3px #000}
.c.y{border-color:#2c2}.c.n{border-color:#d33;opacity:.45}textarea{width:100%;height:3em}
</style><header>點一下＝要（綠），再點＝不要（紅），再點＝取消。挑完按「複製」，貼給 AI 助手。
<button id=cp>複製</button> <span id=cnt></span><textarea id=ans readonly></textarea></header><div id=g></div>
<script>const P=__DATA__,K='flash-'+__NAME__,S=JSON.parse(localStorage[K]||'{}');
for(const p of P){if(p.pick&&!(p.id in S))S[p.id]=p.pick==='要'?'y':'n'}
const g=document.getElementById('g');
function upd(){const y=[],n=[];for(const p of P){const s=S[p.id];if(s==='y')y.push(p.id);if(s==='n')n.push(p.id)}
ans.value='要 '+y.join(' ')+' 不要 '+n.join(' ');cnt.textContent=`要 ${y.length}、不要 ${n.length}、共 ${P.length}`;localStorage[K]=JSON.stringify(S)}
for(const p of P){const c=document.createElement('div');c.className='c '+(S[p.id]||'');
c.innerHTML=`<img loading=lazy src="縮圖/${p.id}.jpg"><span>${p.id}　${p.day.slice(5)} ${p.time}</span>`;
c.onclick=()=>{S[p.id]={undefined:'y',y:'n',n:undefined}[S[p.id]];if(!S[p.id])delete S[p.id];c.className='c '+(S[p.id]||'');upd()};g.append(c)}
cp.onclick=()=>{ans.select();navigator.clipboard?navigator.clipboard.writeText(ans.value):document.execCommand('copy')};upd()</script>"""


def cmd_thumbs(a):
    d, ps = home(a.name), photos(a.name)
    want = set(a.ids or [])
    ps = [p for p in ps if (p["id"] in want if want else p["status"] in a.status) and p.get("pick") != "不要"]
    if not ps:
        raise SystemExit("沒有符合的照片")
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda p: thumb(d, p), ps))
    (d / "index.html").write_text(PAGE.replace("__DATA__", json.dumps([{k: p[k] for k in ("id", "day", "time", "pick")} for p in ps])).replace("__NAME__", json.dumps(a.name)))
    for f in d.glob("sheet_*.jpg"):
        f.unlink()
    tiles = []
    for p in ps:
        im = cv2.imread(str(thumb(d, p)))
        s = 200 / max(im.shape[:2])
        im = cv2.resize(im, (max(1, int(im.shape[1] * s)), max(1, int(im.shape[0] * s))), interpolation=cv2.INTER_AREA)
        t = np.zeros((200, 200, 3), np.uint8)
        y, x = (200 - im.shape[0]) // 2, (200 - im.shape[1]) // 2
        t[y : y + im.shape[0], x : x + im.shape[1]] = im
        for col, w in (((0, 0, 0), 4), ((0, 255, 255), 1)):
            cv2.putText(t, str(p["id"]), (4, 22), 0, 0.7, col, w)
        tiles.append(t)
    for i in range(0, len(tiles), 48):
        page = tiles[i : i + 48] + [np.zeros((200, 200, 3), np.uint8)] * (-len(tiles[i : i + 48]) % 8)
        cv2.imwrite(str(d / f"sheet_{i // 48 + 1:02d}.jpg"), np.vstack([np.hstack(page[j : j + 8]) for j in range(0, len(page), 8)]))
    print(f"{len(ps)} 張。勾選頁（給使用者）：{d / 'index.html'}\n編號總表（給 AI）：{d}/sheet_*.jpg")


def parse_marks(words):
    """「要 1 2 5-8 不要 3」→ {1:'要', …}；冒號、逗號都可以"""
    mode, out = None, {}
    for w in re.split(r"[\s,，、:：]+", " ".join(words)):
        if w in ("要", "不要", "取消"):
            mode = w
        elif m := re.fullmatch(r"(\d+)(?:-(\d+))?", w):
            if not mode:
                raise SystemExit("編號前要先寫「要」或「不要」")
            for i in range(int(m[1]), int(m[2] or m[1]) + 1):
                out[i] = None if mode == "取消" else mode
        elif w:
            raise SystemExit(f"看不懂：{w}")
    return out


def cmd_mark(a):
    f, ps = home(a.name) / "photos.json", photos(a.name)
    ids = {p["id"] for p in ps}
    m = parse_marks(a.words)
    if bad := sorted(set(m) - ids):
        raise SystemExit(f"沒有這些編號：{bad}")
    for p in ps:
        if p["id"] in m:
            p["pick"] = m[p["id"]]
    jsave(f, ps)
    c = Counter(p.get("pick") for p in ps)
    print(f"要 {c['要']}、不要 {c['不要']}、未定 {c[None]}")


# ── 時間軸 ────────────────────────────────────────────


def plan(name):
    """timeline.json → (設定, 鏡頭, [(段號, 段名, 鏡頭名, 起格, 迄格)])"""
    d = home(name)
    bt, tl = jload(d / "beats.json"), jload(d / "timeline.json")
    t0, B = bt["t0"], bt["beats"]
    end = frame(tl["end"], t0) if tl.get("end") else frame(B[-1], t0)

    def pt(x):
        if x == "start":
            return 0
        if x == "end":
            return end
        if isinstance(x, str) and x.startswith("f"):
            return int(x[1:])
        if not isinstance(x, int) or not -len(B) <= x < len(B):
            raise SystemExit(f"拍點 {x!r} 不存在（共 {len(B)} 拍，從 0 算）")
        return frame(B[x], t0)

    ph = {p["id"]: p for p in photos(name)}
    shots = {}
    for k, s in tl["shots"].items():
        s = dict(s)
        if "photo" in s:
            v = s["photo"]
            if isinstance(v, int) or str(v).isdigit():
                if int(v) not in ph:
                    raise SystemExit(f"鏡頭 {k}：照片清單沒有 {v} 號")
                v = ph[int(v)]["path"]
            s |= {"kind": "photo", "path": str(Path(v).expanduser())}
        elif "file" in s:
            p = Path(s["file"]).expanduser()
            kind = cm.kind360(p) if p.suffix.lower() in (".lrv", ".insv") or pano.is_pano(p) else "phone"
            s |= {"kind": kind, "path": str(cut360.source(p) if kind != "phone" else p), "t": float(s.get("t", 0))}
        else:
            raise SystemExit(f"鏡頭 {k} 要有 photo 或 file")
        if not Path(s["path"]).is_file():
            raise SystemExit(f"鏡頭 {k}：找不到 {s['path']}")
        if cm.excluded(s["path"]):
            raise SystemExit(f"鏡頭 {k}：{s['path']} 在設定的排除清單裡")
        shots[k] = s
    cuts = []
    for i, sec in enumerate(tl["sections"], 1):
        for it in sec["items"]:
            if "frames" in it:
                a, b = it["frames"]
            else:
                x = it["beats"]
                a, b = (pt(x), pt(x + 1)) if isinstance(x, int) else (pt(x[0]), pt(x[1]))
            names = it["shots"]
            e = [round(a + (b - a) * j / len(names)) for j in range(len(names) + 1)]
            cuts += [(i, sec["name"], n, p, q) for n, p, q in zip(names, e, e[1:], strict=False)]
    errs = [f"{n} 不在 shots 裡" for *_, n, _, _ in cuts if n not in shots]
    errs += [f"{c[2]}（{c[3]}–{c[4]} 格）長度不是正數" for c in cuts if c[4] <= c[3]]
    errs += [f"{p[2]} 結束在 {p[4]} 格，{q[2]} 卻從 {q[3]} 格開始" for p, q in itertools.pairwise(cuts) if p[4] != q[3]]
    if cuts and cuts[0][3] != 0:
        errs.append(f"第一個鏡頭要從 0 格開始（現在 {cuts[0][3]}）；開頭用 \"beats\": [\"start\", 0]")
    if errs:
        raise SystemExit("時間軸有錯：\n  " + "\n  ".join(errs))
    return tl, shots, cuts


def cmd_check(a):
    _, shots, cuts = plan(a.name)
    last = None
    for no, (i, sec, n, p, q) in enumerate(cuts, 1):
        if sec != last:
            print(f"== {i:02d} {sec}")
            last = sec
        s = shots[n]
        what = Path(s["path"]).name + ("" if s["kind"] == "photo" else f" {s['t']:.2f}s 起")
        warn = "　← 太短，看不清楚" if q - p < 5 else ""
        print(f"  #{no:<3d}{n:12s} {s['kind']:5s} {p:4d}–{q:<4d} {q - p:3d} 格  {what}{warn}")
    used = Counter(c[2] for c in cuts)
    if extra := [k for k in shots if k not in used]:
        print("沒用到的鏡頭：", " ".join(extra))
    if twice := [k for k, v in used.items() if v > 1 and shots[k]["kind"] != "photo"]:
        print("同一個影片鏡頭用了兩次以上（每次都從同一秒開始）：", " ".join(twice))
    k = Counter(shots[c[2]]["kind"] for c in cuts)
    print(f"共 {len(cuts)} 個鏡頭（照片 {k['photo']}、手機 {k['phone']}、360 {k['x5'] + k['pano']}），{cuts[-1][4]} 格＝{cuts[-1][4] / FPS:.2f} 秒")


def bright(d, p):
    im = cv2.imread(str(thumb(d, p)), cv2.IMREAD_GRAYSCALE)
    return float(im.mean() / 255)


def cmd_sort(a):
    d = home(a.name)
    tl, shots, _ = plan(a.name)
    ph = {p["path"]: p for p in photos(a.name)}
    rnd = random.Random(7)
    for sec in tl["sections"]:
        if not sec.get("sort"):
            continue
        slots = [(i, j) for i, it in enumerate(sec["items"]) for j, n in enumerate(it["shots"]) if shots[n]["kind"] == "photo"]
        o = [sec["items"][i]["shots"][j] for i, j in slots]
        y = {n: bright(d, ph.get(shots[n]["path"]) or {"id": hashlib.sha1(shots[n]["path"].encode()).hexdigest()[:10], "path": shots[n]["path"]}) for n in o}

        def cost(x, y=y):
            return sum(abs(y[p] - y[q]) for p, q in itertools.pairwise(x))

        best = cost(o)
        for _ in range(20000 if len(o) > 2 else 0):
            i, j = sorted(rnd.sample(range(len(o)), 2))
            m = o[:i] + o[i : j + 1][::-1] + o[j + 1 :]
            if (c := cost(m)) < best:
                o, best = m, c
        for (i, j), n in zip(slots, o, strict=True):
            sec["items"][i]["shots"][j] = n
        print(sec["name"], " ".join(f"{n}:{y[n]:.2f}" for n in o))
    shutil.copy(d / "timeline.json", d / "timeline.bak.json")
    jsave(d / "timeline.json", tl)
    print("已改寫 timeline.json（原本的存成 timeline.bak.json）")


# ── 輸出 ──────────────────────────────────────────────


def probe(p):
    q = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer:format=duration", "-of", "json", p], capture_output=True, text=True, check=True).stdout)
    return float(q["format"]["duration"]), "arib" in q["streams"][0].get("color_transfer", "")


def base(d, k, s, n, final):
    """影片鏡頭的底片（未調色），存在 base/，同樣的參數下次直接用"""
    key = json.dumps([s["path"], s["t"], n, s.get("look"), s.get("frame"), final and cm.is360(s["kind"]), cm.CFG["frame360"]])
    out = d / "base" / f"{k}_{hashlib.sha1(key.encode()).hexdigest()[:10]}.mov"
    if out.is_file():
        return out
    out.parent.mkdir(exist_ok=True)
    total, hlg = probe(s["path"])
    if s["t"] + n / FPS > total + 0.05:
        print(f"注意：{k} 從 {s['t']}s 起要 {n / FPS:.2f} 秒，但影片只有 {total:.2f} 秒，尾巴會停格")
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / "b.mov"
        r = {"path": s["path"], "t0": s["t"], "dur": n / FPS, "exact": True, "total": total, "hlg": hlg, "look": s.get("look"),
             "view": dict(zip(("yaw", "tilt", "hfov"), s["frame"], strict=True)) if s.get("frame") else None}
        if s["kind"] == "phone":
            rd.phone(r, n, t, 1)
        elif final and s["kind"] == "x5":
            print(f"{k}：360 正式輸出，約 2–4 分鐘", flush=True)
            rd.x5(r, n, t, Path(tmp))
        elif final:
            rd.pano(r, n, t)
        else:
            cut360.draft(Path(s["path"]), argparse.Namespace(t0=s["t"], sec=n / FPS, look=s.get("look")), n, t)
        shutil.move(t, out)
    return out


def photo_img(d, s, W, H):
    """照片 → 裁成直式。沒指定 x 時把最大的人放中間"""
    src = d / "照片" / f"{hashlib.sha1(s['path'].encode()).hexdigest()[:12]}.jpg"
    if not src.is_file():
        src.parent.mkdir(exist_ok=True)
        sips(s["path"], src, 2400)
    im = cv2.imread(str(src))
    h, w = im.shape[:2]
    cx = s.get("x")
    if cx is None:
        cx = person_x(im)
    if w / h > W / H:
        cw = round(h * W / H)
        x0 = int(np.clip(cx * w - cw / 2, 0, w - cw))
        im = im[:, x0 : x0 + cw]
    else:
        ch = round(w * H / W)
        y0 = int(np.clip(s.get("y", 0.5) * h - ch / 2, 0, h - ch))
        im = im[y0 : y0 + ch]
    return cv2.resize(im, (W, H), interpolation=cv2.INTER_AREA)


_YOLO = []


def person_x(im):
    if not Path(cm.CFG["yolo"]).expanduser().is_file():
        return 0.5
    if not _YOLO:
        from ultralytics import YOLO

        _YOLO.append(YOLO(cm.yolo()))
    b = _YOLO[0].predict(im, classes=[0], conf=0.4, verbose=False, device="mps")[0].boxes.xyxy.cpu().numpy()
    if not len(b):
        return 0.5
    b = b[np.argmax((b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]))]
    return float((b[0] + b[2]) / 2 / im.shape[1])


def graded(base_mov, s, look, tmp):
    fs = list(cm.raw(base_mov, "fps=4", rd.W, rd.H))
    cube = Path(tmp) / f"{base_mov.stem}.cube"
    grade.save(cube, grade.lut(grade.snow(fs), look, s.get("dusk", False)))
    out = Path(tmp) / f"{base_mov.stem}.mp4"
    rd.ff("-i", base_mov, "-filter_complex", f"[0:v]format=gbrp[g];{grade.chain(cube, look)}", "-map", "[v]", "-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "12", out)
    return out


def zoomed(frames, n, z, W, H, center):
    cx, cy = center
    for i, f in enumerate(frames):
        k = z[0] + (z[1] - z[0]) * i / max(1, n - 1)
        yield f if abs(k - 1) < 1e-3 else cv2.warpAffine(f, cv2.getRotationMatrix2D((cx * W, cy * H), 0, k), (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)


def encoder(p, W, H, final):
    q = ["-preset", "medium", "-crf", "14"] if final else ["-preset", "veryfast", "-crf", "24"]
    return subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0",
                             "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
                             "-c:v", "libx264", *q, "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", "-movflags", "+faststart", str(p)], stdin=subprocess.PIPE)


def label(f, text):
    for col, w in (((0, 0, 0), 5), ((0, 255, 255), 2)):
        cv2.putText(f, text, (12, 40), 0, 1.0, col, w)
    return f


def build(a, final):
    import style  # color-style 的照片調色；路徑由 render 加進來

    _, shots, cuts = plan(a.name)
    d = home(a.name)
    W, H = (rd.W, rd.H) if final else (540, 960)
    look = grade.load(a.look) if final else None
    if final:
        out = Path(cm.CFG["movies"]).expanduser() / f"snow-reels_{a.name}"
        if out.exists():
            raise SystemExit(f"{out} 已存在；Edits 專案會直接讀裡面的檔案，請換名稱")
        out.parent.mkdir(parents=True, exist_ok=True)
    else:
        out = d / "草稿"
        shutil.rmtree(out, ignore_errors=True)
    need = Counter()
    for _, _, n, p, q in cuts:
        need[n] = max(need[n], q - p + TAIL)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        movs = {}
        for k in dict.fromkeys(c[2] for c in cuts):
            s = shots[k]
            if s["kind"] != "photo":
                b = base(d, k, s, need[k], final)
                movs[k] = graded(b, s, look, tmp) if final else b
                print(f"{k} 好了", flush=True)
        full, sheet, total = encoder(tmp / "_joined.mp4", W, H, final), [], 0
        for i in dict.fromkeys(c[0] for c in cuts):
            sec = [c for c in cuts if c[0] == i]
            f_sec = tmp / f"{i:02d}_{sec[0][1]}.mp4"
            e, m, x = encoder(f_sec, W, H, final), 0, None
            for no, (_, _, n, p, q) in ((cuts.index(c) + 1, c) for c in sec):
                s, k = shots[n], q - p
                if s["kind"] == "photo":
                    im = photo_img(d, s, W, H)
                    if final:
                        g = grade.NEUTRAL * (grade.snow([im]) / grade.NEUTRAL) ** 0.4
                        im = style.paint(im, grade.lut(g, look, s.get("dusk", False)), look)
                    src = (im for _ in range(k))
                    z = s.get("zoom", ZOOM)
                else:
                    src = (f for f, _ in zip(cm.raw(movs[n], f"scale={W}:{H}", W, H), range(k), strict=False))
                    z = s.get("zoom", [1, 1])
                got = 0
                for x in zoomed(src, k, z, W, H, s.get("center", [0.5, 0.5])):
                    x = np.ascontiguousarray(x)
                    if not final:
                        x = label(x.copy(), f"#{no} {n}")
                    if got == k // 2:
                        sheet.append(cv2.resize(x, (162, 288), interpolation=cv2.INTER_AREA))
                        cv2.putText(sheet[-1], f"#{no} {p / FPS:.1f}", (4, 282), 0, 0.45, (0, 255, 255), 1)
                    e.stdin.write(x.tobytes())
                    full.stdin.write(x.tobytes())
                    got += 1
                if got != k:
                    raise SystemExit(f"{n} 只有 {got}／{k} 格")
                m += k
            for _ in range(TAIL):
                e.stdin.write(x.tobytes())
            e.stdin.close()
            if e.wait() or rd.count(f_sec) != m + TAIL:
                raise SystemExit(f"{f_sec.name} 輸出失敗")
            total += m
            print(f"{f_sec.name} {m} 格", flush=True)
        full.stdin.close()
        if full.wait() or rd.count(tmp / "_joined.mp4") != total:
            raise SystemExit("整支輸出失敗")
        sheet += [np.zeros_like(sheet[0])] * (-len(sheet) % 10)
        cv2.imwrite(str(tmp / "sheet.jpg"), np.vstack([np.hstack(sheet[i : i + 10]) for i in range(0, len(sheet), 10)]))
        out.mkdir()
        for f in sorted(tmp.glob("*.mp4")) + [tmp / "sheet.jpg"]:
            if f.stem in {m.stem for m in movs.values()}:
                continue
            shutil.copy(f, out / f.name)
    print(f"{out}　{total} 格＝{total / FPS:.2f} 秒（無聲）。打開 sheet.jpg 看每個鏡頭")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    p = s.add_parser("beats")
    p.add_argument("name")
    p.add_argument("--t0", type=float, required=True)
    p.add_argument("--beats", nargs="*")
    p.add_argument("--file")
    p.add_argument("--song", default="")
    p = s.add_parser("photos")
    p.add_argument("name")
    p.add_argument("months", nargs=2)
    p = s.add_parser("show")
    p.add_argument("name")
    p.add_argument("status", nargs="*")
    p = s.add_parser("thumbs")
    p.add_argument("name")
    p.add_argument("--ids", type=int, nargs="*")
    p.add_argument("--status", nargs="*", default=["resort", "nogps"])
    p = s.add_parser("mark")
    p.add_argument("name")
    p.add_argument("words", nargs="+")
    for c in ("check", "sort", "draft"):
        s.add_parser(c).add_argument("name")
    p = s.add_parser("render")
    p.add_argument("name")
    p.add_argument("--look", choices=grade.names(), required=True, help="先讓使用者選")
    a = ap.parse_args()
    f = {"beats": cmd_beats, "photos": cmd_photos, "show": cmd_show, "thumbs": cmd_thumbs, "mark": cmd_mark, "check": cmd_check, "sort": cmd_sort,
         "draft": lambda a: build(a, False), "render": lambda a: build(a, True)}
    f[a.cmd](a)


if __name__ == "__main__":
    main()

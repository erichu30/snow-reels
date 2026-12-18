"""挑片網頁：每段候選前後多留幾秒，使用者自己拉起訖、標想要／不要；360 還能轉方向、調遠近

  page.py build 名稱 --ids 47 86 … | --top 20 | --plan plan.json [--around 5 8] [--notes notes.json] [--anyone]
      產生 <data>/挑片頁/名稱/，可續跑（做好的片段不重做）。X5 一段約 5 分鐘（其他 360 相機約半分鐘），放背景
  page.py serve 名稱 [--lan] [--port 8790]
      在這台 Mac 開啟網頁，選擇自動存成 選擇.json；--lan 讓同一個 Wi-Fi 的手機也能開。Ctrl-C 停止
  page.py picks 名稱 [選擇.json] [--save]
      把網頁存的選擇換成原片秒數和取景，寫成 picks.json 給 pick.py --picks；--save 同時記進片段清單
notes.json：{"47": "後方低角度，滿天白雲"}，編號是候選編號。來源唯讀。
"""
import argparse
import html
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import numpy as np

import common as cm
import pano
import pick

W, H, Z, FPS = 1792, 896, 832, 30000 / 1001
FOV = 140  # 頁面一開始的視角
X264 = ["-c:v", "libx264", "-preset", "slow", "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-movflags", "+faststart"]


def home(name):
    if not re.fullmatch(r"[\w\-]+", name):
        raise SystemExit("名稱只能用文字、數字、底線、減號")
    return cm.data("挑片頁", name)


def span(t0, dur, total, around):
    """候選 → 頁面影片在原片的（起點, 長度）"""
    a = max(0.0, t0 - around[0])
    return a, max(0.0, min(total - 0.2, t0 + dur + around[1]) - a)


def track(r, a, dur, f):
    """追蹤人物，存成每格視線方向；和正式輸出用同一支程式"""
    if not f.exists():
        with tempfile.TemporaryDirectory() as t:
            d, p = Path(t), Path(r["path"])
            (d / "src").mkdir()
            (d / "out").mkdir()
            (d / "src" / p.name).symlink_to(p)
            (d / "edl.py").write_text(f"EDL = [(1, {p.stem.split('_')[-1]!r}, {a:.3f}, {dur:.3f}, 1.0)]\nVIEW = {{}}\n")
            q = subprocess.run([sys.executable, str(cm.HERE / "x5/track.py"), "src", "out", cm.yolo()], cwd=d, env=os.environ | {"PYTHONPATH": str(d)}, capture_output=True, text=True, check=False)
            if q.returncode:
                raise RuntimeError(f"追蹤失敗\n{q.stderr[-1500:]}")
            f.write_bytes((d / "out/01.npz").read_bytes())
    return np.load(f)


def marks(p, a, dur):
    """跳起和大轉彎的時間點"""
    import imu
    import reframe as rf

    t, acc, gyr, *_ = imu.load(p)
    f0 = rf.frame0(p)
    s = (t - f0) / 1e6
    out = [round(x - a, 1) for x, air in cm.jumps(t, acc, f0) if 0 < x - a < dur and air < 1.2]
    g = rf.smooth(np.linalg.norm(gyr, axis=1)[:, None], 600)[:, 0]
    k = (s >= a) & (s <= a + dur)
    sk, gk = s[k][::50], g[k][::50]
    for i in np.argsort(-gk):
        if gk[i] < 1.25 * np.median(g) or len(out) >= 5:
            break
        x = float(sk[i] - a)
        if 0.5 < x < dur - 0.5 and all(abs(x - m) > 2 for m in out):
            out.append(round(x, 1))
    return sorted(out)


def rot(tt, rs, q):
    i = np.clip(np.searchsorted(tt, q) - 1, 0, len(tt) - 2)
    w = ((q - tt[i]) / (tt[i + 1] - tt[i]))[:, None, None]
    u, _, vt = np.linalg.svd(rs[i] * (1 - w) + rs[i + 1] * w)
    return u @ vt


def native(p, k0, n):
    """從第 k0 格起逐格讀，不換格率，影格和時間才對得準"""
    pr = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-hwaccel", "videotoolbox", "-ss", f"{max(0, k0 - 0.5) / FPS:.5f}", "-i", p, "-map", "0:v:0", "-fps_mode", "passthrough", "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    while len(b := pr.stdout.read(Z * 2 * Z * 3)) == Z * 2 * Z * 3:
        yield np.frombuffer(b, np.uint8).reshape(Z, Z * 2, 3)
    if pr.wait():
        raise RuntimeError(f"{p} 讀取失敗")


def x5(r, a, dur, mp4, trk):
    """水平穩定、人物固定在正前方的整顆 360 影片，接縫和成品相同。回傳頁面需要的資料"""
    import reframe as rf
    import seam
    import stitch as sx

    p = r["path"]
    z = track(r, a, dur, trk)
    k0, num = int(np.ceil(a * FPS)), int(dur * FPS)
    ts = k0 / FPS + np.arange(num) / FPS
    d = np.stack([np.interp(ts, z["t"], z["d"][:, m]) for m in range(3)], 1)
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    if not mp4.exists():
        tt, rs, _, _ = rf.orientation(p, step=2)
        R = rot(tt, rs, rf.frame0(p) - rf.OFFSET_US + float(z["off"]) + ts * 1e6)
        lon, lat = np.meshgrid((np.arange(W) + 0.5) / W * 2 * np.pi - np.pi, np.pi / 2 - (np.arange(H) + 0.5) / H * np.pi)
        ray = np.stack([np.cos(lat) * np.sin(lon), -np.sin(lat), np.cos(lat) * np.cos(lon)], -1).reshape(-1, 3).astype(np.float32)
        fs = [x.copy() for _, x in zip(range(num), native(p, k0, num), strict=False)]
        if len(fs) < num - 3:
            raise RuntimeError(f"只有 {len(fs)}/{num} 格")
        tmp = mp4.with_suffix(".tmp.mp4")
        with ThreadPoolExecutor(6) as ex:
            an = list(ex.map(lambda im: sx.analyse(im[:, :Z], im[:, Z:]), fs))
            pp, gg = sx.solve([x[0] for x in an], [x[1] for x in an])
            del an
            path = seam.seam_path(list(ex.map(lambda m: seam.seam_cost(fs[m][:, :Z], fs[m][:, Z:], pp[m], gg[m]), range(len(fs)))))

            def job(m):
                hd, im = d[m, :2] / np.linalg.norm(d[m, :2]), fs[m]
                return seam.sample(im[:, :Z], im[:, Z:], ray, R[m].T @ rf.view_matrix(np.r_[hd, 0.0]), W, H, pp[m], gg[m], path[m]).tobytes()

            enc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "30000/1001", "-i", "pipe:0", "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-crf", "25", "-maxrate", "3200k", "-bufsize", "6400k", "-g", "30", *X264, str(tmp)], stdin=subprocess.PIPE)
            for q in range(0, len(fs), 12):
                for b in ex.map(job, range(q, min(q + 12, len(fs)))):
                    enc.stdin.write(b)
        enc.stdin.close()
        if enc.wait():
            raise RuntimeError("編碼失敗")
        tmp.rename(mp4)
    el = np.rad2deg(np.arcsin(d[:, 2]))
    _, tilt = rf.open_view(FOV, 9, 16, scale=1.0, y=0.6)
    sec = num / FPS
    return {"a": k0 / FPS, "dur": sec, "pitch": round(float(np.rad2deg(tilt)), 1), "el": [round(float(x), 1) for x in np.interp(np.arange(0, sec, 0.1), np.arange(num) / FPS, el)], "marks": marks(p, a, dur)}


def phone(r, a, dur, mp4, w=540):
    """和正式輸出一樣裁成直式、壓低過亮的雪；沒有聲音，原音可能有說話聲"""
    if not mp4.exists():
        size, kbps = f"{w}:{w * 16 // 9}", 2500 * w * w // 540**2
        fit = f"scale={size}:force_original_aspect_ratio=increase"
        vf = f"{fit}:in_color_matrix=bt2020,crop={size},format=gbrp16le,lutrgb=r=val*.86:g=val*.86:b=val*.86,lut3d={cm.HERE / 'x5/hlg.cube'},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" if r["hlg"] else f"{fit}:out_color_matrix=bt709:out_range=tv,crop={size}"
        tmp = mp4.with_suffix(".tmp.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", r["path"], "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-vf", f"fps=30,{vf},setsar=1,sidedata=mode=delete,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv", "-crf", "24", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k", "-g", "15", *X264, str(tmp)], check=True)
        tags = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space,color_transfer,color_primaries", "-of", "csv=p=0", str(tmp)], capture_output=True, text=True, check=True).stdout.strip()
        if tags != "bt709,bt709,bt709":  # 留著 HLG 標記，瀏覽器會再轉一次色，雪變青
            raise RuntimeError(f"色彩標記不對：{tags}")
        tmp.rename(mp4)
    sec = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)], capture_output=True, text=True, check=True).stdout)
    return {"a": a, "dur": sec, "pitch": 0, "el": [], "marks": []}


def poster(mp4, t, kind, jpg):
    crop = "crop=ih*9/16:ih," if cm.is360(kind) else ""
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(mp4), "-frames:v", "1", "-vf", f"{crop}scale=180:320", "-q:v", "5", str(jpg)], check=True)


def entry(r, info, note):
    a = round(info["a"], 3)
    lo = max(0.0, r["t0"] - a)
    return {"id": f"C{r['id']}", "k": "360" if cm.is360(r) else "手機", "y": {"jump": "跳躍", "scenery": "雪景", "theme": "主題"}.get(r["type"], "滑行"), "d": r["day"], "m": note, "me": r["kind"] == "x5" or r["type"] == "scenery" or bool(cm.CFG["outfit"]) and r["me"] >= cm.CFG["outfit"]["me_min"], "a": a, "dur": round(info["dur"], 2), "total": round(r["total"], 1), "in": round(lo, 1), "out": round(min(info["dur"], lo + r["dur"]), 1), "pitch": info["pitch"], "marks": info["marks"], "el": info["el"]}


def rows_of(a):
    if a.plan:
        return [s["cand"] for s in json.loads(Path(a.plan).read_text()) if s["cand"]]
    rows = pick.load(cm.db(), Namespace(lock=dict(enumerate(a.ids or [])), ban=[], only=[], since=a.since, until=a.until, picks=None, anyone=a.anyone))
    if not a.ids:
        return sorted(rows, key=lambda r: -r["score"])[: a.top]
    by = {r["id"]: r for r in rows}
    if miss := [i for i in a.ids if i not in by]:
        raise SystemExit(f"沒有這些候選：{miss}")
    return [by[i] for i in a.ids]


def build(a):
    d, notes = home(a.name), json.loads(Path(a.notes).read_text()) if a.notes else {}
    rows = rows_of(a)
    old = json.loads((d / "來源.json").read_text()) if (d / "來源.json").exists() else {}
    for s in ("v", "t", "trk"):
        (d / s).mkdir(parents=True, exist_ok=True)
    out, src, bad = [], {}, []
    for r in sorted(rows, key=lambda r: (cm.is360(r), r["day"], r["id"])):
        n = f"C{r['id']}"
        t, dur = span(r["t0"], r["dur"], r["total"], a.around)
        mp4, trk = d / "v" / f"{n}.mp4", d / "trk" / f"{n}.npz"
        src[n] = {"path": r["path"], "kind": r["kind"], "day": r["day"], "span": [round(t, 3), round(dur, 3)]}
        if n in old and old[n]["span"] != src[n]["span"]:  # 前後範圍改了就重做
            mp4.unlink(missing_ok=True)
            trk.unlink(missing_ok=True)
        try:
            info = x5(r, t, dur, mp4, trk) if r["kind"] == "x5" else pano.page_video(r, t, dur, mp4, W, H, FPS, X264, FOV) if r["kind"] == "pano" else phone(r, t, dur, mp4)
            e = entry(r, info, notes.get(str(r["id"]), "")) | ({"v": "want"} if a.want else {})
            poster(mp4, (e["in"] + e["out"]) / 2, r["kind"], d / "t" / f"{n}.jpg")
        except Exception as x:  # noqa: BLE001 一段失敗不要拖累整頁
            bad.append(n)
            print(n, "失敗", f"{type(x).__name__}: {x}"[:400], flush=True)
            continue
        out.append(e)
        (d / "來源.json").write_text(json.dumps(old | src, ensure_ascii=False, indent=1))
        print(n, e["k"], f"{e['dur']:.1f}s {mp4.stat().st_size / 2**20:.1f}MB", flush=True)
    (d / "data.json").write_text("[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in out) + "\n]\n")
    for f in ("index.html", "app.js", "psv.js", "psv.css"):
        shutil.copyfile(cm.HERE / "page" / f, d / f)
    f = d / "index.html"
    f.write_text(f.read_text().replace('data-page=""', f'data-page="{html.escape(a.name)}"'))  # 同一個網址換頁時，暫存的選擇才不會混在一起
    fs = [d / "index.html", *(d / f for f in ("app.js", "psv.js", "psv.css", "data.json")), *(d / s / f"{x['id']}{e}" for x in out for s, e in (("v", ".mp4"), ("t", ".jpg")))]
    print(f"{d}：{len(out)} 段、{len(fs)} 個檔案、共 {sum(f.stat().st_size for f in fs) / 2**20:.0f}MB" + (f"；失敗 {bad}" if bad else ""))


def server(d, port=0, key="", host="127.0.0.1"):
    """只送網頁需要的檔案，選擇寫進 選擇.json。有 key 時每個要求都要帶網址裡的密碼"""
    ids = {x["id"] for x in json.loads((d / "data.json").read_text())}
    f, lock = d / "選擇.json", threading.Lock()
    ok = {"index.html", "app.js", "psv.js", "psv.css", "data.json"} | {f"{s}/{i}{e}" for i in ids for s, e in (("v", ".mp4"), ("t", ".jpg"))}
    kinds = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css", ".json": "application/json", ".mp4": "video/mp4", ".jpg": "image/jpeg"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, code, body=b"", kind="application/json", **h):
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", **h}.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            if not key:  # 擋掉別的網站借瀏覽器連進來
                return self.headers.get("Host", "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return "ski" in c and secrets.compare_digest(c["ski"].value, key)

        def do_GET(self):
            u = urlsplit(self.path)
            if key and u.path == "/" and secrets.compare_digest(parse_qs(u.query).get("k", [""])[0].encode(), key.encode()):
                return self.send(302, Location="/", Set_Cookie=f"ski={key}; HttpOnly; SameSite=Lax; Path=/")
            if not self.allowed():
                return self.send(403)
            p = unquote(u.path).lstrip("/") or "index.html"
            if p == "picks":
                with lock:
                    return self.send(200, f.read_bytes() if f.is_file() else b"[]")
            if p not in ok or not (d / p).is_file():
                return self.send(404)
            return self.send(200, (d / p).read_bytes(), kinds[Path(p).suffix])

        def do_PUT(self):
            i, n = self.path.removeprefix("/picks/"), int(self.headers.get("Content-Length") or 0)
            if not self.allowed() or self.headers.get("Content-Type") != "application/json":
                return self.send(403)
            if i not in ids or not 0 < n < 5000:
                return self.send(400)
            try:
                v = json.loads(self.rfile.read(n))
                good = v["id"] == i and v["v"] in ("", "want", "no") and 0 <= float(v["in"]) < float(v["out"])
            except (ValueError, KeyError, TypeError):
                good = False
            if not good:
                return self.send(400)
            with lock:
                old = json.loads(f.read_text()) if f.is_file() else []
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps([x for x in old if x["id"] != i] + [v], ensure_ascii=False, indent=1))
                tmp.replace(f)
            return self.send(200, b"{}")

    class Server(ThreadingHTTPServer):
        request_queue_size = 128  # 預設只有 5，一次載入很多縮圖會被拒絕

    return Server((host, port), H)


def serve(a):
    d = home(a.name)
    if not (d / "data.json").is_file():
        raise SystemExit(f"{d} 還沒做好，先跑 page.py build {a.name}")
    try:
        key = secrets.token_urlsafe(9) if a.lan else ""
        srv = server(d, a.port, key, "0.0.0.0" if a.lan else "127.0.0.1")
    except OSError:
        raise SystemExit(f"連接埠 {a.port} 有人在用，換一個：--port {a.port + 1}") from None
    if a.lan:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:  # 不會真的送出資料，只問系統用哪個位址
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        print(f"手機和電腦都開這個網址（同一個 Wi-Fi）：http://{ip}:{a.port}/?k={key}\n網址含密碼，有網址的人就看得到影片，不要轉傳", flush=True)
    else:
        print(f"http://127.0.0.1:{a.port}/", flush=True)
    print("選好會自動存檔。看完按 Ctrl-C 停止", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("已停止")


def with_defaults(data, docs):
    """從總覽頁帶過來的片段預設就是想要；使用者沒再動過的，也要算進結果"""
    had = {s.get("id") for s in docs}
    return docs + [{"id": x["id"], "v": x["v"], "in": x["in"], "out": x["out"], "yaw": 0, "tilt": x["pitch"], "hfov": FOV} for x in data if x.get("v") and x["id"] not in had]


def convert(data, src, docs):
    """頁面秒數 → 原片秒數"""
    by, out = {x["id"]: x for x in data}, []
    for s in docs:
        x = by.get(s.get("id"))
        if not x or s.get("v") not in ("want", "no"):
            continue
        q = {"id": int(x["id"][1:]), "want": s["v"] == "want", "path": src[x["id"]]["path"], "t0": round(x["a"] + s["in"], 3), "dur": round(s["out"] - s["in"], 3), "open": bool(s.get("open")), "more": [k for k, f in (("前", "before"), ("後", "after")) if s.get(f)]}
        if x["k"] == "360":
            q["view"] = {k: round(float(s[k]), 2) for k in ("yaw", "tilt", "hfov")}
        out.append(q)
    return out


def picks(a):
    d = home(a.name)
    data, src = json.loads((d / "data.json").read_text()), json.loads((d / "來源.json").read_text())
    f = Path(a.docs) if a.docs else d / "選擇.json"
    if not f.is_file() and (a.docs or not any(x.get("v") for x in data)):
        raise SystemExit(f"找不到 {f}；網頁還沒選過，或不是用 page.py serve 開的")
    docs = json.loads(f.read_text()) if f.is_file() else []
    P = convert(data, src, with_defaults(data, [x.get("data", x) for x in docs]))
    (d / "picks.json").write_text(json.dumps(P, ensure_ascii=False, indent=1))
    note = {x["id"]: x for x in data}
    for q in P:
        print(f"#{q['id']:<5d}{'想要' if q['want'] else '不要'} {Path(q['path']).name} {q['t0']:.1f}–{q['t0'] + q['dur']:.1f}s" + (f" 視角 {q['view']}" if "view" in q else "") + (" 當開場" if q["open"] else "") + (f" 想看更{'、'.join(q['more'])}面" if q["more"] else ""))
    print(f"想要 {sum(q['want'] for q in P)}、不要 {sum(not q['want'] for q in P)}、還沒決定 {len(data) - len(P)} → {d / 'picks.json'}")
    if a.save:
        import clips

        c, R = cm.db(), clips.load()
        for q in P:
            x = note[f"C{q['id']}"]
            k = clips.make(R, c, f"#{q['id']}", q["t0"], round(q["t0"] + q["dur"], 2), x["y"], who="風景" if x["y"] == "雪景" else "我", note=x["m"] or "挑片頁", rate="可用" if q["want"] else "不要")
            print(f"#{q['id']}", k["id"] if k else "清單已經有了")
            if k and "view" in q and q["want"]:
                k["frame"] = q["view"]
        clips.save(R)


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = q.add_subparsers(dest="cmd", required=True)
    b = s.add_parser("build")
    b.add_argument("name")
    b.add_argument("--ids", type=int, nargs="*")
    b.add_argument("--top", type=int, default=20)
    b.add_argument("--plan")
    b.add_argument("--since")
    b.add_argument("--until")
    b.add_argument("--around", type=float, nargs=2, default=[5.0, 8.0], metavar=("前", "後"))
    b.add_argument("--notes")
    b.add_argument("--anyone", action="store_true", help="--top 也列認不出是不是本人的手機片段（夜滑常認不出），頁面會標示")
    b.add_argument("--want", action="store_true", help="全部預設成想要；從總覽頁（overview.py）挑過來時用")
    p = s.add_parser("picks")
    p.add_argument("name")
    p.add_argument("docs", nargs="?", help="預設讀 page.py serve 存的 選擇.json")
    p.add_argument("--save", action="store_true")
    p = s.add_parser("serve")
    p.add_argument("name")
    p.add_argument("--port", type=int, default=8790)
    p.add_argument("--lan", action="store_true")
    a = q.parse_args()
    {"build": build, "picks": picks, "serve": serve}[a.cmd](a)


if __name__ == "__main__":
    main()

"""總覽頁：列出全部候選片段，照規則預先勾好要／不要，使用者只改勾錯的

  overview.py build 名稱 [--since 2025-12-01] [--until 2026-04-30] [--want 30] [--max360 10] [--limit N] [--jobs 3]
      每段做一支幾秒的小影片 → <data>/挑片頁/名稱/。可續跑，重做不會蓋掉使用者改過的選擇
  overview.py serve 名稱 [--lan] [--port 8790]
      在這台 Mac 開啟網頁，選擇自動存檔；--lan 讓同一個 Wi-Fi 的手機也能開
  overview.py picks 名稱
      讀結果（預設＋使用者改的），印出下一步：把要的片段做成可以調起訖和 360 視角的挑片頁
360 用快速拼接，手上有接縫是正常的，成品會另外處理。來源唯讀，畫面不傳出去。
"""
import argparse
import html
import json
import shutil
import subprocess
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import clips
import common as cm
import page
import pick

W, H, FPS = 360, 640, 20


def history(r, K):
    """片段清單裡和這段重疊的紀錄；轉開拍風景的紀錄評的是別的角度，不算"""
    return [k for k in K if k["path"] == r["path"] and not k.get("look") and k["t0"] < r["t0"] + r["dur"] and r["t0"] < k["t1"]]


def decide(rows, K, see, want=30, max360=10):
    """{編號: (want／no, 不要的原因)}。see：編號 → 畫面像不像滑雪（vis.judge）"""
    me = (cm.CFG["outfit"] or {}).get("me_min", 0)
    out, best, used, n360 = {}, {}, 0, 0
    for r in rows:
        old = history(r, K)
        bad = next((k for k in old if k["rate"] == "不要"), None)
        if bad:
            why = "之前標過不要" + (f"：{bad['note']}" if bad["note"] else "")
        elif any(k["who"] == "朋友" for k in old):
            why = "之前認出是朋友"
        elif r["fall"]:
            why = "疑似跌倒"
        elif see.get(r["id"]) == "no":
            why = "畫面不像滑雪"
        elif r["kind"] == "phone" and r["type"] == "ride" and r["me"] < me and not any(k["who"] == "我" for k in old):
            why = "衣服顏色不像你"
        else:
            why = ""
        out[r["id"]] = ("no" if why else "want", why)
    ok = sorted((r for r in rows if not out[r["id"]][1]), key=lambda r: (-r["score"], r["id"]))
    for r in ok:
        x5 = cm.is360(r)
        if best.setdefault(r["path"], r["id"]) != r["id"]:
            why = "同一支影片有分數更高的一段"
        elif used >= want:
            why = "分數排在後面"
        elif x5 and n360 >= max360:
            why = f"360 已經有 {max360} 段"
        else:
            used, n360 = used + 1, n360 + x5
            continue
        out[r["id"]] = ("no", why)
    return out


def final(data, docs):
    """預設＋使用者改的 → {編號: want／no}"""
    v = {x["id"]: x["v"] for x in data}
    v |= {s["id"]: s["v"] for s in docs if s["id"] in v and s["v"] in ("want", "no")}
    return {int(i[1:]): x for i, x in v.items()}


def load(a):
    rows = [dict(r) for r in cm.db().execute("select c.*, f.hlg, f.dur as total from cands c join files f using(path) where f.status='ok' and c.type!='theme' order by c.id")]
    rows = [r for r in rows if not cm.excluded(r["path"])]
    if (a.since or a.until) and (n := sum(not r["day"] for r in rows)):
        print(f"注意：{n} 段沒有拍攝日期，限定日期時不會列出來")
        rows = [r for r in rows if r["day"]]
    return pick.score([r for r in rows if (not a.since or r["day"] >= a.since) and (not a.until or r["day"] <= a.until)])


def small360(r, mp4):
    tmp = mp4.with_suffix(".tmp.mp4")
    e = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0", "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-crf", "27", *page.X264, str(tmp)], stdin=subprocess.PIPE)
    n = 0
    for f in cm.frames360(r["path"], FPS, r["t0"], r["dur"], W, H, smooth_s=0.7, person=r["h"]):
        e.stdin.write(f.tobytes())
        n += 1
    e.stdin.close()
    if e.wait() or n < FPS:
        raise RuntimeError(f"只讀到 {n} 格")
    tmp.rename(mp4)
    return n / FPS


def look(mp4, sec):
    """小影片的三格 → 像不像滑雪；只在這台 Mac 上看"""
    import cv2

    import vis

    cap, s = cv2.VideoCapture(str(mp4)), []
    for q in (1 / 6, 1 / 2, 5 / 6):
        cap.set(cv2.CAP_PROP_POS_MSEC, sec * q * 1000)
        ok, v = cap.read()
        if ok:
            s.append(vis.score(vis.labels(v)))
    cap.release()
    return vis.judge(s)


def make(r, d):
    """一段小影片＋縮圖 → (編號, 資料或錯誤訊息)"""
    n = f"C{r['id']}"
    mp4 = d / "v" / f"{n}.mp4"
    try:
        sec = small360(r, mp4) if cm.is360(r) else page.phone(r, r["t0"], r["dur"], mp4, W)["dur"]
        page.poster(mp4, sec / 2, "", d / "t" / f"{n}.jpg")
        return r["id"], {"dur": round(sec, 2), "see": "ski" if cm.is360(r) else look(mp4, sec)}
    except Exception as x:  # noqa: BLE001 一段失敗不要拖累整頁
        mp4.unlink(missing_ok=True)
        return r["id"], f"{type(x).__name__}: {x}"[:300]


def write(d, rows, done, K, want, max360):
    """已做好的片段 → 頁面資料。分數高的在前，日期讓頁面自己排"""
    rows = sorted((r for r in rows if r["id"] in done), key=lambda r: (-r["score"], r["id"]))
    V = decide(rows, K, {i: x["see"] for i, x in done.items()}, want, max360)
    out = [{"id": f"C{r['id']}", "k": "360" if cm.is360(r) else "手機", "y": {"jump": "跳躍", "scenery": "雪景"}.get(r["type"], "滑行"), "d": r["day"], "dur": done[r["id"]]["dur"], "v": V[r["id"]][0], "why": V[r["id"]][1]} for r in rows]
    tmp = d / "data.tmp"
    tmp.write_text("[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in out) + "\n]\n")
    tmp.replace(d / "data.json")
    src = {f"C{r['id']}": {"path": r["path"], "span": [r["t0"], r["dur"]], **done[r["id"]]} for r in rows}
    tmp.write_text(json.dumps(src, ensure_ascii=False, indent=1))
    tmp.replace(d / "來源.json")
    return out


def build(a):
    d, K, rows = page.home(a.name), clips.load(), load(a)
    if (d / "trk").exists():
        raise SystemExit(f"{a.name} 是挑片頁的名稱，總覽頁請換一個")
    if not rows:
        raise SystemExit("這段日期沒有候選片段；先跑 scan.py list、check、run")
    roots = {Path(p).expanduser() for k in ("phone_roots", "360_roots") for p in cm.CFG[k]}
    if miss := [str(p) for p in roots if not p.is_dir()]:
        raise SystemExit(f"找不到 {'、'.join(miss)}（外接硬碟或 NAS 沒連上？）")
    old = json.loads((d / "來源.json").read_text()) if (d / "來源.json").exists() else {}
    for s in ("v", "t"):
        (d / s).mkdir(parents=True, exist_ok=True)
    done = {r["id"]: {k: q[k] for k in ("dur", "see")} for r in rows if (q := old.get(f"C{r['id']}")) and q["span"] == [r["t0"], r["dur"]] and (d / "v" / f"C{r['id']}.mp4").exists()}
    first = decide(rows, K, {}, a.want, a.max360)  # 建議要的先做，沒跑完也能先看
    todo = sorted((r for r in rows if r["id"] not in done), key=lambda r: (first[r["id"]][0] != "want", -r["score"]))[: a.limit]
    need, free = len(todo) * 0.4 / 1024 + 5, shutil.disk_usage(d).free / 2**30
    if free < need:
        raise SystemExit(f"空間不夠：還剩 {free:.0f}GB，至少要 {need:.0f}GB")
    for a0, b in (("overview.html", "index.html"), ("overview.js", "app.js")):
        shutil.copyfile(cm.HERE / "page" / a0, d / b)
    f = d / "index.html"
    f.write_text(f.read_text().replace('data-page=""', f'data-page="{html.escape(a.name)}"'))
    print(f"全部 {len(rows)} 段，這次要做 {len(todo)} 段", flush=True)
    bad, out = [], write(d, rows, done, K, a.want, a.max360)
    with ProcessPoolExecutor(a.jobs) as ex:
        for i, q in enumerate(as_completed([ex.submit(make, r, d) for r in todo]), 1):
            n, x = q.result()
            if isinstance(x, str):
                bad.append(n)
                print(f"#{n} 失敗 {x}", flush=True)
            else:
                done[n] = x
            if i % 25 == 0 or i == len(todo):
                out = write(d, rows, done, K, a.want, a.max360)
                print(f"{i}/{len(todo)}", flush=True)
    mb = sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) / 2**20
    print(f"{d}：{len(out)} 段、{mb:.0f}MB，建議要 {sum(x['v'] == 'want' for x in out)} 段" + (f"；失敗 {len(bad)} 段（再跑一次會重試）" if bad else ""))
    for w, n in Counter(x["why"].split("：")[0] for x in out if x["why"]).most_common():
        print(f"  不要 {n} 段：{w}")


def picks(a):
    d = page.home(a.name)
    if not (d / "data.json").is_file():
        raise SystemExit(f"{d} 還沒做好，先跑 overview.py build {a.name}")
    data, f = json.loads((d / "data.json").read_text()), d / "選擇.json"
    docs = json.loads(f.read_text()) if f.is_file() else []
    v, base = final(data, docs), final(data, [])
    ids = [int(x["id"][1:]) for x in data if v[int(x["id"][1:])] == "want"]
    n = sum(x["k"] == "360" for x in data if int(x["id"][1:]) in ids)
    print(f"要 {len(ids)} 段（360 {n} 段），使用者加回 {sum(v[i] == 'want' != base[i] for i in v)} 段、拿掉 {sum(v[i] == 'no' != base[i] for i in v)} 段")
    if ids:
        per = 5 if cm.CFG["cam360"] == "x5" else 0.5  # X5 要拼接；其他相機的全景影片只要找人
        print(f"下一步（360 約 {max(1, round(n * per))} 分鐘）：page.py build {a.name}_細修 --want --ids {' '.join(map(str, ids))}")


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = q.add_subparsers(dest="cmd", required=True)
    b = s.add_parser("build")
    b.add_argument("name")
    b.add_argument("--since")
    b.add_argument("--until")
    b.add_argument("--want", type=int, default=30, help="預先勾要的段數上限")
    b.add_argument("--max360", type=int, default=10, help="其中 360 的上限；之後 X5 一段要做 5 分鐘")
    b.add_argument("--limit", type=int, help="這次最多做幾段，試跑用")
    b.add_argument("--jobs", type=int, default=3)
    p = s.add_parser("serve")
    p.add_argument("name")
    p.add_argument("--port", type=int, default=8790)
    p.add_argument("--lan", action="store_true")
    s.add_parser("picks").add_argument("name")
    a = q.parse_args()
    {"build": build, "serve": page.serve, "picks": picks}[a.cmd](a)


if __name__ == "__main__":
    main()

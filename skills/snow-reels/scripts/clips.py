"""看過的片段清單：看過就記一次，之後用關鍵字直接找，不必重看

  clips.py find 夜晚 邊坡 [--all]          每個詞都要符合；預設不列「不要」，--all 連不要的也列
  clips.py add 檔名或#候選 起 迄 "標籤 標籤" [--who 我|朋友|風景] [--note 說明] [--rate 推薦|可用|不要]
  clips.py rate K012 推薦|可用|不要 [--note 原因]
  clips.py used v5 K012 K013 …              記下哪支成片用過
  clips.py tags                             列出所有標籤和數量
  clips.py page                             補縮圖、重做瀏覽頁（電腦版和單一檔案的手機版）
"""
import argparse
import base64
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

import common as cm

SAME = [  # 同義詞：找其中一個等於找整組
    {"夜晚", "晚上", "夜間", "夜滑", "夜景", "night"}, {"邊坡", "側坡", "側壁", "滑上邊坡", "bank"}, {"纜車", "纜椅", "吊椅", "lift", "gondola"},
    {"跳台", "跳躍", "跳", "飛", "jump"}, {"低角度", "貼雪面", "low"}, {"煙火", "花火"}, {"食物", "吃的", "餐"}, {"開闊", "遠山", "大景"},
    {"藍天", "晴天"}, {"陰天", "灰"}, {"下雪", "飄雪", "落雪", "雪天"}, {"粉雪", "powder"}, {"天燈", "燈籠", "lantern"}, {"雪景", "雪地"}, {"彩色燈光", "霓虹", "七彩"}, {"結尾", "收尾", "ending"}, {"切彎", "轉彎", "刻滑", "carving"}, {"我", "本人", *(x.lower() for x in cm.CFG["names"])}]
RATE = ("推薦", "可用", "不要")


def home():
    return cm.data("片段清單")


def load():
    f = home() / "片段.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []


def save(R):
    home().mkdir(parents=True, exist_ok=True)
    tmp = home() / "片段.tmp"
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in R))
    tmp.rename(home() / "片段.jsonl")


def source(c, name):
    """檔名或 #候選 → 完整路徑、種類、日期"""
    if name.startswith("#"):
        r = c.execute("select f.path, f.kind, f.day from cands k join files f on f.path=k.path where k.id=?", (int(name[1:]),)).fetchall()
    else:
        r = c.execute("select path, kind, day from files where path like ? and status!='dup'", ("%/" + name,)).fetchall()
    if len(r) != 1:
        raise SystemExit(f"{name}：找到 {len(r)} 個檔案，請用 #候選編號" + "".join(f"\n  {x['path']}" for x in r[:5]))
    if cm.excluded(r[0]["path"]):
        raise SystemExit(f"{name}：在排除清單裡")
    return dict(r[0])


def make(R, c, name, t0, t1, tags, who="我", note="", rate="可用", look=None):
    if rate not in RATE or not 0 <= t0 < t1:
        raise SystemExit(f"{name} {t0}-{t1}：時間或評價不對")
    s = source(c, name)
    if any(r["path"] == s["path"] and abs(r["t0"] - t0) < 0.3 and r.get("look") == look for r in R):
        return None
    n = max((int(r["id"][1:]) for r in R), default=0) + 1
    r = {"id": f"K{n:03d}", "path": s["path"], "kind": "360" if cm.is360(s["kind"]) else "手機", "day": s["day"], "t0": t0, "t1": t1, "who": who, "tags": tags.split(), "note": note, "rate": rate, "used": [], **({"look": look} if look else {})}
    R.append(r)
    return r


def text(r):
    return " ".join([r["id"], Path(r["path"]).name, r["day"], r["kind"], r["who"], r["rate"], r["note"], *r["tags"], *(f"用過{u}" for u in r["used"])]).lower()


def match(r, words):
    t, tags = text(r), {x.lower() for x in [*r["tags"], r["who"]]}
    for w in (x.lower() for x in words):
        g = next((s for s in SAME if w in s), None)
        if not (g & tags if g else w in t):
            return False
    return True


def find(R, words, every=False):
    return sorted((r for r in R if (every or r["rate"] != "不要") and match(r, words)), key=lambda r: (RATE.index(r["rate"]), r["day"], r["t0"]))


def show(r):
    u = f"  已用於 {'、'.join(r['used'])}" if r["used"] else ""
    return f"{r['id']} {r['rate']} {r['day']} {r['kind']} {r['who']} {Path(r['path']).name} {r['t0']:g}–{r['t1']:g}s [{' '.join(r['tags'])}] {r['note']}{u}"


def frames(r, fps, dur, w, h):
    """清單的一段 → 影格；預覽和縮圖共用"""
    if r["kind"] == "手機":
        return cm.phone_frames(r["path"], fps, r["t0"], dur, w, h)
    look = r.get("look")
    return cm.frames360(r["path"], fps, r["t0"], dur, w, h, smooth_s=1.5 if look else 0.7, person=0.35, look=look)


def thumb(r):
    """頭、中、尾三格"""
    out = home() / "t" / f"{r['id']}.jpg"
    if out.exists():
        return None
    try:
        d = r["t1"] - r["t0"]
        v = list(frames(r, 5 / d, d, 270, 480))
        if not v:
            return f"{r['id']} 沒有畫面"
        cv2.imwrite(str(out), np.hstack([cv2.resize(x, (135, 240), interpolation=cv2.INTER_AREA) for x in (v[0], v[len(v) // 2], v[-1])]), [cv2.IMWRITE_JPEG_QUALITY, 78])
    except Exception as e:  # noqa: BLE001 一段壞掉不影響其他
        return f"{r['id']} {type(e).__name__}: {e}"
    return None


def page(R):
    (home() / "t").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        bad = [e for e in ex.map(thumb, R) if e]
    n = Counter(t for r in R for t in r["tags"])
    D = [{**{k: r[k] for k in ("id", "kind", "day", "t0", "t1", "who", "tags", "note", "rate", "used")}, "file": Path(r["path"]).name, "s": text(r)} for r in find(R, [], True)]
    js = json.dumps({"rows": D, "tags": [t for t, _ in n.most_common(28)], "same": [sorted(s) for s in SAME]}, ensure_ascii=False).replace("<", "\\u003c")
    h = (cm.HERE / "clips.html").read_text().replace("__DATA__", js)
    (home() / "index.html").write_text(h.replace("__IMG__", "null"))
    img = {p.stem: "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode() for r in R if (p := home() / "t" / f"{r['id']}.jpg").exists()}
    (home() / "片段清單_手機版.html").write_text(h.replace("__IMG__", json.dumps(img)))
    return bad


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p = q.add_subparsers(dest="cmd", required=True)
    a = p.add_parser("find")
    a.add_argument("words", nargs="+")
    a.add_argument("--all", action="store_true")
    a = p.add_parser("add")
    a.add_argument("name")
    a.add_argument("t0", type=float)
    a.add_argument("t1", type=float)
    a.add_argument("tags")
    a.add_argument("--who", default="我", choices=["我", "朋友", "風景"])
    a.add_argument("--note", default="")
    a.add_argument("--rate", default="可用", choices=RATE)
    a.add_argument("--look", type=float, nargs=2, metavar=("方位", "仰角"), help="360 鏡頭轉開拍風景；0 14 是滑行者的正對面")
    a = p.add_parser("rate")
    a.add_argument("id")
    a.add_argument("rate", choices=RATE)
    a.add_argument("--note")
    a = p.add_parser("used")
    a.add_argument("reel")
    a.add_argument("ids", nargs="+")
    p.add_parser("tags")
    p.add_parser("page")
    a = q.parse_args()
    R = load()
    by = {r["id"]: r for r in R}
    if a.cmd == "find":
        L = find(R, a.words, a.all)
        print("\n".join(show(r) for r in L) or "清單裡沒有；要找沒看過的素材才需要重新抽格")
    elif a.cmd == "add":
        r = make(R, cm.db(), a.name, a.t0, a.t1, a.tags, a.who, a.note, a.rate, a.look)
        save(R)
        print(show(r) if r else "已經記過了")
    elif a.cmd in ("rate", "used"):
        ids = [a.id] if a.cmd == "rate" else a.ids
        if miss := [i for i in ids if i not in by]:
            raise SystemExit(f"沒有這個編號：{miss}")
        for i in ids:
            if a.cmd == "rate":
                by[i]["rate"], by[i]["note"] = a.rate, a.note or by[i]["note"]
            elif a.reel not in by[i]["used"]:
                by[i]["used"].append(a.reel)
            print(show(by[i]))
        save(R)
    elif a.cmd == "tags":
        print("、".join(f"{t}({n})" for t, n in Counter(t for r in R for t in r["tags"]).most_common()))
    else:
        bad = page(R)
        print(f"{len(R)} 段 → {home() / 'index.html'}")
        if bad:
            sys.exit("縮圖失敗：\n" + "\n".join(bad))


if __name__ == "__main__":
    main()

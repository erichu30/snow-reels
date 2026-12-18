"""照主題挑：交給另外的語意分析工具（本機 CLIP）用的兩頭

  theme.py media --since 2025-12-01 --until 2026-04-30 [--photos] --out todo.json
      列出要分析的影片（含還沒判斷、雪場以外的）和照片；重複檔、原況照片的短片、太短的、App 匯出的、
      使用者說「不要」的、設定排除的都不列。只讀資料庫和拍攝資訊，不打開畫面
  theme.py add hits.json [--name 名稱]
      把語意分析挑中的時刻寫成候選（type=theme），印出做挑片頁的指令；片段清單標「不要」的時間不加
theme 候選只在被指定時出現（page.py --ids、picks），總覽頁和自動排版不會列。來源唯讀。
"""
import argparse
import json
import re
from pathlib import Path

import clips
import common as cm
import rules
import scan

NO = ("skip", "dup", "live", "short", "export")
PHOTO = (".heic", ".jpg", ".jpeg", ".png")


def videos(c, since, until):
    q = f"select path, kind, day, ts, lat, lon, dur, size from files where day between ? and ? and status not in ({','.join('?' * len(NO))}) order by day, path"
    out = []
    for r in c.execute(q, (since, until, *NO)).fetchall():
        if cm.excluded(r["path"]) or not rules.in_scope(c, r):
            continue
        out.append({"path": r["path"], "kind": r["kind"], "day": r["day"], "dur": r["dur"], "size": r["size"]})
    return out


def months(since, until):
    y, m = int(since[:4]), int(since[5:7])
    while f"{y}-{m:02d}" <= until[:7]:
        yield f"{y}", f"{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def photos(c, roots, since, until):
    """照片只看 年/月 資料夾；同大小、同拍攝時間的當成同一張"""
    fs = [f for r in roots for y, m in months(since, until) if (r / y / m).is_dir()
          for f in sorted((r / y / m).rglob("*")) if f.suffix.lower() in PHOTO and not f.name.startswith("._") and f.is_file()]
    fs = [f for f in fs if not cm.excluded(f)]
    skips, out, seen = rules.all_rules(c, "skip"), [], set()
    for i in range(0, len(fs), 500):
        info = {r["SourceFile"]: r for r in scan.meta([str(f) for f in fs[i : i + 500]])}
        for f in fs[i : i + 500]:
            r = info.get(str(f), {})
            day, ts = scan.day_of(r), scan.ts_of(r)
            if not day or not since <= day <= until:
                continue
            lat, lon = r.get("GPSLatitude"), r.get("GPSLongitude")
            gps = isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and bool(lat or lon)
            x = {"path": str(f), "day": day, "ts": ts, "lat": lat if gps else None, "lon": lon if gps else None}
            if any(rules.match(k, x) for k in skips) or not rules.in_scope(c, x):
                continue
            key = (f.stat().st_size, str(r.get("DateTimeOriginal") or r.get("CreationDate") or f.name))
            if key in seen:
                continue
            seen.add(key)
            out.append({"path": str(f), "kind": "photo", "day": day, "dur": 0, "size": key[0]})
    return out


def hlg_of(p):
    return scan.probe(p)[1]


def add(c, hits, bad):
    """hits：[{path, t, score}]；bad：片段清單標「不要」的 [{path, t0, t1}]。回傳候選編號（同一刻不重複加）"""
    ids = []
    for h in hits:
        f = c.execute("select * from files where path=?", (h["path"],)).fetchone()
        if not f or f["status"] == "skip":
            continue
        if any(b["path"] == h["path"] and b["t0"] <= h["t"] <= b["t1"] for b in bad):
            continue
        t0 = round(max(0.0, min(h["t"] - cm.WIN / 2, (f["dur"] or 0) - cm.WIN)), 2)
        if f["status"] != "ok" and f["kind"] == "phone":
            c.execute("update files set hlg=? where path=?", (hlg_of(h["path"]), h["path"]))
        c.execute(
            "insert or ignore into cands(path,kind,type,day,t0,dur,h,me,sharp,steady,action,air,air_t,fall,snow,board) values(?,?,'theme',?,?,?,0.3,1,0,0,0,0,0,0,1,0)",
            (h["path"], f["kind"], f["day"], t0, cm.WIN),
        )
        ids.append(c.execute("select id from cands where path=? and t0=?", (h["path"], t0)).fetchone()[0])
    c.commit()
    return list(dict.fromkeys(ids))


def cmd_media(a):
    c = cm.db()
    scan.use_rules(c)
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", a.since) or not re.fullmatch(r"20\d\d-\d\d-\d\d", a.until):
        raise SystemExit("日期寫成 2025-12-01")
    vs = videos(c, a.since, a.until)
    ps = photos(c, [Path(p).expanduser() for p in cm.CFG.get("photo_roots") or cm.CFG["phone_roots"]], a.since, a.until) if a.photos else []
    for m in months(a.since, a.until):
        if not any(v["day"].startswith("-".join(m)) for v in vs if v["kind"] == "phone"):
            print(f"注意：{'-'.join(m)} 沒有手機影片；素材有的話先跑 scan.py list")
    Path(a.out).write_text(json.dumps(vs + ps, ensure_ascii=False))
    n = {k: sum(x["kind"] == k for x in vs + ps) for k in ("phone", "x5", "pano", "photo")}
    print(f"手機影片 {n['phone']} 支、360 {n['x5'] + n['pano']} 支、照片 {n['photo']} 張 → {a.out}")


def cmd_add(a):
    h = json.loads(Path(a.hits).read_text())
    c = cm.db()
    bad = [{"path": r["path"], "t0": r["t0"], "t1": r["t1"]} for r in clips.load() if r["rate"] == "不要"]
    ids = add(c, h.get("videos", []), bad)
    print(f"候選 {len(ids)} 段（描述：{'；'.join(h.get('prompts', []))}）")
    if ids:
        print(f"做挑片頁：page.py build {a.name} --ids {' '.join(map(str, ids))}")
    if h.get("photos"):
        print(f"照片 {len(h['photos'])} 張（挑片頁不放照片，快閃版可以用）：")
        for p in h["photos"]:
            print(" ", p["path"], f"{p['score']:.3f}")


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = q.add_subparsers(dest="cmd", required=True)
    m = s.add_parser("media")
    m.add_argument("--since", required=True)
    m.add_argument("--until", required=True)
    m.add_argument("--photos", action="store_true")
    m.add_argument("--out", required=True)
    d = s.add_parser("add")
    d.add_argument("hits")
    d.add_argument("--name", default="照主題")
    a = q.parse_args()
    {"media": cmd_media, "add": cmd_add}[a.cmd](a)


if __name__ == "__main__":
    main()

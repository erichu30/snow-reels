"""掃描前使用者給的指定／排除規則，存在資料庫的 rules 表（個人資料，不進公開版）

  skip  不要：永遠不打開，已掃描過的也拿掉候選
  only  只看：範圍外的這次不判斷、不掃描，狀態不變（之後取消就能補掃）
  must  一定要用：不經電腦判斷，先變成 must，使用者看過清單、approve must 之後才掃
條件（可組合，全部符合才算）：日期或日期範圍、時段、資料夾、檔名、地點（雪場名稱、elsewhere、nogps）。
「不要」永遠優先；只用拍攝資訊比對，不打開畫面。
"""
import re
from collections import Counter
from pathlib import Path

import common as cm

KINDS = {"skip": "不要", "only": "只看", "must": "一定要用"}
PLACES = {"elsewhere": "雪場以外", "nogps": "沒有 GPS"}
PULL = ("resort", "nogps", "unsure", "notski", "elsewhere")  # must 能拉回來的狀態；dup、short、live、已掃描的不動
DAY = r"20\d\d-[01]\d-[0-3]\d"
HM = r"[0-2]\d:[0-5]\d"


def ensure(c):
    c.execute("create table if not exists rules(id integer primary key, kind text, day0 text, day1 text, t0 text, t1 text, dir text, name text, place text, note text)")


def add(c, kind, day=None, time=None, dir=None, name=None, place=None, note=""):  # dir 是使用者看得懂的條件名
    """新增一條規則，回傳編號；格式不對或沒有條件就 SystemExit"""
    ensure(c)
    if kind not in KINDS:
        raise SystemExit(f"規則種類只能是 {'、'.join(f'{k}（{v}）' for k, v in KINDS.items())}")
    if not any([day, time, dir, name, place]):
        raise SystemExit("至少要給一個條件：--day、--time、--dir、--name、--place")
    d0 = d1 = t0 = t1 = None
    if day:
        m = re.fullmatch(rf"({DAY})(?:\.\.({DAY}))?", day)
        if not m:
            raise SystemExit("日期寫成 2026-02-16，範圍寫成 2026-02-01..2026-02-20")
        d0, d1 = m[1], m[2] or m[1]
        if d0 > d1:
            raise SystemExit("日期範圍前面要比後面早")
    if time:
        m = re.fullmatch(rf"({HM})-({HM})", time)
        if not m:
            raise SystemExit("時段寫成 18:00-23:59（24 小時制）；跨午夜寫 22:00-02:00")
        t0, t1 = m[1], m[2]
    if place and place not in PLACES and place not in {a["name"] for a in cm.CFG["areas"]}:
        names = "、".join([a["name"] for a in cm.CFG["areas"]] + list(PLACES))
        raise SystemExit(f"地點要是設定過的雪場名稱或 elsewhere、nogps：{names}")
    cur = c.execute("insert into rules(kind,day0,day1,t0,t1,dir,name,place,note) values(?,?,?,?,?,?,?,?,?)", (kind, d0, d1, t0, t1, dir, name, place, note))
    c.commit()
    return cur.lastrowid


def all_rules(c, kind=None):
    ensure(c)
    q = "select * from rules" + (" where kind=?" if kind else "") + " order by id"
    return c.execute(q, (kind,) if kind else ()).fetchall()


def get(c, i):
    ensure(c)
    return c.execute("select * from rules where id=?", (i,)).fetchone()


def remove(c, ids):
    ensure(c)
    n = sum(c.execute("delete from rules where id=?", (int(i),)).rowcount for i in ids)
    c.commit()
    return n


def describe(r):
    s = []
    if r["day0"]:
        s.append(r["day0"] if r["day0"] == r["day1"] else f"{r['day0']} 到 {r['day1']}")
    if r["t0"]:
        s.append(f"{r['t0']}-{r['t1']}")
    if r["dir"]:
        s.append(f"資料夾含「{r['dir']}」")
    if r["name"]:
        s.append(f"檔名含「{r['name']}」")
    if r["place"]:
        s.append(PLACES.get(r["place"], r["place"]))
    return "、".join(s) + (f"（{r['note']}）" if r["note"] else "")


def match(r, f):
    """f 要有 path、day、ts、lat、lon。缺資料的條件一律不算符合，避免誤排除或誤加入"""
    if r["day0"] and not (f["day"] and r["day0"] <= f["day"] <= r["day1"]):
        return False
    if r["t0"]:
        t = (f["ts"] or "")[:5]
        if not t:
            return False
        inside = r["t0"] <= t <= r["t1"] if r["t0"] <= r["t1"] else (t >= r["t0"] or t <= r["t1"])
        if not inside:
            return False
    p = Path(f["path"])
    if r["dir"] and r["dir"].lower() not in str(p.parent).lower():
        return False
    if r["name"] and r["name"].lower() not in p.name.lower():
        return False
    if r["place"]:
        gps = f["lat"] is not None and f["lon"] is not None
        here = cm.area(f["lat"], f["lon"]) if gps else None
        want = {"nogps": not gps, "elsewhere": gps and here is None}.get(r["place"], here == r["place"])
        if not want:
            return False
    return True


def needs_ts(c):
    return any(r["t0"] for r in all_rules(c))


def apply(c):
    """套用 skip 和 must，回傳各改了幾支。只改資料庫，不打開任何檔案"""
    skips, musts = all_rules(c, "skip"), all_rules(c, "must")
    n = Counter()
    if not skips and not musts:
        return n
    for f in c.execute("select path, day, ts, lat, lon, status from files where status!='skip'").fetchall():
        if any(match(r, f) for r in skips):
            c.execute("delete from cands where path=?", (f["path"],))
            c.execute("update files set status='skip' where path=?", (f["path"],))
            n["skip"] += 1
        elif f["status"] in PULL and any(match(r, f) for r in musts):
            c.execute("update files set status='must' where path=?", (f["path"],))
            n["must"] += 1
    c.commit()
    return n


def in_scope(c, f):
    only = all_rules(c, "only")
    return not only or any(match(r, f) for r in only)


def scope_text(c):
    only = all_rules(c, "only")
    return "目前只看：" + "；".join(describe(r) for r in only) + "（範圍外的這次不判斷、不掃描，scan.py rule rm 編號 取消）" if only else ""

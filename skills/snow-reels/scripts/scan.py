"""素材清單與掃描（來源唯讀）。先看拍攝地點，再由電腦判斷畫面是不是滑雪或雪景，不分白天晚上。

  scan.py list 2025-12 2026-04     只讀 metadata，依拍攝地點分類，不打開畫面
  scan.py show [狀態]               列出檔案（resort / nogps / unsure / notski / elsewhere / skip …）
  scan.py check [--limit N]         雪場拍的和沒有地點的：每支抽 3 格由電腦判斷，像滑雪或雪景的才允許掃描
  scan.py approve 編號…             手動允許掃描（check 判成 unsure／notski 但使用者說要用的）
  scan.py skip 編號…                永遠不打開
  scan.py seed 檔案.json            把已人工確認過的清單直接設為 approved
  scan.py rule add skip|only|must [--day 2026-02-16 | 2026-02-01..2026-02-20] [--time 18:00-23:59] [--dir 資料夾] [--name 檔名] [--place 雪場|elsewhere|nogps] [--note 說明]
                                    掃描前使用者說的「不要／只看／一定要用」；rule list 列出、rule rm 編號 刪除
  scan.py approve must              使用者看過「一定要用」的清單後，才允許掃描
  scan.py 360 [資料夾…]             登記 360 影片（只限設定的滑雪資料夾）：X5 登記低畫質檔 LRV，其他相機登記 App 匯出的全景影片
  scan.py run [--limit N]           掃描 approved 的檔案，可中斷續跑
"""
import argparse
import json
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import common as cm
import rules
import vis

VIDEO = (".mov", ".mp4", ".m4v")
_M = None


def model():
    global _M
    if _M is None:
        from ultralytics import YOLO

        _M = YOLO(cm.yolo())
    return _M


area = cm.area


def meta(paths):
    """exiftool 批次讀 metadata，不解碼畫面"""
    # 檔名一行一個交給 exiftool：含換行或以 - 開頭的會被當成參數，跳過
    paths = [p for p in paths if "\n" not in p and "\r" not in p and not p.startswith("-")]
    if not paths:
        return []
    keys = ["Duration", "DateTimeOriginal", "CreationDate", "CreateDate", "Make", "Model", "GPSLatitude", "GPSLongitude", "TransferCharacteristics", "ContentIdentifier"]
    r = subprocess.run(["exiftool", "-j", "-n", "-api", "largefilesupport=1", *[f"-{k}" for k in keys], "-@", "-"], input="\n".join(paths), capture_output=True, text=True, check=False).stdout
    return json.loads(r or "[]")


def day_of(r):
    for k in ("DateTimeOriginal", "CreationDate", "CreateDate"):
        d = str(r.get(k) or "")[:10].replace(":", "-")
        if d[:2] == "20":
            return d
    return ""


def is_live(r, dur):
    """原況照片附帶的約 3 秒影片；畫質低又幾乎都是站著拍，不當影片掃"""
    return bool(r.get("ContentIdentifier")) and dur <= 4


def settled(f):
    """十分鐘內還在變動的檔案多半正在複製，這次先不收"""
    s = f.stat()
    return time.time() - max(s.st_mtime, s.st_ctime) > 600


def fresh(c, fs):
    """只留新檔；大小變了的舊檔重新來過。使用者標為 skip 的永遠不動"""
    old = {r["path"]: (r["size"], r["status"]) for r in c.execute("select path, size, status from files")}
    out, wait = [], 0
    for f in fs:
        p = str(f)
        if cm.excluded(p):
            continue
        if p in old and (old[p][1] == "skip" or old[p][0] == f.stat().st_size):
            continue
        if not settled(f):
            wait += 1
            continue
        if p in old:
            c.execute("delete from cands where path=?", (p,))
        out.append(f)
    if wait:
        print(f"{wait} 個檔案剛寫入不到 10 分鐘，可能還在複製，這次略過")
    return out


def put(c, *row, ts=None):
    c.execute("insert or replace into files(path,size,kind,day,dur,hlg,status,lat,lon,cam,ts) values(?,?,?,?,?,?,?,?,?,?,?)", (*row, ts))


def ts_of(r):
    """拍攝時間 HH:MM（當地時間）。CreateDate 是 UTC，不拿來用"""
    for k in ("DateTimeOriginal", "CreationDate"):
        m = re.match(r"20\d\d:\d\d:\d\d (\d\d:\d\d)", str(r.get(k) or ""))
        if m:
            return m[1]
    return None


def fill_ts(c):
    """有時段規則時，補上舊資料沒存的拍攝時間（只讀 metadata，不打開畫面）"""
    if not rules.needs_ts(c):
        return
    ps = [r["path"] for r in c.execute("select path from files where ts is null and kind in ('phone','pano') and status!='skip'") if Path(r["path"]).is_file()]
    for r in meta(ps):
        c.execute("update files set ts=? where path=?", (ts_of(r), r["SourceFile"]))
    for r in c.execute("select path from files where ts is null and kind='x5'").fetchall():
        c.execute("update files set ts=? where path=?", (x5_ts(Path(r["path"]).name), r["path"]))
    c.commit()


def x5_ts(name):
    m = re.match(r"(?:LRV|VID)_\d{8}_(\d\d)(\d\d)", name)
    return f"{m[1]}:{m[2]}" if m else None


def x5_single(lrv):
    """X5 單鏡頭模式錄的影片：原始檔是一般影片 VID_…_00_….mp4（不是 .insv），回傳它；360 影片回傳 None"""
    n = lrv.name.split("_")
    if len(n) != 5:
        return None
    # 檔尾編號每支都不同；時間可能和 LRV 差一秒，所以不比對時間
    return next(iter(sorted(lrv.parent.glob(f"VID_{n[1]}_*_00_{Path(n[4]).stem}.mp4"))), None)


def use_rules(c):
    """套用使用者的規則並印出結果；每個步驟開始或登記完都跑一次"""
    fill_ts(c)
    n = rules.apply(c)
    if n["skip"]:
        print(f"照「不要」的規則排除 {n['skip']} 支（不會打開）")
    if n["must"]:
        print(f"照「一定要用」的規則找到 {n['must']} 支，先用 show must 列給使用者確認，對方同意後 approve must")
    if t := rules.scope_text(c):
        print(t)


def scoped(c, rows):
    return [r for r in rows if rules.in_scope(c, r)]


def videos(d):
    return [f for f in d.rglob("*") if f.suffix.lower() in VIDEO and not f.name.startswith("._")] if d.is_dir() else []


def regroup(c):
    """之後才加的雪場：把原本分到別處的重新歸類"""
    n = 0
    for r in c.execute("select path, lat, lon from files where status='elsewhere'").fetchall():
        if r["lat"] is not None and area(r["lat"], r["lon"]):
            n += c.execute("update files set status='resort' where path=?", (r["path"],)).rowcount
    return n


def cmd_list(c, a):
    if not all(re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", x) for x in a.args[:2]):
        raise SystemExit("月份要寫成 2026-12")
    if not cm.CFG["areas"]:
        print("注意：還沒設定雪場，有地點的影片會全部分到 elsewhere。用 start.py init --resort 加入後再跑一次")
    if n := regroup(c):
        print(f"依新的雪場設定，{n} 支從 elsewhere 改成 resort")
    fs, flat = [], set()
    for root in cm.roots("phone_roots"):
        if any(d.is_dir() and re.fullmatch(r"20\d\d", d.name) for d in root.iterdir()):  # 年/月 分好的資料夾
            y, m = map(int, a.args[0].split("-"))
            while f"{y}-{m:02d}" <= a.args[1]:
                fs += videos(root / f"{y}" / f"{m:02d}")
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        else:
            flat.update(videos(root))
    fs += flat
    fs = fresh(c, sorted(fs, key=lambda f: ("(1)" in f.name, len(f.name), f.name)))
    sizes = {r["size"] for r in c.execute("select size from files where kind='phone' and status!='dup'")}
    info = {r["SourceFile"]: r for r in meta([str(f) for f in fs])}
    n = Counter()
    fs = [f for f in fs if f not in flat or not (d := day_of(info.get(str(f), {}))) or a.args[0] <= d[:7] <= a.args[1]]
    for f in fs:
        r, s = info.get(str(f), {}), f.stat().st_size
        lat, lon = r.get("GPSLatitude"), r.get("GPSLongitude")
        gps = isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and (lat or lon)
        cam = f"{r.get('Make') or ''} {r.get('Model') or ''}".strip()
        dur = float(r.get("Duration") or 0)
        if s in sizes:
            st = "dup"
        elif "FixFrame" in cam or "insta360" in cam.lower():
            st = "export"  # Insta360 App 剪好的影片；360 原檔另外登記，不可算成「別人拍的」
        elif dur < cm.WIN:
            st = "short"
        elif is_live(r, dur):
            st = "live"
        elif not gps:
            st = "nogps"
        else:
            st = "resort" if area(lat, lon) else "elsewhere"
        sizes.add(s)
        n[st] += 1
        if st == "elsewhere":
            n[f"  elsewhere 約 ({lat:.1f}, {lon:.1f})"] += 1
        put(c, str(f), s, "phone", day_of(r), dur, 0, st, lat if gps else None, lon if gps else None, cam, ts=ts_of(r))
    c.commit()
    for k, v in sorted(n.items(), key=lambda x: x[0].strip()):
        print(k, v)
    print("新登記", len(fs), "支；尚未打開任何畫面")
    use_rules(c)
    print("使用者看過之後還有不能開的就 skip 編號…，再 check")


def cmd_show(c, a):
    q = "select rowid, * from files" + (" where status=?" if a.args else "") + " order by day, path"
    for r in c.execute(q, a.args[:1]):
        print(f"{r['rowid']:5d} {r['status']:9s} {r['day'] or '日期不明':10s} {r['ts'] or '':5s} {r['dur']:6.1f}s {Path(r['path']).name}  {r['cam'] or ''}")


def cmd_mark(c, a):
    st = "approved" if a.cmd == "approve" else "skip"
    if a.args in (["resort"], ["must"]) and st == "approved":
        n = c.execute("update files set status='approved' where status=?", a.args).rowcount
    else:
        if not all(x.isdigit() for x in a.args):
            raise SystemExit("請給 show 列出的編號，或 approve resort、approve must")
        n = 0
        for x in a.args:
            if st == "skip":
                c.execute("delete from cands where path=(select path from files where rowid=?)", (x,))
            n += c.execute("update files set status=? where rowid=?", (st, x)).rowcount
    c.commit()
    print(st, n)


def look(p, dur):
    try:
        return p, vis.peek(p, dur)
    except Exception as e:  # noqa: BLE001 壞檔留給人看
        return p, f"error {type(e).__name__}"


def cmd_check(c, a):
    """地點在雪場或沒有地點的，看三格決定要不要掃；地點明確在別處的不打開"""
    use_rules(c)
    rows = scoped(c, c.execute("select path, dur, day, ts, lat, lon from files where kind='phone' and status in ('resort','nogps') order by day, path").fetchall())
    todo = [(r["path"], r["dur"]) for r in rows]
    todo = [x for x in todo if not cm.excluded(x[0])][: a.limit]
    n = Counter()
    with ProcessPoolExecutor(a.jobs) as ex:
        for i, f in enumerate(as_completed([ex.submit(look, *x) for x in todo]), 1):
            p, k = f.result()
            n[k] += 1
            st = {"ski": "approved", "unsure": "unsure", "no": "notski"}.get(k)
            if st:
                c.execute("update files set status=? where path=?", (st, p))
            if i % 25 == 0 or i == len(todo):
                c.commit()
                print(f"{i}/{len(todo)}", flush=True)
    c.commit()
    print(f"像滑雪或雪景 {n.pop('ski', 0)} 支（會掃描）、看不清楚 {n.pop('unsure', 0)} 支（show unsure 列給使用者）、不是 {n.pop('no', 0)} 支（不再打開）", dict(n) or "")


def cmd_seed(c, a):
    ps = [x[0] if isinstance(x, list) else x for x in json.loads(Path(a.args[0]).expanduser().read_text())]
    fs = fresh(c, [Path(p) for p in ps if Path(p).is_file()])
    n = Counter()
    for r in meta([str(f) for f in fs]):
        cam = f"{r.get('Make') or ''} {r.get('Model') or ''}".strip()
        st = "export" if "FixFrame" in cam or "insta360" in cam.lower() else "approved"
        n[st] += 1
        put(c, r["SourceFile"], Path(r["SourceFile"]).stat().st_size, "phone", day_of(r), float(r.get("Duration") or 0), 0, st, r.get("GPSLatitude") or None, r.get("GPSLongitude") or None, cam, ts=ts_of(r))
    c.commit()
    use_rules(c)
    print(dict(n), "找不到檔案", sum(not Path(p).is_file() for p in ps))


def cmd_360(c, a):
    """登記 360 影片。X5：只登記低畫質檔 LRV（原始檔 .insv 要放同一層，正式輸出才讀）；其他相機：寬高 2:1 的全景影片"""
    if not cm.CFG["360_roots"]:
        print("沒有設定 360 影片的資料夾，略過這一步。有 360 影片的話先跑 start.py init --360 資料夾（見 references/setup.md）")
        return
    ok = [p.resolve() for p in cm.roots("360_roots")]
    roots = [Path(p).expanduser().resolve() for p in a.args] or ok
    cam = cm.CAMS360[cm.CFG["cam360"]]["name"]
    for d in roots:
        if not any(d == k or k in d.parents for k in ok):
            raise SystemExit(f"{d} 不在設定的 360 資料夾（360_roots）；確認是滑雪資料夾後先加進設定")
        if not d.is_dir():
            raise SystemExit(f"找不到 {d}（外接硬碟或 NAS 沒連上？）")
    if cm.CFG["cam360"] == "x5":
        for d in roots:
            if not any(d.glob("LRV_*.lrv")):
                print(f"注意：{d} 裡沒有 LRV_*.lrv；X5 要填直接放著 .insv 和 .lrv 的那一層")
        lrvs = [f for d in roots for f in sorted(d.glob("LRV_*.lrv"))]
        single = {f: v for f in lrvs if (v := x5_single(f))}
        skipped = set()
        for f in list(single):  # 以前當 360 登記過的改成一般影片；使用者標過不要的照樣不要
            r = c.execute("select status from files where path=?", (str(f),)).fetchone()
            if r and r["status"] == "skip":
                skipped.add(str(single[f]))
            c.execute("delete from cands where path=?", (str(f),))
            c.execute("delete from files where path=?", (str(f),))
        fs = fresh(c, [f for f in lrvs if f not in single])
        vs = fresh(c, list(single.values()))
        for f in fs + vs:
            n = f.name.split("_")[1]
            kind, st = ("phone", "skip" if str(f) in skipped else "approved") if f in vs else ("x5", "approved")
            put(c, str(f), f.stat().st_size, kind, f"{n[:4]}-{n[4:6]}-{n[6:8]}", 0, 0, st, None, None, cam + ("（單鏡頭）" if f in vs else ""), ts=x5_ts(f.name))
        c.commit()
        print("登記 360", len(fs), f"；X5 單鏡頭錄的一般影片 {len(vs)} 支（當手機影片處理）" if vs else "")
        use_rules(c)
        return
    import pano

    vs = fresh(c, [f for d in roots for f in sorted(videos(d))])
    fs = [f for f in vs if pano.is_pano(f)]
    info = {r["SourceFile"]: r for r in meta([str(f) for f in fs])}
    for f in fs:
        r = info.get(str(f), {})
        put(c, str(f), f.stat().st_size, "pano", day_of(r), float(r.get("Duration") or 0), 0, "approved", None, None, f"{r.get('Make') or ''} {r.get('Model') or ''}".strip() or cam, ts=ts_of(r))
    c.commit()
    use_rules(c)
    print("登記 360 全景影片", len(fs), f"（另有 {len(vs) - len(fs)} 支不是寬高 2:1 的全景，不登記）" if len(vs) > len(fs) else "")
    if vs and not fs:
        print("注意：沒有找到全景影片。要用相機 App 匯出「360 全景影片」（寬高 2:1），不是已經剪成一般畫面的影片")


def best(ws, dur):
    """每支檔案只留幾個不重疊視窗"""
    out = []
    for w in sorted(ws, key=lambda w: -(w["me"] + 1.2 * min(w["h"], 0.45) + w["action"] * 0.3 + w["steady"] - w["fall"] * 0.5)):
        if all(abs(w["t"] - x["t"]) >= 4 for x in out):
            out.append(dict(w, air=0.0, air_t=None))
        if len(out) >= min(6, 2 + int(dur // 30)):
            break
    return out


def probe(p):
    r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer:format=duration", "-of", "json", p], capture_output=True, text=True, check=True).stdout)
    return float(r["format"]["duration"]), int("arib" in r["streams"][0].get("color_transfer", ""))


def still_ski(p, t):
    return any(vis.score(vis.labels(v))[0] >= vis.YES for v in cm.phone_frames(p, 1, t, cm.WIN))


def middle(m, dur):
    """確定是滑雪、但太暗或太遠抓不到人：放中間一段讓使用者自己看。me=0，只有 page.py --anyone 會列出來"""
    q = m[:, [7, 8]].mean(0) if len(m) else (0.0, 0.0)
    return {"t": max(0.0, (dur - cm.WIN) / 2), "type": "ride", "h": 0.0, "me": 0.0, "sharp": float(q[1]), "steady": -1.0, "action": 0.0, "fall": 0, "snow": float(q[0]), "board": 0.0, "air": 0.0, "air_t": None}


def run(kind, p):
    try:
        dur, hlg = probe(p)
        if kind == "phone":
            ski = vis.peek(p, dur) == "ski"
            if not ski and not cm.has_snow(p, dur):
                return p, dur, hlg, "nosnow", []
            m = cm.analyse(model(), cm.phone_frames(p, cm.RATE))
            # 夜滑的雪被燈光染色，顏色量不到；改成每個候選各看一格標籤
            low = {"snow_min": 0.0} if ski else {}
            out = [w for w in best(cm.windows(m, **low), dur) if not ski or w["snow"] >= 0.12 or still_ski(p, w["t"])]
            out = out or [w for w in best(cm.scenery(m, **low), dur) if not ski or still_ski(p, w["t"])][:1]
            return p, dur, hlg, "ok", out or ([middle(m, dur)] if ski else [])
        if kind == "pano":  # 其他 360 相機：沒有陀螺儀，跳躍偵測不到
            m = cm.analyse(model(), cm.frames360(p, cm.RATE))
            out = best(cm.windows(m, board_needed=False), dur)
            return p, dur, hlg, "ok", out or best(cm.scenery(m), dur)[:1]
        import imu
        import reframe as rf

        turn = []
        m = cm.analyse(model(), cm.x5_frames(p, cm.RATE, turn=turn))
        ws = cm.windows(m, turn, board_needed=False)
        t, acc, *_ = imu.load(p)
        out = best(ws, dur)
        for s, air in sorted(cm.jumps(t, acc, rf.frame0(p)), key=lambda x: -x[1])[:3]:
            near = [w for w in ws if w["t"] <= s <= w["t"] + cm.WIN]
            if near and air < 1.2:  # 超過 1.2 秒多半是相機被拿起或掉落
                w = min(near, key=lambda q: abs(q["t"] + cm.WIN / 2 - s))
                t0 = max(0.0, s + air / 2 - cm.WIN / 2)
                out = [o for o in out if abs(o["t"] - t0) >= 2] + [dict(w, t=t0, type="jump", air=air, air_t=s)]
        return p, dur, hlg, "ok", out
    except Exception as e:  # noqa: BLE001 壞檔記錄後繼續
        return p, 0, 0, f"error {type(e).__name__}: {e}"[:150], []


def cmd_run(c, a):
    use_rules(c)
    rows = scoped(c, c.execute("select kind, path, day, ts, lat, lon from files where status='approved' order by day, path").fetchall())
    todo = [(r["kind"], r["path"]) for r in rows if not cm.excluded(r["path"])][: a.limit]
    print("待掃", len(todo), flush=True)
    with ProcessPoolExecutor(a.jobs) as ex:
        for i, f in enumerate(as_completed([ex.submit(run, *x) for x in todo]), 1):
            p, dur, hlg, st, ws = f.result()
            kind, day = c.execute("select kind, day from files where path=?", (p,)).fetchone()
            c.execute("update files set status=?, hlg=?, dur=case when ?>0 then ? else dur end where path=?", (st, hlg, dur, dur, p))
            for w in ws:
                c.execute(
                    "insert or ignore into cands(path,kind,type,day,t0,dur,h,me,sharp,steady,action,air,air_t,fall,snow,board) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (p, kind, w["type"], day, w["t"], cm.WIN, w["h"], w["me"], w["sharp"], w["steady"], w["action"], w["air"], w["air_t"], w["fall"], w["snow"], w["board"]),
                )
            c.commit()
            print(i, Path(p).name, st, len(ws), flush=True)


def cmd_rule(c, a):
    op, rest = a.args[0], a.args[1:]
    if op == "add":
        if len(rest) != 1:
            raise SystemExit("用法：rule add skip|only|must --day … [--time …] [--dir …] [--name …] [--place …]")
        i = rules.add(c, rest[0], day=a.day, time=a.time, dir=a.dir, name=a.name, place=a.place, note=a.note or "")
        r = rules.get(c, i)
        print(f"規則 {i}：{rules.KINDS[r['kind']]} {rules.describe(r)}")
        use_rules(c)
    elif op == "list":
        rs = rules.all_rules(c)
        for r in rs:
            print(f"{r['id']:3d} {rules.KINDS[r['kind']]:5s} {rules.describe(r)}")
        print("還沒有規則" if not rs else "")
    elif op == "rm":
        if not rest or not all(x.isdigit() for x in rest):
            raise SystemExit("用法：rule rm 編號…（編號看 rule list）")
        print("刪除", rules.remove(c, rest), "條；已排除（skip）或已確認的檔案狀態不會自動改回，要用的話 approve 編號")
    else:
        raise SystemExit("rule 後面接 add、list 或 rm")


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("cmd", choices=["list", "show", "check", "approve", "skip", "seed", "360", "x5", "run", "rule"], help="x5 是 360 的舊名")
    q.add_argument("args", nargs="*")
    q.add_argument("--limit", type=int)
    q.add_argument("--jobs", type=int, default=3)
    for k, h in [("day", "2026-02-16 或 2026-02-01..2026-02-20"), ("time", "18:00-23:59"), ("dir", "資料夾名稱的一部分"), ("name", "檔名的一部分"), ("place", "雪場名稱、elsewhere 或 nogps"), ("note", "說明")]:
        q.add_argument(f"--{k}", help=f"rule add 用：{h}")
    a = q.parse_args()
    need = {"list": 2, "approve": 1, "skip": 1, "seed": 1, "rule": 1}.get(a.cmd, 0)
    if len(a.args) < need:
        q.error(f"{a.cmd} 參數不足")
    {"list": cmd_list, "show": cmd_show, "check": cmd_check, "approve": cmd_mark, "skip": cmd_mark, "seed": cmd_seed, "360": cmd_360, "x5": cmd_360, "run": cmd_run, "rule": cmd_rule}[a.cmd](cm.db(), a)


if __name__ == "__main__":
    main()

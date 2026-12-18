"""依規則從候選清單挑片，輸出 plan.json（可重跑、可鎖定）

  pick.py plan.json [--max360 3|不限] [--since 2026-12-01] [--until …] [--lock 槽位=編號 …] [--ban 編號 …] [--only 編號 …] [--picks picks.json [--order 編號 …]]
規則：360 最多 max360 段（設定成 null 或 --max360 不限 就沒有上限）且不相鄰；同一天不相鄰；同一支影片只用一次；跌倒排除；jump 槽優先放跳躍。
--picks：只用使用者在挑片頁標「想要」的，照選好的起訖和 360 取景；標「當開場」的放第一格。
--order：不套 template，每段長度就是選的長度，照給的順序排；還沒有音樂時用這個。
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

import common as cm

WEIGHT = {"h": 0.30, "action": 0.30, "sharp": 0.25, "steady": 0.15}


def score(rows):
    """手機與 360 的數值尺度不同：先在同來源、同類型內換成百分位再比較"""
    g = {}
    for r in rows:
        g.setdefault((r["kind"], r["type"]), []).append(r)
    for rs in g.values():
        for r in rs:
            r["score"] = 0.0
        for k, w in WEIGHT.items():
            v = np.array([min(r[k], 0.45) if k == "h" else r[k] for r in rs], float)
            lo = (v[:, None] > v[None]).mean(1) + 0.5 * (v[:, None] == v[None]).mean(1)
            for r, q in zip(rs, lo, strict=True):
                r["score"] += w * float(q)
        for r in rs:
            r["score"] = round(r["score"] + min(r["air"] or 0, 0.8) * 0.5, 3)
    return rows


def picked(rows, P):
    """只留想要的，換成使用者選的起訖和取景"""
    by = {q["id"]: q for q in P if q["want"]}
    return [r | {"t0": by[r["id"]]["t0"], "dur": by[r["id"]]["dur"], "exact": True, "open": by[r["id"]]["open"], **({"view": by[r["id"]]["view"]} if "view" in by[r["id"]] else {})} for r in rows if r["id"] in by]


def load(c, a):
    rows = [dict(r) for r in c.execute("select c.*, f.hlg, f.dur as total from cands c join files f using(path) where f.status='ok' or (c.type='theme' and f.status!='skip') order by c.id")]
    me = (cm.CFG["outfit"] or {}).get("me_min", 0)  # 沒設定穿著就不認人
    lock = set(a.lock.values())
    if a.picks:
        rows = picked(rows, json.loads(Path(a.picks).read_text()))
        lock |= {r["id"] for r in rows}  # 使用者看過並選了，不再用認人或跌倒分數濾掉
    keep = []
    for r in rows:
        if r["id"] in lock and r["id"] not in a.ban:
            keep.append(r)
            continue
        if r["type"] == "theme":
            continue  # 照主題挑的候選只在使用者指定時用
        if r["id"] in a.ban or r["fall"] or (a.only and r["id"] not in a.only and r["type"] != "scenery"):
            continue
        if (a.since and r["day"] < a.since) or (a.until and r["day"] > a.until):
            continue
        if r["kind"] == "phone" and r["type"] == "ride" and r["me"] < me and not getattr(a, "anyone", False):
            continue  # 360 的主角一定是本人；手機要靠外套＋雪褲認人
        keep.append(r)
    return score(keep)


def choose(rows, slots, a):
    by, out, why = {r["id"]: r for r in rows}, [None] * len(slots), []
    for i, k in a.lock.items():
        if k not in by or not 0 <= i < len(slots):
            raise SystemExit(f"--lock {i}={k}：沒有這個槽位或候選")
        out[i] = by[k]

    first = [r for r in rows if r.get("open") and r["id"] not in a.lock.values()]
    if first and not out[0]:
        out[0] = max(first, key=lambda r: r["score"])

    def fits(i, r, relax):
        near = [out[j] for j in (i - 1, i + 1) if 0 <= j < len(slots) and out[j]]
        if any(o and o["path"] == r["path"] for o in out):
            return False
        n360 = sum(bool(o) and cm.is360(o) for o in out)
        if cm.is360(r) and ((a.max360 is not None and n360 >= a.max360) or any(cm.is360(o) for o in near)):
            return False  # 360 的上限（有設的話）與不相鄰永不放寬
        return relax or not any(o["day"] and o["day"] == r["day"] for o in near)

    order = sorted((i for i in range(len(slots)) if not out[i]), key=lambda i: (slots[i]["type"] != "jump", -slots[i]["frames"]))
    for i in order:
        want = slots[i]["type"]
        for ty in {"jump": ("jump", "ride"), "ride": ("ride",), "scenery": ("scenery", "ride")}[want]:
            for relax in (False, True):
                ok = [r for r in rows if r["type"] == ty and fits(i, r, relax)]
                if ok:
                    out[i] = max(ok, key=lambda r: r["score"])
                    if relax:
                        why.append(f"槽 {i}：候選不足，與相鄰片段同一天")
                    if ty != want:
                        why.append(f"槽 {i}：沒有可用的 {want}，改用 {ty}")
                    break
            if out[i]:
                break
        if not out[i]:
            why.append(f"槽 {i}：沒有可用候選（{want}）")
    return out, why


def as_chosen(rows, order, max360):
    """照使用者選的長度排成槽位；順序由人決定，違反 360 規則時只提醒"""
    by = {r["id"]: r for r in rows}
    if len(set(order)) != len(order) or set(order) != set(by):
        raise SystemExit(f"--order 要剛好是想要的每一段：{sorted(by)}")
    out = [by[i] for i in order]
    why = [f"槽 {i}：和前一段都是 360" for i in range(1, len(out)) if cm.is360(out[i]) and cm.is360(out[i - 1])]
    if max360 is not None and sum(cm.is360(r) for r in out) > max360:
        why.append(f"360 超過 {max360} 段")
    return [{"frames": round(r["dur"] * 30), "type": r["type"]} for r in out], out, why


def pair(s):
    i, _, k = s.partition("=")
    return int(i), int(k)


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("plan")
    q.add_argument("--template", default=str(cm.HERE / "template.json"))
    q.add_argument("--max360", type=cm.limit, default=cm.CFG["max360"], help="數字，或「不限」")
    q.add_argument("--since")
    q.add_argument("--until")
    q.add_argument("--lock", type=pair, nargs="*", default=[])
    q.add_argument("--ban", type=int, nargs="*", default=[])
    q.add_argument("--only", type=int, nargs="*", default=[])
    q.add_argument("--picks")
    q.add_argument("--order", type=int, nargs="*")
    a = q.parse_args()
    a.lock = dict(a.lock)
    if a.order and not a.picks:
        raise SystemExit("--order 要和 --picks 一起用")
    rows = load(cm.db(), a)
    if a.order:
        slots, out, why = as_chosen(rows, a.order, a.max360)
    else:
        slots = json.loads(Path(a.template).read_text())["slots"]
        out, why = choose(rows, slots, a)
    plan = []
    for i, (s, r) in enumerate(zip(slots, out, strict=True)):
        print(f"{i:2d} {s['frames']:3d}格 {s['type']:7s} " + (f"#{r['id']:<4d} {'360 ' if cm.is360(r) else '手機'} {r['day']} {r['score']:.2f} {Path(r['path']).name} @{r['t0']:.1f}s" if r else "—"))
        plan.append({"slot": i, **s, "cand": r})
        if a.picks and r and s["frames"] / 30 > r["dur"] + 0.05:
            why.append(f"槽 {i}：要 {s['frames'] / 30:.1f} 秒，使用者只選了 {r['dur']:.1f} 秒，會超出選的範圍")
    used = [r for r in out if r]
    print(f"360 {sum(cm.is360(r) for r in used)}/{'不限' if a.max360 is None else a.max360} 段、手機 {sum(r['kind'] == 'phone' for r in used)} 段、跳躍 {sum(r['type'] == 'jump' for r in used)} 段")
    for w in why:
        print("注意", w)
    Path(a.plan).write_text(json.dumps(plan, ensure_ascii=False, indent=1))
    if None in out:
        sys.exit("有空槽：放寬日期、補素材，或縮短 template")


if __name__ == "__main__":
    main()

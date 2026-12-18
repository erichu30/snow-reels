"""挑片規則與純計算的測試；全部用假資料，不讀任何影片或資料庫

  uv run --no-project --with-requirements deps.txt --with pytest pytest -q test_rules.py
"""
import argparse
import itertools
import json
import random
from argparse import Namespace

import numpy as np
import pytest

import common as cm
import pick

SLOTS = json.loads((cm.HERE / "template.json").read_text())["slots"]


def row(i, kind="phone", ty="ride", day="2026-12-01", **k):
    r = {"id": i, "path": f"/x/{i}", "kind": kind, "type": ty, "day": day, "h": 0.3, "sharp": 100, "steady": -0.1, "action": 0.3, "air": 0}
    return r | k


def pool(seed=0):
    g, out = random.Random(seed), []
    for i in range(1, 61):
        kind = "x5" if i % 2 else "phone"
        ty = "jump" if kind == "x5" and i % 10 == 1 else "scenery" if i % 8 == 0 else "ride"
        out.append(row(i, kind, ty, f"2026-12-{g.randint(1, 9):02d}", h=g.random(), sharp=g.random() * 500, action=g.random() + (kind == "x5"), steady=-g.random(), air=0.4 if ty == "jump" else 0))
    return out


def args(**k):
    return Namespace(**({"lock": {}, "max360": 3} | k))


@pytest.mark.parametrize("seed", range(30))
def test_rules_hold(seed):
    out, _ = pick.choose(pick.score(pool(seed)), SLOTS, args())
    assert None not in out
    assert sum(r["kind"] == "x5" for r in out) <= 3
    assert len({r["path"] for r in out}) == len(out)
    assert out[11]["type"] == "jump"
    assert not any(a["kind"] == b["kind"] == "x5" for a, b in itertools.pairwise(out))


def test_opening_is_not_scenery():
    assert SLOTS[0]["type"] != "scenery"
    out, _ = pick.choose(pick.score(pool()), SLOTS, args())
    assert out[0]["type"] == "ride"


def test_render_needs_a_chosen_look(monkeypatch):
    import render

    monkeypatch.setattr("sys.argv", ["render.py", "plan.json", "x"])
    with pytest.raises(SystemExit) as e:
        render.main()
    assert e.value.code == 2


def test_360_limit_never_relaxed():
    out, why = pick.choose(pick.score([row(i, "x5") for i in range(1, 40)]), SLOTS, args())
    assert sum(bool(r) for r in out) <= 3
    assert any("沒有可用候選" in w for w in why)


def test_same_day_relaxed_but_reported():
    out, why = pick.choose(pick.score([row(i) for i in range(1, 40)]), SLOTS, args())
    assert None not in out
    assert any("同一天" in w for w in why)
    assert any("沒有可用的 jump" in w for w in why)


def test_lock_kept_and_not_reused():
    out, _ = pick.choose(pick.score(pool()), SLOTS, args(lock={1: 6}))
    assert out[1]["id"] == 6
    assert [r["id"] for r in out].count(6) == 1


def test_jump_detection():
    t = np.arange(0, 10_000.0)  # ms
    acc = np.zeros((len(t), 3))
    acc[:, 2] = 1
    acc[5000:5400] = 0.1  # 騰空 0.4 秒
    acc[8000:8080] = 0.1  # 太短，是震動
    js = cm.jumps(t, acc, 0)
    assert len(js) == 1
    assert js[0][0] == pytest.approx(5.0, abs=0.05)
    assert js[0][1] == pytest.approx(0.4, abs=0.05)


def ride(n=10):
    m = np.zeros((n, 9))
    m[:] = [0.5, 0.5, 0.3, 2.0, 0.9, 100, 1, 0.5, 100]
    return m


def test_windows_flags_fall_after_clip():
    m = ride()
    assert not any(w["fall"] for w in cm.windows(m))
    m[7, 3] = 0.6  # 躺平
    assert any(w["fall"] for w in cm.windows(m))


def test_scenery_excludes_people():
    m = ride()
    assert cm.scenery(m) == []
    m[:, :6] = np.nan
    assert cm.scenery(m)
    assert cm.windows(m) == []


def test_open_view_smaller_lower_and_capped():
    import reframe as rf

    v = cm.CFG["frame360"]
    hf, tilt = rf.open_view(134, 1080, 1920, **v)
    size = np.tan(np.deg2rad(134) / 4) / np.tan(np.deg2rad(hf) / 4)
    assert size == pytest.approx(v["scale"], abs=0.01)
    f = 540 / (2 * np.tan(np.deg2rad(hf) / 4))
    assert 2 * f * np.tan(tilt / 2) / 1920 + 0.5 == pytest.approx(v["y"])  # 上仰後人物落在 y
    assert rf.open_view(160, 1080, 1920, **v)[0] == v["hfov_max"]
    assert rf.open_view(172, 1080, 1920, **v)[0] == 172  # 不把原本更廣的拉近


def test_live_photo_is_not_a_video():
    import scan

    assert scan.is_live({"ContentIdentifier": "X"}, 2.9)
    assert not scan.is_live({"ContentIdentifier": "X"}, 12)
    assert not scan.is_live({}, 2.9)


def test_max360_no_limit():
    """--max360 不限：360 可以超過 3 段，但仍然不相鄰；設定值 null 也一樣"""
    import common as cm
    assert cm.limit("不限") is None and cm.limit("none") is None and cm.limit("5") == 5
    for bad in ("0", "-1", "abc"):
        try:
            cm.limit(bad)
        except argparse.ArgumentTypeError:
            continue
        raise AssertionError(bad)
    for seed in range(10):
        out, _ = pick.choose(pick.score(pool(seed)), SLOTS, args(max360=None))
        assert None not in out
        assert sum(r["kind"] == "x5" for r in out) > 3
        assert not any(a["kind"] == b["kind"] == "x5" for a, b in itertools.pairwise(out))
    rows = [r | {"dur": 3.0} for r in pool()[:10]]  # 5 段 360
    ids = [r["id"] for r in rows]
    assert any("超過" in w for w in pick.as_chosen(rows, ids, 3)[2])
    assert not any("超過" in w for w in pick.as_chosen(rows, ids, None)[2])


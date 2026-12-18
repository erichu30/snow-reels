"""總覽頁的預先勾選與結果讀取；用假資料，不讀影片"""
import json

import pytest

import common as cm
import overview as ov
import page
from test_rules import row


@pytest.fixture(autouse=True)
def outfit(monkeypatch):
    monkeypatch.setitem(cm.CFG, "outfit", {"me_min": 0.5})


def cand(i, kind="phone", **k):
    return row(i, kind, **({"t0": 10.0, "dur": 2.5, "me": 0.9, "fall": 0, "score": 1 - i / 1000} | k))


def seen(i, **k):
    return {"path": f"/x/{i}", "t0": 9.0, "t1": 12.0, "who": "我", "rate": "可用", "note": ""} | k


def test_rules_mark_and_explain():
    rows = [cand(1), cand(2, fall=1), cand(3, me=0.2), cand(4, "x5", me=0.0), cand(5, ty="scenery", me=0.0), cand(6), cand(7)]
    V = ov.decide(rows, [], {6: "no", 7: "unsure"})
    assert [V[i][0] for i in range(1, 8)] == ["want", "no", "no", "want", "want", "no", "want"]
    assert V[2][1] == "疑似跌倒"
    assert "不像你" in V[3][1]
    assert "不像滑雪" in V[6][1]
    assert V[1][1] == ""


def test_past_notes_beat_colour_guess():
    rows = [cand(1), cand(2, "x5"), cand(3, me=0.1), cand(4), cand(5)]
    K = [seen(1, rate="不要", note="手舉高"), seen(2, who="朋友"), seen(3), seen(4, rate="不要", t0=40, t1=43), seen(5, rate="不要", look=[0, 14])]
    V = ov.decide(rows, K, {})
    assert V[1] == ("no", "之前標過不要：手舉高")
    assert V[2] == ("no", "之前認出是朋友")
    assert V[3][0] == "want"  # 認過是本人，不再用顏色猜
    assert V[4][0] == "want"  # 同一支影片的別段
    assert V[5][0] == "want"  # 當時評的是轉開拍風景的角度


def test_only_best_of_each_video():
    rows = [cand(1, path="/a", score=0.5), cand(2, path="/a", score=0.9), cand(3, path="/a", score=0.99, fall=1)]
    V = ov.decide(rows, [], {})
    assert [V[i][0] for i in (1, 2, 3)] == ["no", "want", "no"]
    assert "同一支影片" in V[1][1]


def test_caps_follow_score():
    rows = [cand(i, "x5" if i <= 20 else "phone") for i in range(1, 61)]
    V = ov.decide(rows, [], {}, want=30, max360=10)
    yes = [i for i in V if V[i][0] == "want"]
    assert yes == [*range(1, 11), *range(21, 41)]
    assert "360" in V[11][1]
    assert "分數" in V[60][1]


def test_final_choice_is_default_plus_changes():
    data = [{"id": "C1", "v": "want"}, {"id": "C2", "v": "no"}, {"id": "C3", "v": "want"}]
    assert ov.final(data, [{"id": "C2", "v": "want"}, {"id": "C3", "v": "no"}, {"id": "C9", "v": "want"}]) == {1: "want", 2: "want", 3: "no"}
    assert ov.final(data, []) == {1: "want", 2: "no", 3: "want"}


def test_unopened_wanted_clips_are_kept_in_pick_page():
    """從總覽頁帶過去、使用者沒再動過的，也要算想要"""
    data = [{"id": "C7", "k": "360", "a": 10.0, "in": 5.0, "out": 7.5, "pitch": 9.0, "v": "want"}, {"id": "C8", "k": "手機", "a": 4.0, "in": 1.0, "out": 3.0, "pitch": 0, "v": "want"}, {"id": "C9", "k": "手機", "a": 0.0, "in": 1.0, "out": 3.0, "pitch": 0}]
    src = {f"C{i}": {"path": f"/x/{i}"} for i in (7, 8, 9)}
    docs = page.with_defaults(data, [{"id": "C8", "v": "no", "in": 1.0, "out": 3.0}])
    P = page.convert(data, src, docs)
    assert [(q["id"], q["want"], q["t0"]) for q in sorted(P, key=lambda q: q["id"])] == [(7, True, 15.0), (8, False, 5.0)]
    assert next(q for q in P if q["id"] == 7)["view"] == {"yaw": 0, "tilt": 9.0, "hfov": page.FOV}


def test_choices_survive_rebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(cm, "data", lambda *a: tmp_path.joinpath(*a))
    d = page.home("全部")
    (d).mkdir(parents=True)
    (d / "選擇.json").write_text(json.dumps([{"id": "C1", "v": "no"}]))
    rows = [cand(1, total=60.0), cand(2, total=60.0)]
    ov.write(d, rows, {1: {"dur": 2.5, "see": "ski"}, 2: {"dur": 2.5, "see": "ski"}}, [], 30, 10)
    data = json.loads((d / "data.json").read_text())
    assert [x["id"] for x in data] == ["C1", "C2"]
    assert ov.final(data, json.loads((d / "選擇.json").read_text())) == {1: "no", 2: "want"}
    assert "/x/1" not in (d / "data.json").read_text()  # 頁面不帶原始路徑

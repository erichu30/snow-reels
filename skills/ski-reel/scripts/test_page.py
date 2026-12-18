"""挑片頁與畫面判斷的純計算測試；不讀影片、不連網"""
import http.client
import json
import threading

import pytest

import page
import pick
import vis
from test_rules import SLOTS, args, pool, row


def test_judge_needs_snow_over_room():
    assert vis.judge([(0.0, 0.0), (0.6, 0.1), (0.0, 0.0)]) == "ski"
    assert vis.judge([(0.1, 0.0), (0.0, 0.0)]) == "unsure"  # 很暗的夜滑
    assert vis.judge([(0.4, 0.9), (0.0, 0.8)]) == "no"  # 窗外有雪的房間
    assert vis.judge([(0.0, 0.0)]) == "no"
    assert vis.judge([]) == "unsure"


def test_span_stays_inside_video():
    assert page.span(1.0, 2.5, 60, (5, 8)) == (0.0, 11.5)
    a, d = page.span(57.0, 2.5, 60, (5, 8))
    assert a == 52.0
    assert a + d == pytest.approx(59.8)


DATA = [{"id": "C7", "k": "360", "a": 10.0}, {"id": "C8", "k": "手機", "a": 4.0}, {"id": "C9", "k": "手機", "a": 0.0}]
SRC = {f"C{i}": {"path": f"/x/{i}"} for i in (7, 8, 9)}


def doc(i, v, **k):
    return {"id": i, "v": v, "in": 1.5, "out": 4.0, "yaw": -4.0, "tilt": 9.7, "hfov": 120, "before": False, "after": False, "open": False} | k


def test_convert_to_source_seconds():
    P = page.convert(DATA, SRC, [doc("C7", "want", open=True, after=True), doc("C8", "no"), doc("C9", ""), doc("C99", "want")])
    assert [q["id"] for q in P] == [7, 8]  # 沒決定的和不在這頁的都不算
    assert (P[0]["t0"], P[0]["dur"], P[0]["more"]) == (11.5, 2.5, ["後"])
    assert P[0]["view"] == {"yaw": -4.0, "tilt": 9.7, "hfov": 120}
    assert "view" not in P[1]


def test_picks_replace_range_and_keep_only_wanted(tmp_path, monkeypatch):
    f = tmp_path / "p.json"
    f.write_text(json.dumps(page.convert(DATA, SRC, [doc("C7", "want"), doc("C8", "no")])))
    rows = [row(7, "x5", t0=14.0, dur=2.5, me=0.1, fall=1), row(8, t0=5.0, dur=2.5, me=0.9, fall=0), row(9, t0=1.0, dur=2.5, me=0.9, fall=0)]

    class DB:
        def execute(self, *_):
            return rows

    out = pick.load(DB(), args(picks=str(f), ban=[], only=[], since=None, until=None))
    assert [(r["id"], r["t0"], r["dur"], r["view"]["hfov"]) for r in out] == [(7, 11.5, 2.5, 120)]


def test_chosen_opening_goes_first():
    rows = pick.score(pool())
    next(r for r in rows if r["id"] == 22)["open"] = True
    out, _ = pick.choose(rows, SLOTS, args())
    assert out[0]["id"] == 22


def test_name_cannot_leave_folder():
    with pytest.raises(SystemExit):
        page.home("../x")


def test_dark_night_ride_is_kept_but_needs_anyone(monkeypatch):
    import numpy as np

    import common as cm
    import scan

    monkeypatch.setitem(cm.CFG, "outfit", {"me_min": 0.5})

    w = scan.middle(np.zeros((20, 9)), 10.0)
    assert w["t"] == 3.75
    rows = [row(1, t0=w["t"], **{k: w[k] for k in ("me", "fall")})]

    class DB:
        def execute(self, *_):
            return rows

    a = args(picks=None, ban=[], only=[], since=None, until=None)
    assert pick.load(DB(), a) == []
    a.anyone = True
    assert len(pick.load(DB(), a)) == 1


def test_order_keeps_chosen_length_and_start():
    import render

    rows = [row(7, "x5", t0=11.5, dur=2.1, total=60, exact=True), row(8, t0=4.0, dur=0.7, total=30, exact=True)]
    slots, out, why = pick.as_chosen(rows, [8, 7], 3)
    assert [s["frames"] for s in slots] == [21, 63] and [r["id"] for r in out] == [8, 7] and not why
    assert render.start(out[1], (63 + render.TAIL) / 30) == 11.5
    with pytest.raises(SystemExit):
        pick.as_chosen(rows, [8], 3)


def call(srv, method, path, body=None, **h):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
    c.request(method, path, body, {k.replace("_", "-"): v for k, v in h.items()})
    r = c.getresponse()
    out = r.status, r.read(), dict(r.getheaders())
    c.close()
    return out


@pytest.fixture
def served(tmp_path):
    (tmp_path / "data.json").write_text(json.dumps(DATA))
    (tmp_path / "index.html").write_text("頁面")
    (tmp_path / "來源.json").write_text("秘密路徑")
    made = []

    def go(key=""):
        srv = page.server(tmp_path, key=key)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        made.append(srv)
        return srv

    yield go, tmp_path
    for s in made:
        s.shutdown()
        s.server_close()


def test_serve_saves_choices_to_file(served):
    go, d = served
    srv, js = go(), {"Content_Type": "application/json"}
    assert call(srv, "GET", "/")[:2] == (200, "頁面".encode())
    assert call(srv, "GET", "/picks")[1] == b"[]"
    for v in ("no", "want"):  # 改變主意時只留最後一次
        assert call(srv, "PUT", "/picks/C7", json.dumps(doc("C7", v)), **js)[0] == 200
    assert call(srv, "PUT", "/picks/C8", json.dumps(doc("C8", "no")), **js)[0] == 200
    got = json.loads((d / "選擇.json").read_text())
    assert {x["id"]: x["v"] for x in got} == {"C7": "want", "C8": "no"}
    assert json.loads(call(srv, "GET", "/picks")[1]) == got
    assert [q["id"] for q in page.convert(DATA, SRC, got)] == [7, 8]


def test_serve_refuses_everything_else(served):
    go, d = served
    srv, js = go(), {"Content_Type": "application/json"}
    for p in ("/%E4%BE%86%E6%BA%90.json", "/../data.json", "/%2e%2e/%2e%2e/etc/passwd", "/v/C99.mp4", "/trk/x"):
        assert call(srv, "GET", p)[0] == 404, p
    assert call(srv, "PUT", "/picks/C99", json.dumps(doc("C99", "want")), **js)[0] == 400
    assert call(srv, "PUT", "/picks/C7", "[]", **js)[0] == 400
    assert call(srv, "PUT", "/picks/C7", json.dumps(doc("C8", "want")), **js)[0] == 400
    assert call(srv, "PUT", "/picks/C7", json.dumps(doc("C7", "want")), Content_Type="text/plain")[0] == 403  # 別的網站送得出來的格式
    assert call(srv, "GET", "/data.json", Host="evil.example")[0] == 403
    assert not (d / "選擇.json").exists()


def test_phone_link_needs_password(served):
    srv = served[0](key="abc123")
    assert call(srv, "GET", "/")[0] == 403
    assert call(srv, "GET", "/?k=wrong")[0] == 403
    s, _, h = call(srv, "GET", "/?k=abc123")
    assert s == 302
    assert h["Location"] == "/"
    assert call(srv, "GET", "/data.json", Cookie=h["Set-Cookie"].split(";")[0])[0] == 200
    assert call(srv, "PUT", "/picks/C7", json.dumps(doc("C7", "want")), Content_Type="application/json")[0] == 403


def test_without_outfit_everyone_is_listed(monkeypatch):
    import common as cm

    monkeypatch.setitem(cm.CFG, "outfit", None)
    assert cm.is_me(None, None) == 1.0

    class DB:
        def execute(self, *_):
            return [row(1, me=0.0, fall=0)]

    assert len(pick.load(DB(), args(picks=None, ban=[], only=[], since=None, until=None))) == 1

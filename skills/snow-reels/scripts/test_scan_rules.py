"""掃描前的指定／排除規則：不要（skip）、只看（only）、一定要用（must）"""
import sqlite3

import pytest

import common as cm
import rules

RESORT = (45.0, 6.0)


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("SNOW_REELS_DB", str(tmp_path / "catalog.sqlite"))
    monkeypatch.setitem(cm.CFG, "areas", [{"name": "雪場A", "lat": RESORT[0], "lon": RESORT[1], "km": 15}])
    c = cm.db()
    rules.ensure(c)
    return c


def put(c, path, status="resort", day="2026-02-16", ts="10:00", gps=RESORT, kind="phone"):
    lat, lon = gps or (None, None)
    c.execute("insert into files(path,size,kind,day,dur,hlg,status,lat,lon,cam,ts) values(?,?,?,?,?,?,?,?,?,?,?)",
              (path, 1, kind, day, 20.0, 0, status, lat, lon, "", ts))


def st(c, path):
    return c.execute("select status from files where path=?", (path,)).fetchone()[0]


def f(path="/v/2026/02/IMG_1.MOV", day="2026-02-16", ts="10:00", gps=RESORT):
    lat, lon = gps or (None, None)
    return {"path": path, "day": day, "ts": ts, "lat": lat, "lon": lon}


def test_old_catalog_gets_ts_column(tmp_path, monkeypatch):
    p = tmp_path / "old.sqlite"
    s = sqlite3.connect(p)
    s.execute("create table files(path text primary key, size int, kind text, day text, dur real, hlg int, status text, lat real, lon real, cam text)")
    s.execute("insert into files values('/a.mov',1,'phone','2026-01-01',20,0,'resort',null,null,'')")
    s.commit()
    s.close()
    monkeypatch.setenv("SNOW_REELS_DB", str(p))
    c = cm.db()
    assert c.execute("select ts from files").fetchone()[0] is None


def test_add_needs_a_condition_and_valid_format(c):
    with pytest.raises(SystemExit):
        rules.add(c, "skip")
    with pytest.raises(SystemExit):
        rules.add(c, "skip", day="2/16")
    with pytest.raises(SystemExit):
        rules.add(c, "skip", time="6pm")
    with pytest.raises(SystemExit):
        rules.add(c, "maybe", day="2026-02-16")


def test_match_day_range_and_time(c):
    r = rules.get(c, rules.add(c, "skip", day="2026-02-10..2026-02-20", time="18:00-23:59"))
    assert rules.match(r, f(ts="18:30"))
    assert not rules.match(r, f(ts="17:59"))
    assert not rules.match(r, f(day="2026-02-21", ts="19:00"))
    assert not rules.match(r, f(ts=None)), "沒有拍攝時間的檔案不算符合時段"


def test_match_time_across_midnight(c):
    r = rules.get(c, rules.add(c, "skip", time="22:00-02:00"))
    assert rules.match(r, f(ts="23:10")) and rules.match(r, f(ts="01:30"))
    assert not rules.match(r, f(ts="12:00"))


def test_match_dir_name_place(c):
    assert rules.match(rules.get(c, rules.add(c, "skip", dir="旅行")), f(path="/v/2025_旅行/others/VID_1.mp4"))
    assert not rules.match(rules.get(c, rules.add(c, "skip", dir="旅行")), f(path="/v/旅行團.mp4")), "資料夾只比對資料夾，不比對檔名"
    assert rules.match(rules.get(c, rules.add(c, "skip", name="img_3285")), f(path="/v/IMG_3285.MOV"))
    assert rules.match(rules.get(c, rules.add(c, "only", place="雪場A")), f())
    assert not rules.match(rules.get(c, rules.add(c, "only", place="雪場A")), f(gps=(40.0, 10.0)))
    assert rules.match(rules.get(c, rules.add(c, "skip", place="elsewhere")), f(gps=(40.0, 10.0)))
    assert rules.match(rules.get(c, rules.add(c, "skip", place="nogps")), f(gps=None))
    assert not rules.match(rules.get(c, rules.add(c, "skip", place="nogps")), f())


def test_unknown_place_is_rejected(c):
    with pytest.raises(SystemExit):
        rules.add(c, "only", place="白馬")


def test_all_conditions_must_hold(c):
    r = rules.get(c, rules.add(c, "skip", day="2026-02-16", dir="others"))
    assert not rules.match(r, f(path="/v/main/IMG_1.MOV"))
    assert rules.match(r, f(path="/v/others/IMG_1.MOV"))


def test_skip_applies_to_scanned_files_and_drops_candidates(c):
    put(c, "/v/a.mov", status="ok")
    c.execute("insert into cands(path,kind,type,day,t0,dur) values('/v/a.mov','phone','ride','2026-02-16',1,3)")
    rules.add(c, "skip", day="2026-02-16")
    n = rules.apply(c)
    assert st(c, "/v/a.mov") == "skip" and n["skip"] == 1
    assert c.execute("select count(*) from cands").fetchone()[0] == 0


def test_must_waits_for_confirmation(c):
    for p, s in [("/v/n.mov", "notski"), ("/v/u.mov", "unsure"), ("/v/e.mov", "elsewhere"), ("/v/d.mov", "dup"), ("/v/k.mov", "ok")]:
        put(c, p, status=s)
    rules.add(c, "must", day="2026-02-16")
    rules.apply(c)
    assert [st(c, p) for p in ["/v/n.mov", "/v/u.mov", "/v/e.mov"]] == ["must"] * 3
    assert st(c, "/v/d.mov") == "dup", "重複檔不拉回來"
    assert st(c, "/v/k.mov") == "ok", "已掃描的不用重來"


def test_skip_beats_must_and_manual_skip_stays(c):
    put(c, "/v/a.mov", status="notski")
    put(c, "/v/b.mov", status="skip", day="2026-03-01")
    rules.add(c, "must", day="2026-02-16")
    rules.add(c, "must", day="2026-03-01")
    rules.add(c, "skip", name="a.mov")
    rules.apply(c)
    assert st(c, "/v/a.mov") == "skip"
    assert st(c, "/v/b.mov") == "skip"


def test_only_limits_scope_without_changing_status(c):
    assert rules.in_scope(c, f()) and rules.scope_text(c) == ""
    rules.add(c, "only", day="2026-01-09")
    rules.add(c, "only", day="2026-02-15")
    put(c, "/v/a.mov")
    rules.apply(c)
    assert st(c, "/v/a.mov") == "resort"
    assert not rules.in_scope(c, f(day="2026-02-16"))
    assert rules.in_scope(c, f(day="2026-02-15")) and rules.in_scope(c, f(day="2026-01-09"))
    assert "2026-01-09" in rules.scope_text(c) and "2026-02-15" in rules.scope_text(c)


def test_remove_rule(c):
    i = rules.add(c, "only", day="2026-01-09")
    rules.remove(c, [i])
    assert rules.scope_text(c) == "" and rules.all_rules(c) == []


def test_needs_ts(c):
    assert not rules.needs_ts(c)
    rules.add(c, "skip", time="18:00-23:59")
    assert rules.needs_ts(c)


def test_shooting_time_is_local_not_utc():
    import scan

    assert scan.ts_of({"DateTimeOriginal": "2026:02:16 18:30:12+09:00", "CreateDate": "2026:02:16 09:30:12"}) == "18:30"
    assert scan.ts_of({"CreationDate": "2026:02:16 07:05:00+09:00"}) == "07:05"
    assert scan.ts_of({"CreateDate": "2026:02:16 09:30:12"}) is None, "CreateDate 是 UTC，不用"
    assert scan.x5_ts("LRV_20260215_101530_01_001.lrv") == "10:15"
    assert scan.x5_ts("other.lrv") is None

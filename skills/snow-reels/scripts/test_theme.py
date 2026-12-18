"""照主題挑：列出要分析的檔案、把語意挑片的結果寫成 theme 候選"""
from argparse import Namespace
from pathlib import Path

import pytest

import common as cm
import pick
import rules
import theme

RESORT = (45.0, 6.0)


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("SNOW_REELS_DB", str(tmp_path / "catalog.sqlite"))
    monkeypatch.setitem(cm.CFG, "areas", [{"name": "雪場A", "lat": RESORT[0], "lon": RESORT[1], "km": 15}])
    monkeypatch.setitem(cm.CFG, "exclude", ["私人資料夾"])
    c = cm.db()
    rules.ensure(c)
    return c


def put(c, path, status="ok", kind="phone", day="2026-02-16", ts="10:00", dur=20.0, size=1):
    c.execute("insert into files(path,size,kind,day,dur,hlg,status,lat,lon,cam,ts) values(?,?,?,?,?,?,?,?,?,?,?)",
              (path, size, kind, day, dur, 0, status, None, None, "", ts))


def test_videos_skip_copies_and_unusable(c):
    for p, s in [("/v/ok.mov", "ok"), ("/v/resort.mov", "resort"), ("/v/else.mov", "elsewhere"), ("/v/nogps.mov", "nogps"),
                 ("/v/notski.mov", "notski"), ("/v/dup.mov", "dup"), ("/v/live.mov", "live"), ("/v/short.mov", "short"),
                 ("/v/export.mov", "export"), ("/v/skip.mov", "skip"), ("/v/私人資料夾/a.mov", "ok")]:
        put(c, p, s)
    put(c, "/360/LRV_20260216_100000_01_001.lrv", "ok", kind="x5")
    put(c, "/v/old.mov", "ok", day="2025-11-30")
    got = {Path(x["path"]).name: x["kind"] for x in theme.videos(c, "2025-12-01", "2026-04-30")}
    assert set(got) == {"ok.mov", "resort.mov", "else.mov", "nogps.mov", "notski.mov", "LRV_20260216_100000_01_001.lrv"}
    assert got["LRV_20260216_100000_01_001.lrv"] == "x5"


def test_videos_follow_rules(c):
    put(c, "/v/a.mov", day="2026-02-16")
    put(c, "/v/b.mov", day="2026-03-14")
    put(c, "/v/c.mov", day="2026-01-09")
    rules.add(c, "skip", day="2026-02-16")
    rules.add(c, "only", day="2026-02-01..2026-03-31")
    rules.apply(c)
    assert [Path(x["path"]).name for x in theme.videos(c, "2025-12-01", "2026-04-30")] == ["b.mov"]


def test_photos_walk_months_dedupe_and_rules(c, tmp_path, monkeypatch):
    root = tmp_path / "photos"
    for rel in ["2026/02/IMG_1.HEIC", "2026/02/IMG_2.JPG", "2026/02/copy_of_1.HEIC", "2026/02/note.txt",
                "2026/03/IMG_3285.HEIC", "2026/05/IMG_9.HEIC", "2026/02/._IMG_1.HEIC", "2026/02/私人資料夾/x.jpg"]:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"x" * (2 if "copy" in rel or "IMG_1" in rel else 3))
    meta = {
        "IMG_1.HEIC": "2026:02:16 10:00:01+09:00", "copy_of_1.HEIC": "2026:02:16 10:00:01+09:00",
        "IMG_2.JPG": "2026:02:16 21:00:00+09:00", "IMG_3285.HEIC": "2026:03:14 15:00:00+09:00",
    }

    def fake(paths):
        return [{"SourceFile": p, "DateTimeOriginal": meta[Path(p).name]} for p in paths if Path(p).name in meta]

    monkeypatch.setattr(theme.scan, "meta", fake)
    rules.add(c, "skip", name="IMG_3285")
    got = theme.photos(c, [root], "2025-12-01", "2026-04-30")
    assert sorted(Path(x["path"]).name for x in got) == ["IMG_1.HEIC", "IMG_2.JPG"], "重複、範圍外、._ 檔、規則排除、exclude 都不列"
    assert {x["kind"] for x in got} == {"photo"}
    assert {x["day"] for x in got} == {"2026-02-16"}


def test_photo_time_rule(c, tmp_path, monkeypatch):
    root = tmp_path / "p"
    (root / "2026/02").mkdir(parents=True)
    for n in ("a.HEIC", "b.HEIC"):
        (root / "2026/02" / n).write_bytes(n.encode())
    ts = {"a.HEIC": "2026:02:16 12:00:00", "b.HEIC": "2026:02:16 19:30:00"}
    monkeypatch.setattr(theme.scan, "meta", lambda ps: [{"SourceFile": p, "DateTimeOriginal": ts[Path(p).name]} for p in ps])
    rules.add(c, "skip", day="2026-02-16", time="18:00-23:59")
    assert [Path(x["path"]).name for x in theme.photos(c, [root], "2026-02-01", "2026-02-28")] == ["a.HEIC"]


def test_add_makes_theme_candidates_once(c, monkeypatch):
    put(c, "/v/a.mov", status="ok", dur=30)
    put(c, "/v/b.mov", status="elsewhere", dur=10)
    monkeypatch.setattr(theme, "hlg_of", lambda p: 1)
    hits = [{"path": "/v/a.mov", "t": 10.0, "score": 0.3}, {"path": "/v/b.mov", "t": 0.5, "score": 0.29}, {"path": "/v/zz.mov", "t": 1, "score": 0.2}]
    ids = theme.add(c, hits, bad=[])
    assert len(ids) == 2, "資料庫沒有的檔案不加"
    rows = {r["path"]: r for r in c.execute("select * from cands where type='theme'")}
    assert rows["/v/a.mov"]["t0"] == pytest.approx(10 - cm.WIN / 2) and rows["/v/a.mov"]["dur"] == cm.WIN
    assert rows["/v/b.mov"]["t0"] == 0, "不超出開頭"
    assert c.execute("select hlg from files where path='/v/b.mov'").fetchone()[0] == 1, "沒掃描過的補上 HLG"
    assert theme.add(c, hits, bad=[]) == ids, "同一刻再加一次拿到同一個編號"


def test_add_skips_ranges_marked_no(c, monkeypatch):
    put(c, "/v/a.mov", dur=60)
    monkeypatch.setattr(theme, "hlg_of", lambda p: 0)
    bad = [{"path": "/v/a.mov", "t0": 5, "t1": 15}]
    assert theme.add(c, [{"path": "/v/a.mov", "t": 10, "score": 0.3}], bad=bad) == []
    assert len(theme.add(c, [{"path": "/v/a.mov", "t": 40, "score": 0.3}], bad=bad)) == 1


def test_theme_only_when_asked(c, monkeypatch):
    put(c, "/v/a.mov", dur=30)
    put(c, "/v/b.mov", status="resort", dur=30)
    c.execute("insert into cands(path,kind,type,day,t0,dur,h,me,sharp,steady,action,air,air_t,fall,snow,board) values('/v/a.mov','phone','ride','2026-02-16',1,3,0.3,1,1,1,1,0,0,0,1,1)")
    monkeypatch.setattr(theme, "hlg_of", lambda p: 0)
    [i] = theme.add(c, [{"path": "/v/b.mov", "t": 5, "score": 0.3}], bad=[])
    base = Namespace(lock={}, ban=[], only=[], since=None, until=None, picks=None, anyone=True)
    assert [r["type"] for r in pick.load(c, base)] == ["ride"], "自動排版不會混進 theme"
    got = pick.load(c, Namespace(**{**vars(base), "lock": {0: i}}))
    assert {r["id"] for r in got} >= {i}, "指定了就用，即使檔案還沒掃描"

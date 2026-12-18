import clips


def row(i, tags, who="我", rate="可用", note="", day="2026-01-02"):
    return {"id": i, "path": f"/x/{i}.mov", "kind": "手機", "day": day, "t0": 1.0, "t1": 2.0, "who": who, "tags": tags.split(), "note": note, "rate": rate, "used": []}


R = [row("K001", "夜晚 滑行"), row("K002", "邊坡 夜晚", rate="推薦"), row("K003", "邊坡 藍天"), row("K004", "跳台", rate="不要", note="板頭先落地")]


def ids(*w, every=False):
    return [r["id"] for r in clips.find(R, w, every)]


def test_all_words_must_match_and_best_first():
    assert ids("夜晚") == ["K002", "K001"]
    assert ids("夜晚", "邊坡") == ["K002"]


def test_synonyms():
    assert ids("晚上", "側坡") == ["K002"]


def test_rejected_hidden_unless_asked():
    assert ids("跳台") == []
    assert ids("跳台", every=True) == ["K004"]


def test_note_and_file_searchable():
    assert ids("板頭", every=True) == ["K004"]
    assert ids("k003.mov") == ["K003"]

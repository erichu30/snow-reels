"""其他 360 相機（全景影片）：方向換算、設定相容、相機選擇、沒有 360 時略過"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import common as cm
import pano

HERE = Path(__file__).resolve().parent


def dot(w=1024, h=512, u=700, v=300):
    im = np.zeros((h, w, 3), np.uint8)
    im[v - 6 : v + 7, u - 6 : u + 7] = (0, 0, 255)
    im[v - 6 : v + 7, u + 30 : u + 43] = (0, 255, 0)  # 紅點右邊放綠點，檢查左右沒有顛倒
    return im


def test_direction_and_lookup_agree():
    import reframe as rf

    im = dot()
    d = pano.direction(700, 300, 1024, 512)
    assert abs(np.linalg.norm(d) - 1) < 1e-9
    w, h = 90, 160
    v = pano.lookup(im, rf.rays(w, h, 60) @ rf.view_matrix(d).T.astype(np.float32), w, h)
    c = v[h // 2 - 2 : h // 2 + 3, w // 2 - 2 : w // 2 + 3].reshape(-1, 3).mean(0)
    assert c[2] > 200 and c[1] < 60, "正中央要是紅點"
    g = np.argwhere(v[..., 1] > 200)
    assert len(g) and g[:, 1].mean() > w / 2, "全景畫面右邊的東西，在視角裡也要在右邊"


def test_lookup_wraps_behind():
    import reframe as rf

    im = np.zeros((512, 1024, 3), np.uint8)
    im[294:307, :6] = im[294:307, -6:] = (0, 0, 255)  # 紅點跨過最左和最右的接縫（正後方）
    d = pano.direction(0, 300, 1024, 512)
    v = pano.lookup(im, rf.rays(64, 64, 40) @ rf.view_matrix(d).T.astype(np.float32), 64, 64)
    assert v[30:34, 30:34, 2].mean() > 200


def test_kinds():
    assert cm.is360("x5") and cm.is360("pano") and not cm.is360("phone")
    assert cm.is360({"kind": "pano"})
    assert cm.kind360("/a/LRV_20260101_120000_01_001.lrv") == "x5"
    assert cm.kind360("/a/VID_20260101_120000_00_001.insv") == "x5"
    assert cm.kind360("/a/360_0001.mp4") == "pano"


def run_settings(tmp_path, user):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(user))
    code = "import json, common as cm; print(json.dumps({k: cm.CFG.get(k, '沒有') for k in ('360_roots', 'cam360', 'x5_roots')}))"
    r = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=os.environ | {"SNOW_REELS_CONFIG": str(cfg)}, capture_output=True, text=True, check=False)
    return r


def test_old_config_still_works(tmp_path):
    r = run_settings(tmp_path, {"x5_roots": ["/360"]})
    assert json.loads(r.stdout) == {"360_roots": ["/360"], "cam360": "x5", "x5_roots": "沒有"}


def test_new_config_defaults_to_other_camera(tmp_path):
    assert json.loads(run_settings(tmp_path, {"360_roots": ["/360"]}).stdout)["cam360"] == "other"
    assert json.loads(run_settings(tmp_path, {}).stdout)["360_roots"] == []


def test_unknown_camera_is_explained(tmp_path):
    r = run_settings(tmp_path, {"cam360": "gopro"})
    assert r.returncode and "不認得" in r.stderr


def test_camera_words():
    import start

    assert start.camera("X5") == start.camera("Insta360 X5") == "x5"
    assert start.camera("其他") == start.camera("other") == "other"
    with pytest.raises(argparse.ArgumentTypeError):
        start.camera("gopro")


def test_init_moves_old_key(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"x5_roots": [str(tmp_path)]}))
    env = os.environ | {"SNOW_REELS_CONFIG": str(cfg)}
    subprocess.run([sys.executable, "start.py", "init", "--max360", "4"], cwd=HERE, env=env, capture_output=True, check=True)
    d = json.loads(cfg.read_text())
    assert d["360_roots"] == [str(tmp_path)] and d["cam360"] == "x5" and "x5_roots" not in d
    subprocess.run([sys.executable, "start.py", "init", "--360", str(tmp_path), "--camera", "其他"], cwd=HERE, env=env, capture_output=True, check=True)
    assert json.loads(cfg.read_text())["cam360"] == "other"


def test_scan_360_without_folders_just_skips(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"data": str(tmp_path), "catalog": str(tmp_path / "c.sqlite")}))
    env = os.environ | {"SNOW_REELS_CONFIG": str(cfg)}
    for cmd in ("360", "x5"):
        r = subprocess.run([sys.executable, "scan.py", cmd], cwd=HERE, env=env, capture_output=True, text=True, check=False)
        assert r.returncode == 0 and "略過" in r.stdout


def test_is_pano(tmp_path):
    for name, size in (("eq.mp4", "2048x1024"), ("flat.mp4", "1920x1080")):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=gray:s={size}:r=30:d=0.5", "-pix_fmt", "yuv420p", str(tmp_path / name)], check=True)
    assert pano.is_pano(tmp_path / "eq.mp4")
    assert not pano.is_pano(tmp_path / "flat.mp4")
    assert not pano.is_pano(tmp_path / "missing.mp4")


def test_x5_single_lens_is_normal_video(tmp_path, monkeypatch):
    """X5 單鏡頭模式錄的：原始檔是 VID_…_00_….mp4，要當一般影片，不能當 360 拼接"""
    import scan

    d = tmp_path / "360"
    d.mkdir()
    names = ("LRV_20260104_115405_01_132.lrv", "VID_20260104_115405_00_132.mp4", "LRV_20260105_100000_01_140.lrv", "VID_20260105_100000_00_140.insv", "LRV_20260106_090000_01_150.lrv", "VID_20260106_090001_00_150.mp4")
    for n in names:
        (d / n).write_bytes(b"x" * 10)
    monkeypatch.setenv("SNOW_REELS_DB", str(tmp_path / "c.sqlite"))
    monkeypatch.setitem(cm.CFG, "360_roots", [str(d)])
    monkeypatch.setitem(cm.CFG, "cam360", "x5")
    monkeypatch.setitem(cm.CFG, "exclude", [])
    monkeypatch.setattr(scan, "settled", lambda f: True)
    c = cm.db()
    lrv, gone = str(d / names[0]), str(d / names[4])
    c.execute("insert into files(path,size,kind,day,dur,hlg,status) values(?,10,'x5','2026-01-04',0,0,'ok')", (lrv,))
    c.execute("insert into files(path,size,kind,day,dur,hlg,status) values(?,10,'x5','2026-01-06',0,0,'skip')", (gone,))
    c.execute("insert into cands(path,kind,type,day,t0,dur) values(?,'x5','ride','2026-01-04',0,4)", (lrv,))
    c.commit()
    scan.cmd_360(c, argparse.Namespace(args=[]))
    rows = {Path(r["path"]).name: (r["kind"], r["status"], r["ts"]) for r in c.execute("select path, kind, status, ts from files")}
    assert rows == {
        "VID_20260104_115405_00_132.mp4": ("phone", "approved", "11:54"),
        "LRV_20260105_100000_01_140.lrv": ("x5", "approved", "10:00"),
        "VID_20260106_090001_00_150.mp4": ("phone", "skip", "09:00"),
    }
    assert not c.execute("select 1 from cands where path=?", (lrv,)).fetchall(), "舊的 360 候選要清掉"

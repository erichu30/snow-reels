"""安裝與升級：舊的資料夾沿用、設定捷徑壞掉時說明、找得到 ffmpeg"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def py(code, home, cfg, cwd=HERE, path=None):
    env = os.environ | {"HOME": str(home), "SNOW_REELS_CONFIG": str(cfg)} | ({"PATH": path} if path else {})
    return subprocess.run([sys.executable, *code], cwd=cwd, env=env, capture_output=True, text=True, check=False)


def data_dir(tmp_path, user):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(user))
    r = py(["-c", "import common as cm; print(cm.CFG['data'])"], tmp_path, cfg)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_old_default_data_folder_is_kept(tmp_path):
    (tmp_path / "ski-reels").mkdir()
    assert data_dir(tmp_path, {}) == "~/ski-reels"


def test_new_default_data_folder(tmp_path):
    assert data_dir(tmp_path, {}) == "~/snow-reels"
    (tmp_path / "ski-reels").mkdir()
    (tmp_path / "snow-reels").mkdir()
    assert data_dir(tmp_path, {}) == "~/snow-reels"


def test_own_data_folder_wins(tmp_path):
    (tmp_path / "ski-reels").mkdir()
    assert data_dir(tmp_path, {"data": "/elsewhere"}) == "/elsewhere"


def test_broken_config_link_is_explained(tmp_path):
    link = tmp_path / ".config/snow-reels"
    link.parent.mkdir()
    link.symlink_to(tmp_path / "moved-away")
    cfg = link / "config.json"
    r = py(["start.py", "init", "--camera", "x5"], tmp_path, cfg)
    assert r.returncode and "壞掉的捷徑" in r.stderr and "Traceback" not in r.stderr
    r = py(["start.py", "check"], tmp_path, cfg)
    assert "壞掉的捷徑" in r.stdout


@pytest.mark.skipif(not any(Path(d, "ffmpeg").is_file() for d in ("/opt/homebrew/bin", "/usr/local/bin", Path.home() / ".pixi/bin")),
                    reason="這台沒有 Homebrew 或 pixi 的 ffmpeg")
def test_x5_tools_find_ffmpeg_without_path(tmp_path):
    code = "import shutil, reframe; print(shutil.which('ffmpeg') or '')"
    r = py(["-c", code], Path.home(), tmp_path / "none.json", cwd=HERE / "x5", path="/usr/bin:/bin")
    assert r.returncode == 0 and r.stdout.strip(), r.stderr

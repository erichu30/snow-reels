"""讓 ffmpeg、exiftool 找得到：Homebrew 沒加進 PATH、或用 pixi 裝的（見 references/setup.md 第 1 節）

接在 PATH 最後：使用者自己 PATH 裡的版本優先，其次 Homebrew，最後 pixi。
x5 底下的工具單獨執行時也會載入這裡（透過 reframe）。"""
import os
from pathlib import Path

EXTRA = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path.home() / ".pixi/bin")
for _d in EXTRA:
    _now = os.environ.get("PATH", "").split(os.pathsep)
    if _d.is_dir() and str(_d) not in _now:
        os.environ["PATH"] = os.pathsep.join([*filter(None, _now), str(_d)])

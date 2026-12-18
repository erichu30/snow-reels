"""單段 360 輸出：顏色標記正確、聲音和畫面等長"""
import json
import subprocess

import numpy as np
import pytest

import common as cm
import cut360

RGB = (92, 149, 193)  # 實際的天空色


def test_finish_keeps_colour_and_length(tmp_path):
    base, out = tmp_path / "b.mov", tmp_path / "o.mov"
    # 和 render.x5 的輸出一樣：沒標記、bt601 編碼，聲音多 0.1 秒
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=0x%02x%02x%02x:s=1080x1920:r=30:d=0.5,format=bgr24" % RGB, "-f", "lavfi", "-i", "sine=d=0.6:r=48000", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "8", "-c:a", "pcm_s16le", str(base)], check=True)
    cut360.finish(base, out, 15)
    q = {s["codec_type"]: s for s in json.loads(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_streams", "-of", "json", str(out)], capture_output=True, text=True, check=True).stdout)["streams"]}
    v = q["video"]
    assert (v["color_space"], v["color_primaries"], v["color_transfer"], v["color_range"], int(v["nb_read_packets"])) == ("bt709", "bt709", "bt709", "tv", 15)
    assert float(q["audio"]["duration"]) == pytest.approx(0.5, abs=0.01)

    def read(p, m):
        f = next(iter(cm.raw(p, f"scale=in_color_matrix={m}:in_range=tv,format=bgr24", 1080, 1920)))
        return np.median(f.reshape(-1, 3), 0)

    want = read(base, "bt601")
    assert np.abs(read(base, "bt709") - want).max() >= 4  # 不轉換就會偏色
    assert np.abs(read(out, "bt709") - want).max() <= 1


def test_lrv_accepts_both_names_and_rejects_others(tmp_path):
    f = tmp_path / "LRV_20260102_030405_01_001.lrv"
    f.touch()
    assert cut360.lrv(str(tmp_path / "VID_20260102_030405_00_001.insv")) == f
    assert cut360.lrv(str(f)) == f
    with pytest.raises(SystemExit):
        cut360.lrv(str(tmp_path / "IMG_1234.MOV"))


def test_framing_keeps_auto_and_turns_right():
    import sys

    sys.path.insert(0, str(cut360.rd.X5))
    import reframe as rf

    v = {"scale": 0.8, "y": 0.6, "hfov_max": 168}
    assert rf.framing(v, 120, 1080, 1920) == (*rf.open_view(120, 1080, 1920, **v), 0.0)
    h, t, y = rf.framing({"yaw": 30, "tilt": 10, "hfov": 110}, 150, 1080, 1920)
    assert (h, round(np.rad2deg(t), 6), round(np.rad2deg(y), 6)) == (110, 10, 30)
    hd = np.array([[0.0, 1.0]])
    hd = hd * np.cos(y) + np.c_[hd[:, 1], -hd[:, 0]] * np.sin(y)
    assert rf.view_matrix([0, 1, 0])[:, 0] @ np.r_[hd[0], 0] > 0.49  # 畫面右方

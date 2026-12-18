"""快閃版：用假照片和假影片從頭跑一遍（不需要真的素材，也不需要 Edits）"""
import json
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
PY = [sys.executable, str(HERE / "flash.py")]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    t = tmp_path_factory.mktemp("flash")
    media = t / "media"
    (media / "私密").mkdir(parents=True)
    for i, (rgb, name) in enumerate((((40, 120, 220), "a.mov"), ((220, 200, 60), "b.mov"))):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=0x{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}:s=1920x1080:r=30:d=4", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4",
                        "-filter_complex", f"[0][1]overlay=100+{i * 300}:100", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(media / name)], check=True)
    photos = [("p1.jpg", 60, (36.70, 137.80), "Apple"), ("p2.jpg", 200, (36.71, 137.81), "Apple"), ("p3.jpg", 120, None, "Apple"),
              ("far.jpg", 90, (25.0, 121.5), "Apple"), ("shot.png", 150, None, None), ("私密/x.jpg", 90, (36.7, 137.8), "Apple")]
    for name, v, gps, make in photos:
        im = np.full((900, 1600, 3), v, np.uint8)
        cv2.circle(im, (1100, 450), 200, (0, 0, 255), -1)
        cv2.imwrite(str(media / name), im)
        tags = ["-DateTimeOriginal=2026:01:10 10:00:00"] + ([f"-Make={make}", "-Model=iPhone"] if make else [])
        tags += [f"-GPSLatitude={gps[0]}", "-GPSLatitudeRef=N", f"-GPSLongitude={gps[1]}", "-GPSLongitudeRef=E"] if gps else []
        subprocess.run(["exiftool", "-q", "-overwrite_original", *tags, str(media / name)], check=True)
    subprocess.run(["sips", "-s", "format", "heic", str(media / "p3.jpg"), "--out", str(media / "p3.heic")], check=True, capture_output=True)
    (media / "p3.jpg").unlink()
    cfg = t / "config.json"
    cfg.write_text(json.dumps({"data": str(t / "data"), "movies": str(t / "movies"), "phone_roots": [str(media)], "exclude": ["私密"],
                               "areas": [{"name": "測試雪場", "lat": 36.7, "lon": 137.8, "km": 15}], "yolo": str(t / "沒有模型.pt")}))
    return t, os.environ | {"SNOW_REELS_CONFIG": str(cfg)}


def run(env, *a):
    r = subprocess.run([*PY, *a], env=env[1], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def count(p):
    return int(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(p)],
                              capture_output=True, text=True, check=True).stdout.strip().strip(","))


def test_flow(env):
    t, _ = env
    d = t / "data/快閃/測試"
    out = run(env, "beats", "測試", "--t0", "10", "--beats", *[f"{10.5 + 0.7 * k:.2f}" for k in range(10)], "--song", "測試歌")
    assert "10 拍" in out
    run(env, "photos", "測試", "2026-01", "2026-01")
    ps = json.loads((d / "photos.json").read_text())
    st = {Path(p["path"]).name: p["status"] for p in ps}
    assert st == {"p1.jpg": "resort", "p2.jpg": "resort", "p3.heic": "nogps", "far.jpg": "elsewhere", "shot.png": "screen"}  # 私密資料夾不列
    ids = {Path(p["path"]).name: p["id"] for p in ps}
    run(env, "mark", "測試", f"要：{ids['p1.jpg']} {ids['p2.jpg']}", "不要", str(ids["p3.heic"]))
    run(env, "thumbs", "測試")
    assert (d / "index.html").is_file() and (d / "sheet_01.jpg").is_file()
    assert sorted(int(f.stem) for f in (d / "縮圖").glob("*.jpg")) == sorted([ids["p1.jpg"], ids["p2.jpg"]])  # 標不要的不做縮圖

    tl = {"end": 17.5, "shots": {
        "openA": {"file": str(t / "media/a.mov"), "t": 0.5},
        "openB": {"file": str(t / "media/b.mov"), "t": 1.0, "zoom": [1.0, 1.2]},
        "p1": {"photo": ids["p1.jpg"]}, "p2": {"photo": ids["p2.jpg"]}, "p3": {"photo": str(t / "media/p3.heic"), "x": 0.2},
        "long": {"file": str(t / "media/a.mov"), "t": 1.5}},
        "sections": [
            {"name": "開場", "items": [{"beats": ["start", 0], "shots": ["openA"]}, {"beats": 0, "shots": ["openB"]}]},
            {"name": "快閃", "sort": True, "items": [{"beats": 1, "shots": ["p2", "p1", "p3"]}, {"beats": [2, 4], "shots": ["long"]}]},
            {"name": "收尾", "items": [{"beats": [4, "end"], "shots": ["p1"]}]}]}
    (d / "timeline.json").write_text(json.dumps(tl, ensure_ascii=False))
    out = run(env, "check", "測試")
    assert "225 格" in out  # (17.5 − 10) × 30
    run(env, "sort", "測試")
    assert (d / "timeline.bak.json").is_file()
    run(env, "draft", "測試")
    assert count(d / "草稿/_joined.mp4") == 225
    assert count(d / "草稿/01_開場.mp4") == round(1.2 * 30) + 6
    run(env, "render", "測試", "--look", "snow-contrast")
    m = t / "movies/snow-reels_測試"
    assert count(m / "_joined.mp4") == 225
    assert sum(count(f) - 6 for f in m.glob("0*.mp4")) == 225
    q = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,color_space,color_transfer", "-of", "csv=p=0", str(m / "02_快閃.mp4")],
                       capture_output=True, text=True, check=True).stdout.strip()
    assert q == "1080,1920,bt709,bt709"
    r = subprocess.run([*PY, "render", "測試", "--look", "snow-contrast"], env=env[1], capture_output=True, text=True, check=False)
    assert r.returncode and "已存在" in r.stderr


def test_errors(env):
    t, _ = env
    d = t / "data/快閃/錯誤"
    run(env, "beats", "錯誤", "--t0", "0", "--beats", "0.5", "1", "1.5", "2", "2.5")
    tl = {"shots": {"a": {"file": str(t / "media/a.mov")}}, "sections": [{"name": "x", "items": [{"beats": 0, "shots": ["a"]}, {"beats": 2, "shots": ["a", "b"]}]}]}
    (d / "timeline.json").write_text(json.dumps(tl))
    r = subprocess.run([*PY, "check", "錯誤"], env=env[1], capture_output=True, text=True, check=False)
    assert r.returncode and "b 不在 shots" in r.stderr and "從 0 格開始" in r.stderr and "卻從" in r.stderr
    r = subprocess.run([*PY, "mark", "錯誤", "1", "2"], env=env[1], capture_output=True, text=True, check=False)
    assert r.returncode and "先寫「要」" in r.stderr

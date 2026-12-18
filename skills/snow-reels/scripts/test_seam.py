"""360 手部接縫：鎖住「正式輸出一定用加強接縫」和幾個踩過的坑"""
import ast
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import common as cm

sys.path.insert(0, str(cm.HERE / "x5"))
import reframe as rf  # noqa: E402
import seam  # noqa: E402
import stitch as sx  # noqa: E402

S, W, H = 960, 270, 480
P0 = np.zeros(sx.NPHI, np.float32)
G0 = np.zeros((sx.NPHI, 3), np.float32)


def eyes(color=90):
    return [np.full((S, S, 3), color, np.uint8) for _ in range(2)]


def paint(im, flip, inside, color):
    """把 (極角 θ, 方位角 φ) 符合 inside 的魚眼像素塗色"""
    t, p = np.meshgrid(np.deg2rad(np.arange(80, 100, 0.05)), np.deg2rad(np.arange(0, 360, 0.1)), indexing="ij")
    d = np.stack([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)], -1)
    u, v = sx._proj(d, S, flip)
    m = inside(np.rad2deg(t), np.rad2deg(p))
    im[np.clip(np.round(v[m]).astype(int), 0, S - 1), np.clip(np.round(u[m]).astype(int), 0, S - 1)] = color


def view(phi):
    """鏡頭正對接縫上方位角 phi 的取景"""
    f = np.array([np.cos(np.deg2rad(phi)), np.sin(np.deg2rad(phi)), 0.0])
    return rf.rays(W, H, 60), rf.view_matrix(f)


def path_of(a, b, n=3):
    return seam.seam_path([seam.seam_cost(a, b, P0, G0)] * n)[0]


def test_final_uses_enhanced_seam():
    """final.py 若改回 stitch.sample，手上的接縫會再變明顯"""
    t = ast.parse((cm.HERE / "x5/final.py").read_text())
    calls = {f"{c.func.value.id}.{c.func.attr}" for c in ast.walk(t) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)}
    assert {"seam.seam_cost", "seam.seam_path", "seam.sample"} <= calls
    assert "sx.sample" not in calls


def test_seam_moves_around_mismatch():
    """只有一顆鏡頭看到的東西壓在固定接縫上時，接縫要繞開"""
    a, b = eyes()
    paint(a, False, lambda t, p: (t > 89) & (p > 10) & (p < 30), 255)
    q = path_of(a, b)
    ray, cv = view(20)
    old = sx.sample(a, b, ray, cv, W, H, P0, G0)
    new = seam.sample(a, b, ray, cv, W, H, P0, G0, q, stick=False)
    assert old.max() > 180
    assert new.max() < 130


def test_threads_agree():
    """光流物件跨執行緒共用會算出壞畫面或當掉"""
    rng = np.random.default_rng(0)
    a, b = (np.repeat(np.repeat(rng.integers(0, 255, (S // 8, S // 8, 3), np.uint8), 8, 0), 8, 1) for _ in range(2))
    q = path_of(a, b)
    ray, cv = view(20)
    one = seam.sample(a, b, ray, cv, W, H, P0, G0, q)
    with ThreadPoolExecutor(6) as ex:
        for x in ex.map(lambda _: seam.sample(a, b, ray, cv, W, H, P0, G0, q), range(24)):
            assert np.abs(x.astype(int) - one).max() <= 1


def test_stick_spot_only_when_tracking_person():
    """手掌亮斑要補；拍風景（天燈、夜空）不能補，否則亮點會被抹掉"""
    a, b = eyes(25)
    for im, flip in ((a, False), (b, True)):
        paint(im, flip, lambda t, p: np.hypot(t - sx.SEAM, p - 90.5) < 1.2, 200)
    q = path_of(a, b)
    ray, cv = view(90.5)
    assert seam.sample(a, b, ray, cv, W, H, P0, G0, q, stick=True).max() < 90
    assert seam.sample(a, b, ray, cv, W, H, P0, G0, q, stick=False).max() > 150

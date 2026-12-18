"""X5 雙魚眼 -> 水平穩定的 9:16 畫面"""

import struct
import subprocess

import cv2
import numpy as np
import paths  # noqa: F401  # 單獨執行時也找得到 Homebrew／pixi 的 ffmpeg
from imu import load, records

# 感測器 -> 鏡頭（x 右、y 下、z 前），由 calib.py 求得後取整
R_CI = np.array([[0, 0, -1], [1, 0, 0], [0, -1, 0]], float)
INTERP = cv2.INTER_CUBIC
OFFSET_US = 170e3
HALF_FOV_R = np.deg2rad(100) / 1.035  # 魚眼圓半徑對應的角度


def skew(w):
    return np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])


def exp(w):
    a = np.linalg.norm(w)
    if a < 1e-12:
        return np.eye(3)
    k = skew(w / a)
    return np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k


def ortho(r):
    u, _, vt = np.linalg.svd(r)
    return u @ vt


def filt(acc, gyr, dt, up0=None, r0=None, gain=0.15):
    """互補濾波。回傳各步的 R_wc（世界 z 朝上）"""
    r = r0
    if r is None:
        z = up0 / np.linalg.norm(up0)
        x = np.cross([0, 1, 0] if abs(z[1]) < 0.9 else [1, 0, 0], z)
        x /= np.linalg.norm(x)
        r = np.array([x, np.cross(z, x), z])
    out = np.empty((len(acc), 3, 3))
    for i, (a, g) in enumerate(zip(acc, gyr, strict=True)):
        n = np.linalg.norm(a)
        corr = np.cross(a / max(n, 1e-6), r[2]) * gain * max(0, 1 - 2 * abs(n - 1))
        r = r @ exp((g + corr) * dt)
        if i % 50 == 0:
            r = ortho(r)
        out[i] = r
    return out


def orientation(path, step=5):
    """每 step ms 一筆的 (t_us, R_wc)；前後各濾一次取平均，減少轉彎離心力的影響"""
    t, acc, gyr, _, _ = load(path)
    m = len(t) // step
    a = (acc[: m * step] @ R_CI.T).reshape(m, step, 3).mean(1)
    g = (gyr[: m * step] @ R_CI.T).reshape(m, step, 3).mean(1)
    tt = t[: m * step].reshape(m, step).mean(1)
    dt = step / 1000
    up = a[:200].mean(0)
    f = filt(a, g, dt, up0=up)
    b = filt(a[::-1], -g[::-1], dt, r0=f[-1])[::-1]
    # 只平均「上方向」，航向沿用前向積分
    out = np.empty_like(f)
    for i in range(m):
        u = f[i][2] + b[i][2]
        u /= np.linalg.norm(u)
        v = np.cross(u, f[i][2])
        out[i] = f[i] @ exp(v).T if np.linalg.norm(v) > 1e-9 else f[i]
        if out[i][2] @ u < f[i][2] @ u - 1e-9:
            out[i] = f[i] @ exp(v)
    return tt, out, a, g


def frame0(path):
    pos, _ = records(path)[0x400]
    with open(path, "rb") as fh:
        fh.seek(pos)
        return struct.unpack("<Q", fh.read(8))[0] + OFFSET_US


def smooth(x, n):
    if n < 2:
        return x
    k = np.hanning(n + 2)[1:-1]
    k /= k.sum()
    p = np.pad(x, ((n, n), (0, 0)), mode="edge")
    return np.stack([np.convolve(p[:, j], k, "same")[n:-n] for j in range(x.shape[1])], 1)


def rays(w, h, hfov):
    """stereographic 投影的視線；視角座標 x 右、y 下、z 前"""
    f = (w / 2) / (2 * np.tan(np.deg2rad(hfov) / 4))
    u, v = np.meshgrid(np.arange(w) - w / 2 + 0.5, np.arange(h) - h / 2 + 0.5)
    r = np.hypot(u, v)
    th = 2 * np.arctan(r / (2 * f))
    s = np.sin(th) / np.maximum(r, 1e-6)
    return np.stack([u * s, v * s, np.cos(th)], -1).reshape(-1, 3).astype(np.float32)


def open_view(hfov, w, h, scale=0.8, y=0.6, hfov_max=168):
    """開闊取景：人物縮小到 scale 倍、放到畫面高度 y 處 → (新視角, 鏡頭上仰弧度)

    超過約 170 度地平線會彎成碗狀，所以設上限；本來就更廣的片段不會被拉近。
    """
    q = np.tan(np.deg2rad(hfov) / 4) / scale
    hf = max(hfov, min(np.rad2deg(4 * np.arctan(q)), hfov_max))
    f = (w / 2) / (2 * np.tan(np.deg2rad(hf) / 4))
    return float(hf), float(2 * np.arctan((y - 0.5) * h / (2 * f)))


def framing(view, hfov, w, h):
    """取景設定 → (視角度, 上仰弧度, 右轉弧度)

    {"yaw", "tilt", "hfov"}：取景頁調好的固定值，相對於追蹤到的人；否則照 open_view 自動取景。"""
    if "hfov" in view:
        return float(view["hfov"]), float(np.deg2rad(view["tilt"])), float(np.deg2rad(view["yaw"]))
    return *open_view(hfov, w, h, **view), 0.0


def view_matrix(fwd):
    """世界座標視線方向 -> R_wv，永遠保持水平"""
    z = fwd / np.linalg.norm(fwd)
    x = np.cross(z, [0, 0, 1.0])
    x /= np.linalg.norm(x)
    return np.stack([x, np.cross(z, x), z], 1)


def sample(left, right, ray, r_cv, w, h):
    """ray: 視角座標視線；r_cv: 視角 -> 鏡頭"""
    d = ray @ r_cv.T.astype(np.float32)
    size = left.shape[0]
    c = size / 2 - 0.5
    f = size / 2 / HALF_FOV_R
    z = d[:, 2]
    th = np.arccos(np.clip(np.abs(z), 0, 1))
    blend = np.clip(0.5 + z / 0.06, 0, 1)
    rho = np.hypot(d[:, 0], d[:, 1]) + 1e-6

    def pick(img, sx, theta):
        k = f * theta / rho
        mx = (c + sx * d[:, 0] * k).reshape(h, w).astype(np.float32)
        my = (c + d[:, 1] * k).reshape(h, w).astype(np.float32)
        return cv2.remap(img, mx, my, INTERP, borderMode=cv2.BORDER_REPLICATE)

    th_l = np.where(z > 0, th, np.pi - th)
    a = pick(left, 1, th_l)
    b = pick(right, -1, np.pi - th_l)
    m = blend.reshape(h, w, 1).astype(np.float32)
    return (a * m + b * (1 - m)).astype(np.uint8)


def directions(path, times_us, mode="rider", smooth_s=0.8, rate=15):
    """每個輸出影格的 (R_wc, 世界座標視線方向)"""
    tt, rs, a, g = orientation(path)
    idx = np.clip(np.searchsorted(tt, times_us), 0, len(tt) - 1)
    r = rs[idx]
    body = {"rider": [0, 0.80, 0.60], "forward": [0, 0.25, -1.0]}[mode]
    fwd = r @ (np.array(body) / np.linalg.norm(body))
    fwd = smooth(fwd, max(1, round(smooth_s * rate)))
    fwd /= np.linalg.norm(fwd, axis=1, keepdims=True)
    el = np.arcsin(np.clip(fwd[:, 2], -1, 1))
    el = np.clip(el + np.deg2rad(8), np.deg2rad(-35), np.deg2rad(15))
    hd = fwd[:, :2] / np.maximum(np.linalg.norm(fwd[:, :2], axis=1, keepdims=True), 1e-6)
    return r, np.c_[hd * np.cos(el)[:, None], np.sin(el)], (tt, a, g)


def writer(path, w, h, fps, crf=23):
    return subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{w}x{h}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            path,
        ],
        stdin=subprocess.PIPE,
    )

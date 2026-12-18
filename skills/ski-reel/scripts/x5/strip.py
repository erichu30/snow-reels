"""接縫帶展開：橫軸為繞鏡頭軸的方位角，縱軸為離左鏡頭軸的角度"""
import sys

import cv2
import numpy as np

NPHI, T0, T1, PPD = 2880, 78.0, 102.0, 8


def mei(th, s, size):
    """原廠 unified model（5376 畫布）→ 影格像素半徑"""
    m = np.sin(th) / (np.cos(th) + 2.0)
    r2 = m * m
    return 4279.0 * m * (1 + 0.1803 * r2 + 2.0913 * r2 * r2 - 3.316 * r2**3) * s * size / 5376


def rays():
    ph = np.arange(NPHI) / NPHI * 2 * np.pi
    th = np.deg2rad(np.arange(T0, T1, 1 / PPD))
    p, t = np.meshgrid(ph, th)
    return np.stack([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)], -1)


def project(d, size, s, c, flip):
    """d: 鏡頭座標視線；flip = 右（背面）鏡頭"""
    sx = -1 if flip else 1
    z = -d[..., 2] if flip else d[..., 2]
    th = np.arccos(np.clip(z, -1, 1))
    rho = np.hypot(d[..., 0], d[..., 1]) + 1e-9
    r = mei(th, s, size)
    return (size / 2 - 0.5 + c[0] + sx * d[..., 0] / rho * r).astype(np.float32), (size / 2 - 0.5 + c[1] + d[..., 1] / rho * r).astype(np.float32)


if __name__ == "__main__":
    out = []
    d = rays()
    for n in sys.argv[2:]:
        im = cv2.imread(f"raw/{n}.png")
        S = im.shape[0]
        for k, part in enumerate((im[:, :S], im[:, S:])):
            out.append(cv2.remap(part, *project(d, S, float(sys.argv[1]), (0, 0), k == 1), cv2.INTER_LINEAR))
        out.append(np.zeros((6, NPHI, 3), np.uint8))
    cv2.imwrite("strip.jpg", np.vstack(out))

"""調色核心：風格參數 → LUT → ffmpeg 濾鏡。snow-reels 也 import 這個檔"""
import json
import os
from pathlib import Path

import cv2
import numpy as np

# 沒有 Homebrew 時，ffmpeg、exiftool 用 pixi 裝在 ~/.pixi/bin（見 snow-reels 的 references/setup.md 第 1 節）。
# 接在 PATH 最後：有 Homebrew 版就用 Homebrew 的；沒重開終端機也找得到
_PIXI = Path.home() / ".pixi/bin"
if _PIXI.is_dir() and str(_PIXI) not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + str(_PIXI)

STYLES = Path(__file__).resolve().parent.parent / "styles"  # 內建
MINE = Path(os.environ.get("COLOR_STYLE_HOME") or "~/.config/color-style").expanduser() / "styles"  # 使用者自己存的；同名時用這裡的
HLG = Path(__file__).with_name("hlg.cube")
N = 41
_b, _g, _r = np.meshgrid(*[np.linspace(0, 1, N)] * 3, indexing="ij")
C = np.stack([_r, _g, _b], -1)
W = np.array([0.2126, 0.7152, 0.0722])
X = [0, 0.06, 0.2, 0.4, 0.6, 0.8, 0.92, 1]
NEUTRAL = np.array([0.78] * 3)  # 不做曝光／白平衡校正


def names():
    return sorted({p.stem for d in (STYLES, MINE) for p in d.glob("*.json")})


def find(name):
    return next((p for d in (MINE, STYLES) if (p := d / f"{name}.json").is_file()), None)


def load(name):
    p = find(name)
    if not p:
        raise SystemExit(f"沒有風格 {name}；現有：{'、'.join(names())}")
    return json.loads(p.read_text())["params"]


def snow(frames):
    """雪的中位色（RGB 0–1），用來統一各段的曝光與白平衡"""
    x = np.concatenate([cv2.resize(f, (270, 480), interpolation=cv2.INTER_AREA)[200:].reshape(-1, 3) for f in frames])[:, ::-1] / 255
    y, sat = x @ W, np.ptp(x, 1)
    m = (y > np.quantile(y, 0.45)) & (y < 0.985) & (sat < 0.22)
    return np.median(x[m], 0) if m.sum() > 500 else np.array([0.8] * 3)


def lut(s, p, dusk=False):
    ys = s @ W
    c = C * (ys / s) ** (0.2 if dusk else 0.9)
    y = c @ W
    d = c - y[..., None]
    gm = 1.0 if dusk else np.clip(np.log(0.78) / np.log(np.clip(ys, 0.3, 0.97)), 0.6, 1.5)
    mx, mn = c.max(-1), c.min(-1)
    ch = np.maximum(mx - mn, 1e-6)
    cool, warm = np.clip((c[..., 2] - c[..., 0]) / ch, 0, 1), np.clip((c[..., 0] - c[..., 2]) / ch, 0, 1)
    z = np.clip(y, 0, 1) ** gm + (0 if dusk else 1) * cool * np.clip(ch, 0, 1) * p["sky"]
    z = np.interp(np.clip(z, 0, 1), X, p["y"])
    k = p["sat"] * (1 + (p["cool"] - 1) * cool) * (1 + (p["warm"] - 1) * warm) * (0.85 if dusk else 1)
    t = z[..., None]
    o = t + d * k[..., None] + (1 - t) * np.array(p["sh"]) + t * np.array(p["hi"]) + 4 * t * (1 - t) * np.array(p.get("mid", (0, 0, 0)))
    return np.clip(o, 0, 1)


def save(path, table):
    with open(path, "w") as f:
        f.write(f"LUT_3D_SIZE {N}\n")
        np.savetxt(f, table.reshape(-1, 3), fmt="%.5f")


def chain(cube, p, scale=1.0, grain=True):
    """接在 format=gbrp 之後，輸入 [g] 輸出 [v]。scale＝短邊/1080，讓柔焦隨解析度縮放"""
    noise = f",noise=c0s={p['grain']}:c0f=t+u" if grain and p["grain"] else ""
    return (
        f"[g]lut3d={cube}:interp=tetrahedral,split=3[a][b][c];[b]gblur=sigma={34 * scale:.2f}[bb];[c]gblur=sigma={9 * scale:.2f}[cc];"
        f"[a][cc]blend=all_mode=normal:all_opacity={p['soft']}[m];[m][bb]blend=all_mode=screen:all_opacity={p['bloom']},"
        f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p{noise},setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv[v]"
    )

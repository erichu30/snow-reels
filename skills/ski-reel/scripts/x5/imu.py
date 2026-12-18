"""讀 Insta360 trailer 的 IMU 資料（唯讀）。回傳 t(ms), accel(N,3), gyro(N,3)"""

import struct
import sys

import numpy as np

MAGIC = b"8db42d694ccc418790edff439fe026bf"


def records(path):
    with open(path, "rb") as f:
        f.seek(0, 2)
        end = f.tell()
        f.seek(end - 78)
        tail = f.read(78)
        if tail[-32:] != MAGIC:
            raise ValueError("no insta360 trailer")
        total = struct.unpack("<I", tail[38:42])[0]
        start = end - total
        out = {}
        rid, size = struct.unpack("<HI", tail[:6])
        if rid == 0:  # 新機種：最後一筆是目錄，每項 10 bytes
            f.seek(end - 78 - size)
            table = f.read(size)
            for i in range(0, size - 9, 10):
                hi, lo, n, off = struct.unpack("<BBII", table[i : i + 10])
                rid = hi << 8 | lo
                if n:
                    out[rid] = (start + off, n)
        else:
            pos = end - 78
            while (pos := pos - size) >= start:
                out[rid] = (pos, size)
                pos -= 6
                f.seek(pos)
                rid, size = struct.unpack("<HI", f.read(6))
    return out


def load(path):
    rec = records(path)
    pos, size = rec[0x300]
    with open(path, "rb") as f:
        f.seek(pos)
        buf = f.read(size)
    if size % 20 == 0 and size % 56:
        step = 20
    elif size % 56 == 0 and size % 20:
        step = 56
    else:
        t20 = np.frombuffer(buf[:200], "<u8", count=1)[0], struct.unpack("<Q", buf[20:28])[0]
        step = 20 if 0 <= t20[1] - t20[0] < 10**6 else 56
    if step == 56:
        a = np.frombuffer(buf, np.dtype([("t", "<u8"), ("v", "<f8", 6)]))
        v = a["v"]
    else:
        a = np.frombuffer(buf, np.dtype([("t", "<u8"), ("v", "<u2", 6)]))
        v = (a["v"].astype(float) - 32768) / 1000
    return a["t"].astype(float), v[:, :3], v[:, 3:], step, rec


if __name__ == "__main__":
    for p in sys.argv[1:]:
        t, acc, gyr, step, rec = load(p)
        print(p.split("/")[-1], "step", step, "n", len(t), "t0", t[0], "t1", t[-1], "dt", np.median(np.diff(t)))
        print("  |acc|", np.linalg.norm(acc, axis=1).mean().round(3), "gyr std", gyr.std(0).round(3), {hex(k): v[1] for k, v in rec.items()})

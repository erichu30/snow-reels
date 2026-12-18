"""單獨剪一段 360 成 1080x1920 直式影片（開闊取景；X5 另有水平穩定和手部接縫加強；未調色）

  cut360.py 檔名 起點秒 長度秒 輸出.mov [--look 方位 仰角 | --frame 方向 仰角 視角] [--draft]
檔名：X5 給 LRV_*.lrv 或 VID_*.insv；其他 360 相機給 App 匯出的全景影片。完整路徑或只給檔名（會查素材目錄）。
--look：不追人，鏡頭轉開拍風景（天燈、飄雪、夜空）；方位、仰角同 clips.py。畫面主角是滑行的人就不要加，晚上也一樣。
--frame：仍然追著人，但照取景頁調好的方向、仰角、視角（度）輸出。
--draft：幾秒內出 540x960 草稿確認秒數和構圖；X5 用快速拼接，手上有接縫是正常的，不能當成品。
"""
import argparse
import subprocess
import tempfile
from pathlib import Path

import common as cm
import render as rd


def source(name):
    """360 檔名 → 要讀的檔案：X5 是同一段的 LRV，其他相機是全景影片本身"""
    p = Path(name).expanduser()
    if cm.kind360(p) == "x5":
        return lrv(p)
    if p.parent == Path("."):
        r = cm.db().execute("select path from files where kind='pano' and path like ? and status!='dup'", (f"%/{p.name}",)).fetchall()
        if len(r) != 1:
            raise SystemExit(f"素材目錄裡有 {len(r)} 個 {p.name}，請給完整路徑")
        p = Path(r[0]["path"])
    import pano

    if not p.is_file():
        raise SystemExit(f"找不到 {p}")
    if not pano.is_pano(p):
        raise SystemExit(f"{p.name} 不是 360 檔：X5 給 LRV_*.lrv 或 VID_*.insv，其他相機給寬高 2:1 的全景影片")
    return p


def lrv(name):
    """X5 的任一種 360 檔名 → 同一段的 LRV 路徑"""
    p = Path(name).expanduser()
    k = p.stem.split("_")  # LRV_日期_時間_01_編號／VID_日期_時間_00_編號
    if len(k) != 5 or k[0] not in ("LRV", "VID"):
        raise SystemExit(f"{p.name} 不是 X5 的 360 檔（LRV_*.lrv 或 VID_*.insv）")
    want = f"LRV_{k[1]}_{k[2]}_01_{k[4]}.lrv"
    if p.parent != Path("."):
        q = p.with_name(want)
        if q.exists():
            return q
        raise SystemExit(f"找不到 {q}")
    r = cm.db().execute("select path from files where path like ? and status!='dup'", (f"%/{want}",)).fetchall()
    if len(r) != 1:
        raise SystemExit(f"素材目錄裡有 {len(r)} 個 {want}，請給完整路徑")
    return Path(r[0]["path"])


def finish(base, out, n):
    """render.x5 的輸出沒標色彩且多抓一點聲音；單獨使用時要補成 bt709、影音等長"""
    tag = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    rd.ff("-i", base, "-vf", f"scale=in_color_matrix=bt601:in_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=gbrp16le,scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=yuv420p,{tag}", "-af", f"apad,atrim=end={n / 30:.5f}", "-c:v", "libx264", "-preset", "slow", "-crf", "8", "-c:a", "pcm_s16le", out)


def draft(p, a, n, out):
    e = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "540x960", "-r", "30", "-i", "pipe:0", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-crf", "20", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", out], stdin=subprocess.PIPE)
    k = 0
    for f in cm.frames360(p, 30, a.t0, a.sec + 0.1, 540, 960, smooth_s=1.5 if a.look else 0.7, person=0.35, look=a.look):
        if k < n:
            e.stdin.write(f.tobytes())
            k += 1
    e.stdin.close()
    if e.wait() or k != n:
        raise SystemExit(f"草稿只有 {k}／{n} 格")


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("file")
    q.add_argument("t0", type=float)
    q.add_argument("sec", type=float)
    q.add_argument("out", type=Path)
    q.add_argument("--look", type=float, nargs=2, metavar=("方位", "仰角"))
    q.add_argument("--frame", type=float, nargs=3, metavar=("方向", "仰角", "視角"))
    q.add_argument("--draft", action="store_true")
    a = q.parse_args()
    if a.frame and (a.look or a.draft):
        raise SystemExit("--frame 不能和 --look、--draft 一起用")
    if a.frame and not 30 <= a.frame[2] <= 172:
        raise SystemExit("視角要在 30 到 172 度之間")
    if a.out.exists():
        raise SystemExit(f"{a.out} 已存在，請換名稱")
    p, n = source(a.file), round(a.sec * 30)
    total = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout.split()[0])
    if n < 1 or a.t0 < 0 or a.t0 + a.sec > total:
        raise SystemExit(f"範圍超出影片（全長 {total:.1f} 秒）")
    if a.draft:
        draft(p, a, n, a.out)
        print(a.out, n, "格（草稿）")
        return
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "out.mov"
        try:
            r = {"path": str(p), "t0": a.t0, "dur": a.sec, "total": total, "look": a.look, "view": dict(zip(("yaw", "tilt", "hfov"), a.frame, strict=True)) if a.frame else None}
            if cm.kind360(p) == "x5":
                rd.x5(r, n, base, tmp)
            else:
                rd.pano(r, n, base)
        except subprocess.CalledProcessError as e:
            raise SystemExit(f"{p.name} 剪輯失敗：\n{e.stderr}") from e
        done = Path(tmp) / "done.mov"
        finish(base, done, n)
        if rd.count(done) != n:
            raise SystemExit(f"格數 {rd.count(done)} ≠ {n}")
        subprocess.run(["cp", str(done), str(a.out)], check=True)
    print(a.out, n, "格（未調色）")


if __name__ == "__main__":
    main()

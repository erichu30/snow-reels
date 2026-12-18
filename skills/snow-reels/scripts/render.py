"""依 plan.json 輸出調色後的高畫質片段，並串成無音樂的預覽

  render.py plan.json 名稱 --look 風格名 [--dusk 13 14]
輸出：~/Movies/snow-reels_名稱/NN.mp4（每段尾端多 6 格供 Edits 使用）與 _joined.mp4
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import common as cm

sys.path.insert(0, str(cm.HERE.parents[1] / "color-style/scripts"))
import grade  # noqa: E402 共用風格庫

TAIL, W, H = 6, 1080, 1920
X5 = cm.HERE / "x5"


def ff(*a):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, a)], check=True)


def count(p):
    return int(subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout.split()[0].strip(","))


def fps(p):
    q = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate", "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout.split()[0].strip(",").split("/")  # 有 program 的檔案會重複輸出
    return int(q[0]) / int(q[1])


def start(r, sec):
    """把較短的槽位放在候選視窗正中央（跳躍的騰空就在中央）；較長的往外延伸。
    使用者在挑片頁選的（exact）從選的起點開始，尾巴多的格數不會讓起點提早"""
    if r.get("exact") and sec <= r["dur"] + TAIL / 30 + 0.02:
        return r["t0"]
    return min(max(0.0, r["t0"] + (r["dur"] - sec) / 2), max(0.0, r["total"] - sec - 0.05))


def phone(r, n, out, gain):
    f = fps(r["path"])
    sp = 30 / f if 23 <= f <= 25.5 else 1.0  # 24/25fps 加速到 30，避免重複格造成頓挫
    sec = n / 30 * sp
    fit = f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos"
    crop = f",crop={W}:{H}"
    if r["hlg"]:
        vf = f"{fit}:in_color_matrix=bt2020{crop},format=gbrp16le,lutrgb=r=val*{gain}:g=val*{gain}:b=val*{gain},lut3d={X5 / 'hlg.cube'},scale=out_color_matrix=bt709"
    else:
        vf = fit + crop
    ff("-ss", f"{start(r, sec):.3f}", "-t", f"{sec + 0.5:.3f}", "-i", r["path"], "-an", "-vf", f"setpts=(PTS-STARTPTS)/{sp},fps=30,{vf},tpad=stop_mode=clone:stop=3,trim=end_frame={n},format=yuv420p,setsar=1", "-c:v", "libx264", "-preset", "medium", "-crf", "8", out)


def x5(r, n, out, tmp):
    """Insta360 X5：追蹤人物 → 校正陀螺儀時間差 → 從原始 .insv 拼接；每段一個獨立工作目錄

    r["look"] = (方位, 仰角)：不追人，鏡頭轉開拍風景（同 clips.py 的 --look）；r["view"] 可另給取景"""
    lrv = Path(r["path"])
    key = lrv.stem.split("_")  # LRV_日期_時間_01_編號
    insv = next(lrv.parent.glob(f"VID_{key[1]}_{key[2]}_00_{key[-1]}.insv"), None)
    if not insv:
        raise SystemExit(f"找不到 {lrv.name} 對應的原始 .insv")
    d = Path(tempfile.mkdtemp(dir=tmp))
    (d / "src").mkdir()
    (d / "out").mkdir()
    for f in (lrv, insv):
        (d / "src" / f.name).symlink_to(f)
    sec = n / (24 if 23 <= fps(insv) <= 25.5 else 30)  # 24/25fps 逐格用，等於加速到 30，和手機一致
    look = r.get("look")
    view = {1: (look[1], look[0] + 180)} if look else {}
    frame = r.get("view") or ({"scale": 1.0, "y": 0.5, "hfov_max": 168} if look else cm.CFG["frame360"])
    (d / "edl.py").write_text(f"EDL = [(1, {key[-1]!r}, {start(r, sec):.3f}, {sec + 0.1:.4f}, 1.0)]\nVIEW = {view}\n")
    env = os.environ | {"PYTHONPATH": str(d)}

    def step(name, *a):
        return subprocess.run([sys.executable, str(X5 / name), "src", "out", *a], cwd=d, env=env, check=True, capture_output=True, text=True).stdout

    print(step("track.py", cm.yolo()).strip())
    best = float(step("sweep_insv.py").split()[-1])
    (d / "off.json").write_text(json.dumps({"1": best}))
    (d / "view.json").write_text(json.dumps(frame))
    print(step("final.py").strip(), f"時間差 {best:.0f}ms")
    ff("-i", d / "out/seg01.mp4", "-i", d / "out/seg01.wav", "-vf", f"tpad=stop_mode=clone:stop=3,trim=end_frame={n}", "-c:v", "libx264", "-crf", "8", "-c:a", "pcm_s16le", out)


def pano(r, n, out):
    """其他 360 相機的全景影片：追蹤人物後直接取景，不用拼接，比 X5 快很多"""
    import pano as pn

    f = pn.info(r["path"])[2]
    pn.render(r, n, out, start(r, n / (f if 23 <= f <= 25.5 else 30)))


def has_audio(p):
    return bool(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout.strip())


def main():
    q = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q.add_argument("plan")
    q.add_argument("name")
    q.add_argument("--look", choices=grade.names(), required=True, help="每支都先讓使用者選")
    q.add_argument("--dusk", type=int, nargs="*", default=[], help="黃昏／夜燈槽位：保留暖色、不拉亮")
    a = q.parse_args()
    plan, look = json.loads(Path(a.plan).read_text()), grade.load(a.look)
    if any(not s["cand"] for s in plan):
        raise SystemExit("plan 有空槽")
    out = Path(cm.CFG["movies"]).expanduser() / f"snow-reels_{a.name}"
    if out.exists():
        raise SystemExit(f"{out} 已存在；Edits 專案會直接讀裡面的檔案，請換名稱")
    out.parent.mkdir(parents=True, exist_ok=True)  # 先確認寫得進去，不要跑完幾分鐘才失敗
    with tempfile.TemporaryDirectory() as tmp:
        tmp, made = Path(tmp), []
        for s in plan:
            r, n, i = s["cand"], s["frames"] + TAIL, s["slot"]
            base = tmp / f"b{i:02d}.mov"
            if r["kind"] == "x5":
                x5(r, n, base, tmp)
            elif r["kind"] == "pano":
                pano(r, n, base)
            else:
                phone(r, n, base, 1)
            fs = list(cm.raw(base, "fps=4", W, H))
            if r["kind"] == "phone" and r["hlg"] and grade.snow(fs) @ grade.W > 0.93:
                phone(r, n, base, 0.86)  # 雪地過亮、紋理消失時壓曝光重轉
                fs = list(cm.raw(base, "fps=4", W, H))
            cube = tmp / f"{i:02d}.cube"
            grade.save(cube, grade.lut(grade.snow(fs), look, i in a.dusk))
            # 手機原音常有說話聲或配樂，只保留 360 的現場音
            snd = ["-i", base] if has_audio(base) else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            f = tmp / f"{i:02d}.mp4"
            ff("-i", base, *snd, "-filter_complex", f"[0:v]format=gbrp[g];{grade.chain(cube, look)};[1:a]apad,atrim=end={n / 30:.4f}[s]", "-map", "[v]", "-map", "[s]", "-r", "30", "-c:v", "libx264", "-preset", "slow", "-crf", "13", "-color_range", "tv", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", f)
            if count(f) != n:
                raise SystemExit(f"槽 {i} 格數 {count(f)} ≠ {n}")
            made.append((f, s["frames"]))
            print(f"槽 {i} 完成", flush=True)
        ins = [x for f, _ in made for x in ("-i", f)]
        fc = "".join(f"[{k}:v]trim=end_frame={n},setpts=PTS-STARTPTS[v{k}];[{k}:a]atrim=end={n / 30:.5f},asetpts=PTS-STARTPTS[a{k}];" for k, (_, n) in enumerate(made))
        fc += "".join(f"[v{k}][a{k}]" for k in range(len(made))) + f"concat=n={len(made)}:v=1:a=1,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv[v][a]"
        fc = fc.replace(",setparams", "[vv][a];[vv]setparams", 1).removesuffix("[a]")
        ff(*ins, "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-c:a", "aac", "-movflags", "+faststart", tmp / "_joined.mp4")
        want = int(np.sum([n for _, n in made]))
        if count(tmp / "_joined.mp4") != want:
            raise SystemExit("串接後格數不符")
        out.mkdir()
        for f in [f for f, _ in made] + [tmp / "_joined.mp4"]:
            subprocess.run(["cp", str(f), str(out / f.name)], check=True)
    print(out, want, "格")


if __name__ == "__main__":
    main()

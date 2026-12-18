"""用 macOS 內建的圖片辨識判斷「是不是滑雪或雪景」

畫面只在記憶體裡看，不存檔、不傳出去，只回傳分數。夜滑的雪會被燈光染色，用顏色判斷會漏，所以改用標籤。
"""
import common as cm

SKI = ("snow", "snowboarding", "snowboard", "skiing", "ski_equipment", "winter_sport", "chairlift", "blizzard")
INSIDE = ("interior_room", "interior_shop")
YES, MAYBE = 0.3, 0.08


def labels(v):
    """BGR 畫面 → {標籤: 信心}"""
    import numpy as np
    import Quartz
    import Vision

    h, w = v.shape[:2]
    b = np.dstack([v, np.full((h, w), 255, np.uint8)]).tobytes()
    im = Quartz.CGImageCreate(w, h, 8, 32, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGBitmapByteOrder32Little | Quartz.kCGImageAlphaNoneSkipFirst, Quartz.CGDataProviderCreateWithCFData(b), None, False, Quartz.kCGRenderingIntentDefault)
    r = Vision.VNClassifyImageRequest.alloc().init()
    ok, e = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(im, None).performRequests_error_([r], None)
    if not ok:
        raise RuntimeError(f"圖片辨識失敗：{e}")
    return {o.identifier(): float(o.confidence()) for o in r.results()}


def score(x):
    """一格的（雪或滑雪、室內）分數"""
    return max(x.get(k, 0.0) for k in SKI), max(x.get(k, 0.0) for k in INSIDE)


def judge(scores):
    """幾格的分數 → ski（要用）／unsure（太暗或只有一點像，問使用者）／no（不再打開）"""
    if not scores:
        return "unsure"
    yes = [s for s, i in scores if s >= YES and s > i]
    if yes:
        return "ski"
    return "unsure" if any(s >= MAYBE and s > i for s, i in scores) else "no"


def peek(p, dur, n=3):
    """整支影片平均抽 n 格判斷"""
    out = []
    for k in range(n):
        for v in cm.phone_frames(p, 30, dur * (2 * k + 1) / (2 * n), 0.2):
            out.append(score(labels(v)))
            break
    return judge(out)

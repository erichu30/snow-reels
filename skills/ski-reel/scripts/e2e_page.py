"""用真的 Chrome（手機尺寸＋觸控）把做好的挑片頁操作一遍；在暫存的複本上操作，不會動到使用者的選擇

  uv run --no-project --python 3.13 --with-requirements deps.txt --with playwright python e2e_page.py 挑片頁資料夾 截圖資料夾
頁面裡至少要有一段手機、一段 360
"""
import json
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

import page

D, SHOT = Path(sys.argv[1]).expanduser(), Path(sys.argv[2])
SHOT.mkdir(parents=True, exist_ok=True)


T = Path(tempfile.mkdtemp())
for x in ("v", "t", "data.json", "psv.js", "psv.css"):
    (T / x).symlink_to(D / x)
UI = Path(__file__).parent / "page"
(T / "app.js").write_text((UI / "app.js").read_text())
(T / "index.html").write_text((UI / "index.html").read_text().replace('data-page=""', 'data-page="e2e"'))
srv = page.server(T)
threading.Thread(target=srv.serve_forever, daemon=True).start()
fails = []


def saved():
    return json.loads((T / "選擇.json").read_text())


def ok(n, c, x=""):
    print("PASS" if c else "FAIL", n, x)
    if not c:
        fails.append(n)


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    c = b.new_context(viewport={"width": 390, "height": 700}, device_scale_factor=2, has_touch=True, is_mobile=True, permissions=["clipboard-read", "clipboard-write"])
    g, err = c.new_page(), []
    g.on("console", lambda m: err.append(m.text) if m.type in ("error", "warning") and "GPU" not in m.text and "GL Driver" not in m.text else None)
    g.on("requestfailed", lambda q: err.append(f"{q.url} {q.failure}") if "127.0.0.1" in q.url and "ABORTED" not in str(q.failure) else None)
    g.on("pageerror", lambda e: err.append(str(e)))
    g.goto(f"http://127.0.0.1:{srv.server_port}/index.html")
    data = json.loads((D / "data.json").read_text())
    ids = [x["id"] for x in data]
    kinds = [x["k"] for x in data]
    ph, x5 = kinds.index("手機"), kinds.index("360")

    def cur():
        q = g.evaluate("JSON.parse(localStorage.getItem('ski-pick:e2e'))")
        return next(s for s in q["set"] if s["id"] == ids[q["at"]])

    def wait(i):
        g.wait_for_function("i=>document.querySelector('#sub').textContent.includes('#'+i+'　')&&document.querySelector('#wait').hidden&&document.querySelector('#now').style.left>''&&parseFloat(document.querySelector('#now').style.left)>3", arg=ids[i][1:], timeout=30000)

    def go(i):
        g.locator("#all").tap()
        g.locator("#bar button").first.tap()
        g.locator("#grid button").nth(i).tap()
        wait(i)

    cdp = c.new_cdp_session(g)

    def touch(a, z, n=20):
        def pt(k):
            return [{"x": p[0] + (q[0] - p[0]) * k / n, "y": p[1] + (q[1] - p[1]) * k / n, "id": i} for i, (p, q) in enumerate(zip(a, z, strict=True))]

        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": pt(0)})
        for k in range(1, n + 1):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": pt(k)})
            g.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        g.wait_for_timeout(900)

    def handles(tag):
        for q, k, dx in (("#hout", "out", -50 if cur()["out"] > next(x["dur"] for x in data if x["id"] == cur()["id"]) - 1 else 50), ("#hin", "in", 25 if cur()["in"] < 1 else -25)):
            h, v0 = g.locator(q).bounding_box(), cur()[k]
            x, y = h["x"] + (8 if k == "out" else h["width"] - 8), h["y"] + 24
            touch([(x, y)], [(x + dx, y)])
            ok(f"{tag}拖{'終點' if k == 'out' else '起點'}", abs(cur()[k] - v0) > 0.4, (v0, cur()[k]))
        g.locator("#only").tap()
        g.wait_for_timeout(700)
        v = "#v360" if "360" in tag else "#flat"
        r = []
        for _ in range(24):
            g.wait_for_timeout(250)
            r.append(g.evaluate(f"document.querySelector('{v}').currentTime"))
        ok(f"{tag}只播選取", min(r) >= cur()["in"] - 0.3 and max(r) <= cur()["out"] + 0.15 and max(r) - min(r) > 0.3, (round(min(r), 2), round(max(r), 2), cur()["in"], cur()["out"]))
        g.locator("#only").tap()

    wait(0)
    go(ph)
    ok("手機片段不顯示取景工具", g.evaluate("getComputedStyle(document.querySelector('#fov')).visibility") == "hidden" and not g.locator("#reset").is_visible())
    a = cur()
    s = g.locator("#stage").bounding_box()
    cx, cy = s["x"] + s["width"] / 2, s["y"] + s["height"] / 2
    touch([(cx + 30, cy)], [(cx - 30, cy)])
    ok("手機片段拖畫面不會轉", cur()["yaw"] == a["yaw"])
    handles("手機：")
    g.screenshot(path=SHOT / "phone.png")

    go(x5)
    a = cur()
    touch([(cx + 30, cy)], [(cx - 30, cy)])
    e = cur()
    ok("360 左右轉", e["yaw"] > 15, round(e["yaw"], 1))
    touch([(cx, cy - 20)], [(cx, cy + 20)])
    f = cur()
    ok("360 上下轉", f["tilt"] > e["tilt"] + 8, (round(e["tilt"], 1), round(f["tilt"], 1)))
    touch([(cx - 15, cy), (cx + 15, cy)], [(cx - 60, cy), (cx + 60, cy)])
    ok("360 兩指拉近", cur()["hfov"] < f["hfov"] - 10, (f["hfov"], round(cur()["hfov"], 1)))
    g.locator("#reset").tap()
    g.wait_for_timeout(300)
    ok("360 取景重設", (cur()["yaw"], cur()["hfov"]) == (0, 140))
    handles("360：")
    g.screenshot(path=SHOT / "x5.png")
    g.locator("#first").tap()
    g.wait_for_timeout(500)
    w = next(x for x in saved() if x["id"] == ids[x5])
    ok("當開場會一起標想要並存檔", w["v"] == "want" and w["open"] is True)

    go(ph)
    g.locator("#bn").tap()
    g.wait_for_timeout(500)
    ok("按完跳下一段", g.evaluate("JSON.parse(localStorage.getItem('ski-pick:e2e')).at") == ph + 1)
    for i in range(len(ids)):
        go(i)
        g.locator("#stage").screenshot(path=SHOT / f"{ids[i]}.png")
    ok("每段都能播，手機和 360 交替也行", True, len(ids))
    g.locator("#all").tap()
    g.wait_for_timeout(600)
    g.screenshot(path=SHOT / "list.png")
    ok("清單的數字", "想要 1" in g.locator("#bar").inner_text() and "不要 1" in g.locator("#bar").inner_text(), g.locator("#bar").inner_text().replace("\n", " "))
    g.reload()
    wait(len(ids) - 1)
    ok("重開保留決定", f"決定了 2/{len(ids)}" in g.locator("#count").inner_text(), g.locator("#state").inner_text())
    g.locator("#copy").tap()
    g.wait_for_timeout(300)
    print(g.evaluate("navigator.clipboard.readText()"))
    ok("檔案裡的選擇和畫面一致", {x["id"]: x["v"] for x in saved() if x["v"]} == {ids[x5]: "want", ids[ph]: "no"})
    ok("沒有橫向捲動", g.evaluate("document.documentElement.scrollWidth") <= 390)
    g.set_viewport_size({"width": 1280, "height": 800})
    g.wait_for_timeout(600)
    g.screenshot(path=SHOT / "desktop.png")
    ok("沒有錯誤訊息", not err, err[:4])
    b.close()
sys.exit(f"失敗：{fails}" if fails else 0)

"""用真的 Chrome 把做好的總覽頁操作一遍；在暫存的複本上操作，片段會重複湊到 200 段以上測長清單

  uv run --no-project --python 3.13 --with-requirements deps.txt --with playwright python e2e_overview.py 總覽頁資料夾 截圖資料夾
"""
import json
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

import overview
import page

D, SHOT, T = Path(sys.argv[1]).expanduser(), Path(sys.argv[2]), Path(tempfile.mkdtemp())
SHOT.mkdir(parents=True, exist_ok=True)
UI = Path(__file__).parent / "page"
(T / "app.js").write_text((UI / "overview.js").read_text())
(T / "index.html").write_text((UI / "overview.html").read_text().replace('data-page=""', 'data-page="e2e"'))
base = json.loads((D / "data.json").read_text())
data = [x | {"id": f"C{int(x['id'][1:]) + 100000 * k}"} for k in range(200 // len(base) + 1) for x in base]
(T / "data.json").write_text(json.dumps(data))
for s, e in (("v", "mp4"), ("t", "jpg")):
    (T / s).mkdir()
    for x in data:
        (T / s / f"{x['id']}.{e}").symlink_to(D / s / f"C{int(x['id'][1:]) % 100000}.{e}")
srv = page.server(T)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url, fails = f"http://127.0.0.1:{srv.server_port}/", []
want = [x for x in data if x["v"] == "want"]


def ok(n, c, x=""):
    print("PASS" if c else "FAIL", n, x)
    if not c:
        fails.append(n)


def saved():
    f = T / "選擇.json"
    return {x["id"]: x["v"] for x in json.loads(f.read_text())} if f.exists() else {}


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    c = b.new_context(viewport={"width": 390, "height": 760}, device_scale_factor=2, has_touch=True, is_mobile=True)
    g, err = c.new_page(), []
    g.on("pageerror", lambda e: err.append(str(e)))
    g.on("console", lambda m: err.append(m.text) if m.type == "error" else None)
    g.goto(url)
    card, tab = g.locator("#grid .c"), g.locator("#tabs button")
    card.first.wait_for()
    ok("一開始列出建議要的", f"要 {len(want)}" == tab.nth(0).inner_text() and card.count() == min(60, len(want)), tab.all_inner_texts())
    g.wait_for_function("[...document.querySelectorAll('.see video')].some(v=>v.currentTime>.3)", timeout=15000)
    ok("畫面內的自動播放，其他不載入", 0 < g.locator(".see video").count() <= 8, g.locator(".see video").count())
    g.screenshot(path=SHOT / "phone.png")

    first = want[0]["id"]
    card.first.locator(".n").tap()
    g.wait_for_timeout(500)
    ok("按不要就存檔，數字跟著變", saved() == {first: "no"} and tab.nth(0).inner_text() == f"要 {len(want) - 1}")
    ok("剛改的留在原位，可以反悔", "你改的" in card.first.inner_text())

    tab.nth(1).tap()
    g.wait_for_timeout(700)
    g.screenshot(path=SHOT / "phone-no.png")
    why = g.locator("#why option").nth(1).get_attribute("value")
    g.locator("#why").select_option(why)
    g.wait_for_timeout(300)
    n = sum(x["why"].split("：")[0] == why for x in data)
    for _ in range(12):
        g.evaluate("scrollTo(0, document.body.scrollHeight)")
        g.wait_for_timeout(150)
    ok("依原因篩選，往下捲會全部出來", card.count() == n, (why, n, card.count()))
    g.evaluate("scrollTo(0, 0)")
    g.wait_for_timeout(300)
    back = next(x["id"] for x in data if x["why"].split("：")[0] == why)
    card.first.locator(".see").tap()
    g.wait_for_function("document.querySelector('#big').currentTime>.2", timeout=10000)
    g.screenshot(path=SHOT / "phone-big.png")
    g.locator("#by").tap()
    g.wait_for_timeout(600)
    ok("放大看時按要：存檔並跳下一段", saved() == {first: "no", back: "want"} and g.locator("#name").inner_text().startswith("2/"))
    g.locator("#close").tap()

    before = list(err)
    srv.shutdown()  # 伺服器停掉時選的不能不見
    srv.server_close()
    card.nth(2).locator(".y").tap()
    g.wait_for_function("document.querySelector('#state').classList.contains('bad')", timeout=10000)
    srv2 = page.server(T, srv.server_port)
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    g.wait_for_function("document.querySelector('#state').textContent==='已儲存'", timeout=15000)
    ok("斷線時選的，重新連上會補存", len(saved()) == 3)
    err[:] = before  # 故意斷線期間的連線錯誤不算

    g.reload()
    card.first.wait_for()
    ok("重新整理後保留選擇", tab.nth(0).inner_text() == f"要 {len(want) + 1}", tab.nth(0).inner_text())
    V = overview.final(data, json.loads((T / "選擇.json").read_text()))
    ok("程式讀到的結果和頁面一致", sum(x == "want" for x in V.values()) == len(want) + 1)
    ok("手機沒有橫向捲動", g.evaluate("document.documentElement.scrollWidth") <= 390)
    g.locator("#sort").select_option("d")
    g.wait_for_timeout(300)
    days = [t.split()[0] for t in g.locator("#grid .c small i").all_inner_texts()]
    ok("可以照日期排", days == sorted(days))

    g.set_viewport_size({"width": 1280, "height": 800})
    g.wait_for_timeout(1500)
    g.screenshot(path=SHOT / "desktop.png")
    ok("沒有錯誤訊息", not err, err[:4])
    b.close()
sys.exit(f"失敗：{fails}" if fails else 0)

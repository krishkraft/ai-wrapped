import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

html = Path(sys.argv[1]).resolve()
JS_GO = "() => { const t = performance.now(); dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'})); return performance.now() - t; }"
STATE = "() => [...document.querySelectorAll('.slide.on')].map(s => s.dataset.key + ' ' + getComputedStyle(s).transform).join(' | ')"
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("pageerror", lambda e: print("ERR", e))
    pg.goto(html.as_uri())
    pg.wait_for_timeout(1500)
    pg.keyboard.press("Space")
    for _ in range(3):
        print("go() JS ms:", round(pg.evaluate(JS_GO), 1))
        for _ in range(5):
            print("  ", pg.evaluate(STATE))
            pg.wait_for_timeout(60)
        pg.wait_for_timeout(1200)
    b.close()

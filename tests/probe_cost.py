import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

html = Path(sys.argv[1]).resolve()
PATCH = """() => {
  window.__t = {animate: 0, n: 0, gcs: 0, rect: 0};
  const A = Element.prototype.animate; Element.prototype.animate = function(...a) { const t = performance.now(); const r = A.apply(this, a); __t.animate += performance.now() - t; __t.n++; return r; };
  const G = window.getComputedStyle; window.getComputedStyle = function(...a) { const t = performance.now(); const r = G.apply(this, a); r.transform; __t.gcs += performance.now() - t; return r; };
  const R = Element.prototype.getBoundingClientRect; Element.prototype.getBoundingClientRect = function() { const t = performance.now(); const r = R.call(this); __t.rect += performance.now() - t; return r; };
}"""
GO = "() => { for (const k in __t) __t[k] = 0; const t = performance.now(); dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'})); return {total: performance.now() - t, ...__t}; }"
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(html.as_uri())
    pg.wait_for_timeout(1500)
    pg.keyboard.press("Space")
    pg.evaluate(PATCH)
    for _ in range(6):
        print({k: round(v, 1) for k, v in pg.evaluate(GO).items()})
        pg.wait_for_timeout(1300)
    b.close()

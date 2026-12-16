"""Visual check: screenshot every slide at desktop and phone sizes, the report view, and the PNG poster."""

import base64
import json
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

html = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
tag = sys.argv[3] if len(sys.argv) > 3 else "real"
errors = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for name, vp, dpr, mobile in [
        ("desktop", {"width": 1440, "height": 900}, 1, False),
        ("phone", {"width": 390, "height": 844}, 2, True),
    ]:
        ctx = b.new_context(
            viewport=vp,
            device_scale_factor=dpr,
            is_mobile=mobile,
            has_touch=mobile,
            accept_downloads=True,
        )
        pg = ctx.new_page()
        pg.on(
            "console",
            lambda m: (
                errors.append(f"{name} console.{m.type}: {m.text}")
                if m.type in ("error", "warning")
                else None
            ),
        )
        pg.on("pageerror", lambda e: errors.append(f"{name} pageerror: {e}"))
        pg.on(
            "request",
            lambda r: (
                errors.append(f"{name} NETWORK REQUEST: {r.url}")
                if not r.url.startswith(("file:", "data:", "blob:"))
                else None
            ),
        )
        pg.goto(html.as_uri())
        pg.wait_for_timeout(1800)
        n = pg.evaluate("document.querySelectorAll('.slide').length")
        for i in range(n):
            pg.keyboard.press(
                "Space"
            ) if i == 0 else None  # pause auto-advance so each shot is deterministic
            pg.wait_for_timeout(2600 if i else 200)
            pg.screenshot(path=str(out / f"{tag}-{name}-{i + 1:02d}.png"))
            if i < n - 1:
                pg.keyboard.press("ArrowRight")
        # mid-transition frame (motion evidence)
        pg.keyboard.press("Home")
        pg.wait_for_timeout(1500)
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(140)
        pg.screenshot(path=str(out / f"{tag}-{name}-transition.png"))
        pg.wait_for_timeout(1500)
        if name == "desktop":
            pg.click("text=Full report")
            pg.wait_for_timeout(600)
            for y in range(0, 20000, 700):
                pg.evaluate(f"scrollTo(0,{y})")
                pg.wait_for_timeout(120)
            pg.wait_for_timeout(1500)
            pg.evaluate("scrollTo(0,0)")
            pg.screenshot(path=str(out / f"{tag}-desktop-report.png"), full_page=True)
            pg.click("text=Story")
            pg.wait_for_timeout(800)
            with pg.expect_download() as dl:
                pg.click("#pngBtn")
            d = dl.value
            d.save_as(str(out / f"{tag}-poster-download.png"))
            data = pg.evaluate("window.__wrappedPoster()")
            (out / f"{tag}-poster-direct.png").write_bytes(
                base64.b64decode(data.split(",", 1)[1])
            )
        ctx.close()
    # reduced motion: should still render every slide
    ctx = b.new_context(
        viewport={"width": 1280, "height": 860}, reduced_motion="reduce"
    )
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(f"rm pageerror: {e}"))
    pg.goto(html.as_uri())
    pg.wait_for_timeout(600)
    pg.keyboard.press("Space")
    for _ in range(5):
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(400)
    pg.screenshot(path=str(out / f"{tag}-reduced-motion-06.png"))
    ctx.close()
    b.close()
print(json.dumps({"errors": errors}, indent=1))

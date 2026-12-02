from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app.browser.manager import BrowserManager
from app.config import Config
from app.diagnostics import require_diagnostics
from app.security.sanitizer import sanitize


EXTERNAL_URL = "https://workspace.toloka.ai/annotation/reindeer.019f842c-45ea-70d9-ad2e-027f528ed48a"
KEYWORDS = ("label", "annotation", "image", "task", "tarea", "anotaciÃ³n")


async def main() -> None:
    cfg = Config(browser_context_mode="persistent", browser_channel="chromium", browser_headless=False)
    require_diagnostics(cfg, captures=True)
    manager = BrowserManager(cfg)
    failures: list[dict] = []
    out = Path("artifacts/diagnostics/external_url_probe")
    out.mkdir(parents=True, exist_ok=True)
    try:
        page = await manager.start()
        page.on(
            "requestfailed",
            lambda request: failures.append(
                {"url": sanitize(request.url), "failure": sanitize(request.failure or "")}
            ),
        )
        page.on(
            "response",
            lambda response: failures.append(
                {"url": sanitize(response.url), "status": response.status}
            )
            if response.status >= 400
            else None,
        )
        navigation = "networkidle"
        try:
            await page.goto(EXTERNAL_URL, wait_until="networkidle", timeout=30000)
        except Exception as first_error:
            navigation = "domcontentloaded-fallback"
            failures.append({"navigation_error": sanitize(str(first_error))})
            await page.goto(EXTERNAL_URL, wait_until="domcontentloaded", timeout=30000)
        try:
            await page.locator("body").wait_for(state="visible", timeout=15000)
        except Exception as body_error:
            failures.append({"body_visibility_error": sanitize(str(body_error))})
        surface_waiters = (
            page.locator('img,canvas,svg,[style*="background-image"]').first.wait_for(state="visible", timeout=8000),
            page.locator('input[type="radio"],input[type="checkbox"],select,[role="radio"],[role="checkbox"],button').first.wait_for(state="visible", timeout=8000),
        )
        await asyncio.gather(*surface_waiters, return_exceptions=True)
        body_text = sanitize(await page.locator("body").inner_text(timeout=5000))
        title = sanitize(await page.title())
        image_rows = await page.locator("img").evaluate_all(
            "els => els.map(e => { const r=e.getBoundingClientRect(), s=getComputedStyle(e); return {src:e.src||'', alt:e.alt||'', visible:!!(r.width&&r.height&&s.display!=='none'&&s.visibility!=='hidden'), width:r.width, height:r.height} })"
        )
        control_rows = await page.locator('input[type="radio"], input[type="checkbox"], select, [role="radio"], [role="checkbox"]').evaluate_all(
            "els => els.map(e => { const r=e.getBoundingClientRect(), s=getComputedStyle(e); return {tag:e.tagName.toLowerCase(), type:e.type||'', role:e.getAttribute('role')||'', visible:!!(r.width&&r.height&&s.display!=='none'&&s.visibility!=='hidden')} })"
        )
        screenshot = out / "label_loaded.png"
        await page.screenshot(path=str(screenshot), full_page=True)
        blob = (title + " " + body_text).casefold()
        report = {
            "requested_url": EXTERNAL_URL,
            "final_url": sanitize(page.url),
            "navigation_strategy": navigation,
            "title": title,
            "keywords_found": [word for word in KEYWORDS if word in blob],
            "body_text_first_3000": body_text[:3000],
            "first_image_src": sanitize(image_rows[0]["src"]) if image_rows else None,
            "images": image_rows,
            "visible_images": sum(1 for row in image_rows if row["visible"]),
            "response_controls": control_rows,
            "visible_response_controls": sum(1 for row in control_rows if row["visible"]),
            "task_visible": bool(any(row["visible"] for row in image_rows) and any(row["visible"] for row in control_rows)),
            "network_failures": failures,
            "screenshot": str(screenshot.resolve()),
        }
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await manager.close()


if __name__ == "__main__":
    asyncio.run(main())


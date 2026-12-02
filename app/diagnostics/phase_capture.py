import asyncio
import json
import os
from pathlib import Path

from app.browser.manager import BrowserManager
from app.config import Config
from app.diagnostics import require_diagnostics
from app.diagnostics.context_interceptor import find_trigger, wait_for_trigger
from app.diagnostics.external_task import launch_external_from_ui


URL = os.getenv("INTERCEPTOR_SOURCE_URL", "")


async def main():
    cfg = Config(browser_context_mode="persistent", browser_channel="msedge", browser_headless=False)
    require_diagnostics(cfg, captures=True)
    manager = BrowserManager(cfg)
    try:
        await manager.start()
        context = manager.context
        page, element, _ = await find_trigger(context)
        if element is None and URL:
            page = context.pages[-1]
            await page.goto(URL, wait_until="domcontentloaded")
            await page.locator("body").wait_for(state="attached", timeout=cfg.page_load_timeout)
            page, element, _ = await find_trigger(context)
        if element is None:
            page, element, _ = await wait_for_trigger(context, timeout_ms=cfg.external_detection_timeout_ms)

        network = []
        for candidate in context.pages:
            candidate.on("request", lambda request: network.append({"type": "REQUEST", "url": request.url, "method": request.method, "headers": request.headers, "postData": request.post_data}))
            candidate.on("response", lambda response: network.append({"type": "RESPONSE", "url": response.url, "status": response.status, "headers": response.headers}))

        prior = {
            "url": page.url,
            "cookies": await context.cookies(),
            "localStorage": await page.evaluate("()=>JSON.stringify(localStorage)"),
            "sessionStorage": await page.evaluate("()=>JSON.stringify(sessionStorage)"),
            "allHeaders": await page.evaluate("()=>({userAgent:navigator.userAgent,referrer:document.referrer,location:location.href})"),
        }
        old_pages = set(context.pages)
        target = await launch_external_from_ui(context, page, element)
        new_pages = [candidate for candidate in context.pages if candidate not in old_pages and not candidate.is_closed()]
        try:
            await target.wait_for_load_state("networkidle", timeout=30000)
        except Exception:
            await target.wait_for_load_state("domcontentloaded", timeout=cfg.page_load_timeout)
        await asyncio.gather(
            target.locator('img,canvas,svg,[style*="background-image"]').first.wait_for(state="visible", timeout=8000),
            target.locator('input,textarea,select,button,[role="button"],[role="radio"]').first.wait_for(state="visible", timeout=8000),
            return_exceptions=True,
        )

        body = await target.evaluate("()=>({html:document.body.outerHTML,text:document.body.innerText,title:document.title})")
        images = await target.locator("img").evaluate_all("es=>es.map(e=>({src:e.src,alt:e.alt,width:e.naturalWidth,height:e.naturalHeight,visible:e.offsetHeight>0}))")
        inputs = await target.locator("input,textarea,select").evaluate_all("es=>es.map(e=>({type:e.type,id:e.id,name:e.name,value:e.value,placeholder:e.placeholder,visible:e.offsetHeight>0}))")
        output = {
            "success": len(body["text"]) > 50 and len(images) > 0 and len(inputs) > 0 and "undefined" not in body["html"],
            "context": {"prior_state": prior, "popup": {"url": target.url} if new_pages else None, "is_new_tab": bool(new_pages)},
            "content": {
                "url": target.url,
                "title": body["title"],
                "has_body": len(body["text"]) > 50,
                "body_text_sample": body["text"][:200],
                "images": {"found": len(images), "visible_images": [item for item in images if item["visible"]]},
                "controls": {"found": len(inputs), "types": list(set(item["type"] for item in inputs))},
            },
            "errors": {"failed_requests": [item for item in network if item.get("type") == "RESPONSE" and item.get("status", 0) >= 400]},
            "validation": {
                "has_images": len(images) > 0,
                "has_content": len(body["text"]) > 50,
                "has_controls": len(inputs) > 0,
                "has_undefined_urls": "undefined" in body["html"],
                "network_healthy": not any(item.get("type") == "RESPONSE" and item.get("status", 0) >= 400 for item in network),
            },
        }
        out = Path("artifacts/phase2.5")
        out.mkdir(parents=True, exist_ok=True)
        (out / "result.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        await target.screenshot(path=str(out / "workspace_loaded.png"), full_page=True)
        print(json.dumps(output, ensure_ascii=False, indent=2))
    finally:
        await manager.close()


if __name__ == "__main__":
    asyncio.run(main())

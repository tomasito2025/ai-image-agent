from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app.browser.manager import BrowserManager
from app.config import Config
from app.diagnostics import require_diagnostics
from app.diagnostics.external_task import launch_external_from_ui


OUT = Path("artifacts/diagnostics/context_interceptor/report.json")
LABELS = (
    "ver tarea", "abrir", "ir a anotación", "open external platform",
    "external platform", "annotation tool",
)
LABEL_PATTERN = re.compile("|".join(re.escape(label) for label in LABELS), re.I)


def redact(value: str | None) -> str | None:
    return "[REDACTED]" if value else None


async def find_trigger(context):
    for page in reversed(context.pages):
        if page.is_closed():
            continue
        for frame in page.frames:
            loc = frame.locator("a, button, [role=button], [data-action], .link-external, [class*=external]")
            for i in range(await loc.count()):
                el = loc.nth(i)
                try:
                    if not await el.is_visible():
                        continue
                    data = await el.evaluate("""e => ({
                      tagName:e.tagName, text:(e.innerText||e.textContent||'').trim(),
                      href:e.href||e.getAttribute('href')||'', id:e.id||'',
                      class:e.className||'', dataAction:e.getAttribute('data-action')||'',
                      onclick:e.getAttribute('onclick')||''
                    })""")
                    blob = " ".join(str(v) for v in data.values()).casefold()
                    if any(label in blob for label in LABELS):
                        return page, el, data
                except Exception:
                    pass
    return None, None, None


async def wait_for_trigger(context, timeout_ms=600000):
    deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
    while True:
        found = await find_trigger(context)
        if found[1] is not None:
            return found
        remaining = int(max(0, deadline - asyncio.get_running_loop().time()) * 1000)
        if remaining <= 0:
            raise RuntimeError("External control was not found before timeout")
        waiters = [asyncio.create_task(context.wait_for_event("page", timeout=remaining))]
        for page in context.pages:
            if page.is_closed():
                continue
            waiters.append(asyncio.create_task(page.wait_for_event("frameattached", timeout=remaining)))
            for frame in page.frames:
                textual = frame.locator("a,button,[role=button],[data-action],.link-external,[class*=external]").filter(has_text=LABEL_PATTERN).first
                labelled = frame.locator('[aria-label*="external" i],[aria-label*="annotation" i]').first
                waiters.append(asyncio.create_task(textual.wait_for(state="visible", timeout=remaining)))
                waiters.append(asyncio.create_task(labelled.wait_for(state="visible", timeout=remaining)))
        done, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        if not done:
            raise RuntimeError("External control was not found before timeout")


async def main():
    cfg = Config(browser_context_mode="persistent", browser_channel=os.getenv("INTERCEPTOR_BROWSER", "msedge"), browser_headless=False)
    require_diagnostics(cfg, captures=True)
    manager = BrowserManager(cfg)
    requests, responses, popup_urls = [], [], []
    try:
        await manager.start()
        context = manager.context
        source, trigger, trigger_data = await find_trigger(context)
        if trigger is None:
            print("Edge abierto: inicia sesión y deja visible el botón externo. Esperando hasta 10 minutos...", flush=True)
            source, trigger, trigger_data = await wait_for_trigger(context)
            if trigger is None:
                raise RuntimeError("No se encontró el control externo después de esperar 10 minutos")

        source_url = source.url
        before = await source.evaluate("""() => ({
          cookie: document.cookie,
          localStorage: {...localStorage}, sessionStorage: {...sessionStorage},
          globals: Object.fromEntries(['__data','projectId','__NEXT_DATA__','__INITIAL_STATE__']
            .filter(k => window[k] !== undefined).map(k => [k, window[k]]))
        })""")

        def on_request(req):
            requests.append({
                "url": req.url, "method": req.method,
                "headers": req.headers, "postData": req.post_data,
                "resourceType": req.resource_type,
            })

        async def record_response(resp):
            if resp.request.is_navigation_request or "workspace" in resp.url or "annotation" in resp.url:
                responses.append({"url": resp.url, "status": resp.status, "headers": await resp.all_headers()})

        context.on("request", on_request)
        context.on("response", lambda resp: asyncio.create_task(record_response(resp)))
        context.on("page", lambda p: popup_urls.append(p.url))

        old_pages = set(context.pages)
        target = await launch_external_from_ui(context, source, trigger)
        new_pages = [p for p in context.pages if p not in old_pages and not p.is_closed()]
        try:
            await target.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            try:
                await target.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass

        final_url = target.url
        cookies = await context.cookies()
        nav_requests = [r for r in requests if r["resourceType"] == "document"]
        redirect_urls = {r["url"] for r in nav_requests}
        chain = [r for r in responses if r["url"] in redirect_urls]
        relevant = [r for r in requests if "workspace" in r["url"] or "annotation" in r["url"]]
        main = relevant[0] if relevant else (nav_requests[-1] if nav_requests else {})
        headers = main.get("headers", {})
        parsed = urlparse(final_url)
        report = {
            "source_url": source_url,
            "trigger_element": {k: trigger_data.get(k, "") for k in ("tagName", "text", "href", "id", "class")},
            "redirect_chain": [{"url": x["url"], "status": x["status"], "headers": x["headers"]} for x in chain],
            "final_url": final_url,
            "session_data": {
                "cookies": {c["name"]: "[REDACTED]" for c in cookies},
                "authorization_header": redact(headers.get("authorization")),
                "referer": headers.get("referer", ""),
                "user_agent": headers.get("user-agent", ""),
                "custom_headers": {k: redact(v) for k, v in headers.items() if k.startswith("x-")},
            },
            "request_body": redact(main.get("postData")),
            "query_params": {k: v for k, v in parse_qs(parsed.query).items()},
            "url_fragments": parsed.fragment,
            "pre_click_context": {
                "document_cookie_present": bool(before.get("cookie")),
                "localStorage_keys": sorted(before.get("localStorage", {}).keys()),
                "sessionStorage_keys": sorted(before.get("sessionStorage", {}).keys()),
                "window_globals_present": sorted(before.get("globals", {}).keys()),
            },
            "validation": {
                "final_url_has_no_undefined": "undefined" not in final_url,
                "has_session_cookie": bool(cookies),
                "redirect_chain_more_than_one": len(chain) > 1,
                "ends_on_external_platform": "mindrift.toloka.ai" not in parsed.netloc and bool(parsed.netloc),
            },
            "popup_urls_seen": popup_urls,
        }
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await manager.close()


if __name__ == "__main__":
    asyncio.run(main())




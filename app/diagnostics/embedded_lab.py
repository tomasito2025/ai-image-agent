from __future__ import annotations
import asyncio, re
from dataclasses import dataclass, field
from typing import Any
from app.config import Config
from app.diagnostics import require_diagnostics
from app.security.sanitizer import sanitize

def sanitize_url(url: str) -> str:
    clean = sanitize(url or "")
    clean = re.sub(r"(?i)([?&](?:workerId|hitId|assignmentId|authorization|cookie)=[^&]*)", "", clean)
    return clean.split("#", 1)[0]

@dataclass
class DiagnosticResult:
    frames: list[dict[str, Any]] = field(default_factory=list)
    new_pages: list[str] = field(default_factory=list)
    network_errors: list[str] = field(default_factory=list)
    http_errors: list[str] = field(default_factory=list)
    javascript_errors: list[str] = field(default_factory=list)
    status: str = "EMBEDDED_APP_LOADING"
    attempts: int = 0

def _visible(frame: Any) -> bool:
    try: return bool(frame.locator("body").evaluate("el => !!el && (el.innerText || '').trim().length > 20"))
    except Exception: return False

def is_blank_task_page(page: Any) -> bool:
    try: return not _visible(page) and not any(_visible(f) for f in list(page.frames)[1:])
    except Exception: return True

async def inspect_page(page: Any, result: DiagnosticResult | None = None) -> DiagnosticResult:
    result = result or DiagnosticResult(); result.frames.clear()
    for i, frame in enumerate(page.frames):
        try: visible = bool((await frame.locator("body").inner_text(timeout=500)).strip())
        except Exception: visible = False
        result.frames.append({"index": i, "url": sanitize_url(frame.url), "name": frame.name or "", "parent": sanitize_url(frame.parent_frame.url) if frame.parent_frame else None, "visible": visible, "state": "loaded" if visible else "empty/loading"})
    result.status = "EMBEDDED_APP_READY" if any(x["visible"] for x in result.frames[1:]) or bool(result.new_pages) else "EMBEDDED_APP_LOADING"
    return result

async def wait_until_task_environment_ready(page: Any, config: Config | None = None) -> DiagnosticResult:
    cfg = config or Config(); result = DiagnosticResult(); result.attempts = 1; await inspect_page(page, result)
    if result.status == "EMBEDDED_APP_READY": return result
    timeout_ms = int(cfg.embedded_timeout * 1000)
    if len(page.frames) <= 1:
        frame_task = asyncio.create_task(page.wait_for_event("frameattached", timeout=timeout_ms))
        popup_task = asyncio.create_task(page.context.wait_for_event("page", timeout=timeout_ms))
        done, pending = await asyncio.wait((frame_task, popup_task), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            try:
                value = task.result()
                if hasattr(value, "url") and value not in page.frames: result.new_pages.append(sanitize_url(value.url))
            except Exception:
                pass
        for task in pending: task.cancel()
        if pending: await asyncio.gather(*pending, return_exceptions=True)
    frame_waiters = [
        asyncio.create_task(frame.wait_for_function("() => (document.body?.innerText||'').trim().length>20", timeout=timeout_ms))
        for frame in page.frames[1:]
    ]
    if frame_waiters: await asyncio.gather(*frame_waiters, return_exceptions=True)
    result.attempts += 1; await inspect_page(page, result)
    if result.status != "EMBEDDED_APP_READY": result.status = "EMBEDDED_APP_ERROR" if len(page.frames) > 1 else "EMBEDDED_APP_LOADING"
    return result

def _attach(context: Any, page: Any, result: DiagnosticResult) -> None:
    context.on("page", lambda p: result.new_pages.append(sanitize_url(p.url)))
    page.on("requestfailed", lambda r: result.network_errors.append(f"{sanitize_url(r.url)} | {r.resource_type} | {sanitize(r.failure or 'failed')}"))
    page.on("response", lambda r: result.http_errors.append(f"{r.status} | {r.request.resource_type} | {sanitize_url(r.url)}") if r.status >= 400 else None)
    page.on("console", lambda m: result.javascript_errors.append(f"{m.type.upper()}: {sanitize(m.text)}") if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: result.javascript_errors.append(f"ERROR: {sanitize(str(e))}"))

async def main() -> None:
    from app.browser.manager import BrowserManager
    cfg = Config(); require_diagnostics(cfg); manager = BrowserManager(cfg); result = DiagnosticResult(); page = await manager.start(); _attach(manager.context, page, result)
    print("="*64 + "\nEMBEDDED LAB DIAGNOSTIC\n" + "="*64); input("Inicia sesion manualmente y abre el proyecto; pulsa ENTER para inspeccionar: ")
    waited = await wait_until_task_environment_ready(page, cfg); result.attempts = waited.attempts; await inspect_page(page, result); result.status = waited.status
    print(f"\nMAIN PAGE\nTitle: {sanitize(await page.title())}\nURL: {sanitize_url(page.url)}\n\nFRAMES")
    for f in result.frames: print(f"FRAME #{f['index']}\nURL: {f['url']}\nname: {f['name']}\nparent: {f['parent']}\nstate: {f['state']}\nvisible: {'YES' if f['visible'] else 'NO'}")
    for title, vals in (("NEW PAGES", result.new_pages), ("NETWORK ERRORS", result.network_errors), ("HTTP ERRORS", result.http_errors), ("JAVASCRIPT ERRORS", result.javascript_errors)): print(f"\n{title}\n" + "\n".join(vals or ["NONE"]))
    print(f"\nEMBEDDED APP\nSTATUS: {result.status}\nDETECTED: {'YES' if len(result.frames)>1 else 'NO'}\nLOADED: {'YES' if result.status=='EMBEDDED_APP_READY' else 'NO'}\n\nRECOVERY\nATTEMPTS: {result.attempts}\n\nNO TASK INTERACTION PERFORMED")
    await manager.close()
if __name__ == "__main__": asyncio.run(main())


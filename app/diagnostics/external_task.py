from __future__ import annotations
import asyncio, re, time
from urllib.parse import urljoin
from dataclasses import dataclass
from typing import Any
from app.config import Config
from app.diagnostics import require_diagnostics
from app.security.sanitizer import sanitize
from app.task.extractor import TaskExtractor

NAVIGATION_ERRORS = ('execution context was destroyed', 'navigation', 'frame was detached')
BROWSER_CLOSED_ERRORS = ('target page, context or browser has been closed', 'browser has been closed', 'page closed')

def sanitize_url(url: str) -> str:
    value = sanitize(url or '')
    value = re.sub(r'(?i)([?&](?:workerId|hitId|assignmentId|authorization|cookie|token|session)=[^&]*)', '', value)
    return value.split('#', 1)[0]

def classify_error(exc: Exception) -> str:
    text = str(exc).lower()
    if any(x in text for x in NAVIGATION_ERRORS): return 'NAVIGATION_RACE'
    if any(x in text for x in BROWSER_CLOSED_ERRORS): return 'BROWSER_CLOSED'
    if 'timeout' in text: return 'TIMEOUT'
    return 'UNEXPECTED_ERROR'

async def wait_for_page_stable(page: Any, timeout_ms: int = 15000) -> None:
    if getattr(page, 'is_closed', lambda: False)(): raise RuntimeError('BROWSER_CLOSED')
    try:
        await page.wait_for_load_state('domcontentloaded', timeout=timeout_ms)
        if await page.locator('body').count(): return
    except Exception as exc:
        if classify_error(exc) == 'BROWSER_CLOSED': raise
        raise TimeoutError('TIMEOUT waiting for page stability') from exc
    raise TimeoutError('TIMEOUT waiting for page stability')

async def safe_current_url(page: Any, timeout_ms: int = 3000) -> str:
    for _ in range(max(1, timeout_ms // 250)):
        try: return sanitize_url(page.url)
        except Exception as exc:
            if classify_error(exc) == 'BROWSER_CLOSED': raise
    return '[REDACTED]'

async def extract_external_platform_url(page: Any, timeout_ms: int = 15000, retries: int | None = None) -> str | None:
    max_attempts = retries if retries is not None else Config().external_platform_detection_retries
    per_attempt = max(250, timeout_ms // max(1, max_attempts))
    for attempt in range(max_attempts):
        try:
            await wait_for_page_stable(page, per_attempt)
            candidates = page.locator('a, button, [role="button"], [data-testid*="external" i]')
            count = await candidates.count()
            for index in range(count):
                candidate = candidates.nth(index)
                if not await candidate.is_visible(): continue
                text = (await candidate.inner_text()).strip().casefold()
                label = ((await candidate.get_attribute('aria-label')) or '').strip().casefold()
                if not (('open external platform' in text) or ('external platform' in text) or ('annotation tool' in text) or ('open external platform' in label)): continue
                href = await candidate.get_attribute('href')
                if not href:
                    href = await candidate.get_attribute('data-href') or await candidate.get_attribute('data-url')
                if not href: continue
                href = urljoin(page.url, href)
                if re.match(r'^https?://', href, re.I): return href
                return None
            return None
        except Exception as exc:
            kind = classify_error(exc)
            if kind == 'BROWSER_CLOSED': raise
            if kind in ('NAVIGATION_RACE', 'TIMEOUT') and attempt + 1 < max_attempts:
                print('[INFO] Navigation detected, retrying...')
                continue
            if kind == 'TIMEOUT': raise TimeoutError('TIMEOUT detecting external platform') from exc
            raise
    return None


async def find_external_control(context: Any) -> tuple[Any, Any] | tuple[None, None]:
    """Find the launch control across live tabs and same/cross-origin frames."""
    for page in reversed(context.pages):
        if page.is_closed(): continue
        for frame in page.frames:
            candidates = frame.locator('a, button, [role="button"], [data-testid*="external" i]')
            try: count = await candidates.count()
            except Exception: continue
            for index in range(count):
                candidate = candidates.nth(index)
                try:
                    if not await candidate.is_visible(): continue
                    text = (await candidate.inner_text()).strip().casefold()
                    label = ((await candidate.get_attribute('aria-label')) or '').strip().casefold()
                    blob = text + ' ' + label
                    if any(x in blob for x in ('open external platform', 'external platform', 'annotation tool')):
                        return page, candidate
                except Exception:
                    continue
    return None, None

async def launch_external_from_ui(context: Any, source_page: Any, control: Any) -> Any:
    """Use the real trusted UI flow so opener/referrer and signed redirects survive."""
    before_url = source_page.url
    popup_task = asyncio.create_task(context.wait_for_event('page', timeout=10000))
    navigation_task = asyncio.create_task(source_page.wait_for_url(lambda url: url != before_url, timeout=10000))
    try:
        await control.click(timeout=10000)
        done, pending = await asyncio.wait((popup_task, navigation_task), return_when=asyncio.FIRST_COMPLETED)
        target = source_page
        for task in done:
            try:
                value = task.result()
                if value is not None and hasattr(value, 'wait_for_load_state'): target = value
            except Exception:
                pass
        for task in pending: task.cancel()
        if pending: await asyncio.gather(*pending, return_exceptions=True)
    except Exception:
        for task in (popup_task, navigation_task):
            if not task.done(): task.cancel()
        await asyncio.gather(popup_task, navigation_task, return_exceptions=True)
        raise
    try: await target.wait_for_load_state('domcontentloaded', timeout=15000)
    except Exception: pass
    return target

async def open_external_platform(context: Any, url: str) -> Any:
    if not isinstance(url, str) or not re.match(r'^https?://', url, re.I): raise ValueError('external platform URL must be HTTP/HTTPS')
    page = await context.new_page()
    try:
        await page.goto(url, wait_until='commit', timeout=30000)
        await page.wait_for_load_state('domcontentloaded', timeout=15000)
        return page
    except Exception:
        await page.close()
        raise

@dataclass
class ExternalTaskState:
    status: str = 'EXTERNAL_PLATFORM_LOADING'; task: Any = None; elapsed_ms: float = 0.0

async def wait_for_external_task(page: Any, config: Config | None = None) -> ExternalTaskState:
    cfg=config or Config(); extractor=TaskExtractor(); start=time.perf_counter()
    ready_js="""() => {
      const root=document.querySelector('[data-testid="task"],[data-testid*="annotation" i],[data-testid*="task" i],main,[role="main"]')||document.body;
      const text=(root?.innerText||'').trim();
      const images=root?.querySelectorAll('img,canvas,svg,[style*="background-image"]').length||0;
      const controls=root?.querySelectorAll('button,input[type="radio"],input[type="checkbox"],[role="button"],[role="radio"]').length||0;
      return text.length>20&&images>=2&&controls>=2;
    }"""
    try:
        await page.wait_for_function(ready_js,timeout=int(cfg.external_timeout*1000))
        task=await extractor.extract_task(page); title=(task.source_metadata.get('title') or '').lower()
        if ('annotation' in title or 'annotation' in (await page.title()).lower()) and len(task.images)>=2 and bool(task.prompt.strip()) and len(task.response_controls)>=2:
            return ExternalTaskState('EXTERNAL_TASK_READY',task,(time.perf_counter()-start)*1000)
    except Exception as exc:
        if classify_error(exc)=='BROWSER_CLOSED': return ExternalTaskState('EXTERNAL_PLATFORM_ERROR',None,(time.perf_counter()-start)*1000)
    return ExternalTaskState('EXTERNAL_PLATFORM_ERROR',None,(time.perf_counter()-start)*1000)

async def main() -> None:
    from app.browser.manager import BrowserManager
    cfg=Config(); require_diagnostics(cfg); manager=BrowserManager(cfg)
    print('='*64+'\nEXTERNAL TASK DIAGNOSTIC\n'+'='*64)
    try:
        page=await manager.start(); print('Chromium abierto.'); input('Inicia sesión manualmente, abre el proyecto y pulsa ENTER: ')
        live=[p for p in manager.context.pages if not p.is_closed()]
        page=live[-1] if live else page
        print('[INFO] Waiting for page stability...'); await wait_for_page_stable(page,cfg.external_detection_timeout_ms); print('[INFO] Page stable.')
        print('[INFO] Detecting external platform across pages and frames...')
        source,control=await find_external_control(manager.context)
        if control is not None:
            print('[INFO] Launching through the real Mindrift control.')
            external=await launch_external_from_ui(manager.context,source,control)
        else:
            url=await extract_external_platform_url(page,cfg.external_detection_timeout_ms,cfg.external_platform_detection_retries)
            if not url:
                print('\nEXTERNAL PLATFORM\nSTATUS: EXTERNAL_PLATFORM_NOT_FOUND'); return
            external=await open_external_platform(manager.context,url)
        print('\nEXTERNAL PLATFORM\nSTATUS: FOUND')
        state=await wait_for_external_task(external,cfg)
        application='READY' if state.status=='EXTERNAL_TASK_READY' else 'LOADING' if state.status=='EXTERNAL_PLATFORM_LOADING' else 'ERROR'
        task_status='READY' if state.task else 'LOADING' if state.status=='EXTERNAL_PLATFORM_LOADING' else 'ERROR'
        print(f'\nAPPLICATION\nSTATUS: {application}\n\nTASK\nSTATUS: {task_status}')
        if state.task:
            t=state.task; print(f'\nPROMPT\nSTATUS: {"FOUND" if t.prompt else "NOT FOUND"}\nTEXT:\n{sanitize(t.prompt)}\n\nSPECIFICATIONS\nSTATUS: {"FOUND" if t.specifications else "NOT FOUND"}\n'+'\n'.join(sanitize(x) for x in t.specifications))
            for i,img in enumerate(t.images,1): print(f'\nIMAGE {i}\nSTATUS: FOUND\ndimensions: {img.width}x{img.height}\nalt: {sanitize(img.alt)}\nelement: {img.element_type}\nsrc: {sanitize_url(img.src)}')
            for i,c in enumerate(t.response_controls,1): print(f'\nRESPONSE CONTROL {i}\nSTATUS: FOUND\ntag: {c.tag}\nrole: {c.attributes.get("role","")}\naria-label: {sanitize(c.attributes.get("aria-label",""))}')
        print(f'\nTOTAL EXTRACTION TIME: {state.elapsed_ms:.1f} ms')
    except Exception as exc:
        print(f'\nDIAGNOSTIC ERROR\nSTATUS: {classify_error(exc)}\nMESSAGE: {sanitize(str(exc))}')
    finally:
        await manager.close()
        print('\nNO RESPONSE SELECTED\nNO SUBMISSION PERFORMED')
if __name__=='__main__': asyncio.run(main())

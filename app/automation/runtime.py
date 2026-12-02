from __future__ import annotations

from app.performance import PerfTrace
from app.task.detector import TaskDetector
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from app.task.extractor import TaskExtractor

class AutomationRuntime:
    def __init__(self, manager, provider=None, extractor=None, detector=None):
        self.manager=manager; self.provider=provider; self.extractor=extractor or TaskExtractor(); self.detector=detector or TaskDetector(); self.page=None

    async def start(self, trace=None):
        trace=trace or PerfTrace()
        with trace.phase('connect_cdp'): self.page=await self.manager.start()
        return self.page

    async def annotation_page(self):
        for page in reversed(self.manager.context.pages):
            if not page.is_closed() and 'Annotation Tool' in await page.title(): return page
        return self.page

    async def wait_for_task(self, previous_signature=None, timeout_ms=15000, trace=None):
        trace=trace or PerfTrace()
        page=await self.annotation_page()
        with trace.phase('task_detection'):
            try:
                await self.detector.wait_for_task(page, timeout_ms, previous_signature)
            except PlaywrightTimeoutError:
                # Propagate timeouts to caller (handled as NO_TASK by main loop)
                raise
            except Exception as exc:
                msg = str(exc)
                if 'Connection closed' in msg or 'TargetClosedError' in msg:
                    # Attempt to reconnect via BrowserManager and retry once
                    page = await self.manager.start()
                    await self.detector.wait_for_task(page, timeout_ms, previous_signature)
                else:
                    raise
        return page

    async def capture(self, page=None, trace=None):
        trace=trace or PerfTrace(); page=page or await self.annotation_page()
        with trace.phase('context_capture'): return await self.extractor.capture_context(page)

    async def execute(self, choice, page=None, trace=None):
        trace=trace or PerfTrace(); page=page or await self.annotation_page(); before=await self.detector.get_task_signature(page)
        with trace.phase('execution'):
            choices=page.get_by_text(str(choice), exact=True)
            visible=[choices.nth(i) for i in range(await choices.count()) if await choices.nth(i).is_visible()]
            if not visible: raise RuntimeError(f'choice {choice} not visible')
            await visible[-1].click()
            await page.get_by_role('button', name='Submit', exact=True).click()
        with trace.phase('verification'):
            await self.detector.wait_for_submission(page,before)
        return True


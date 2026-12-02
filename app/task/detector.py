import asyncio
from time import monotonic

from playwright.async_api import TimeoutError as PlaywrightTimeoutError


class TaskDetector:
    ROOT_JS = """
      const scopes=['[data-testid="task"]','[data-testid*="annotation" i]','[data-testid*="task" i]','main','[role="main"]'];
      let root=document.body;
      for(const selector of scopes){
        const candidate=document.querySelector(selector);
        if(!candidate) continue;
        const candidateText=candidate.innerText||'';
        if(/Generated image 1|Generated image 2|Submit|prompt|criteria|evaluation/i.test(candidateText)||candidate.querySelector('input[type="password"],img,canvas,svg')){
          root=candidate;
          break;
        }
      }
    """
    # Support both classic "Generated image 1/2" tasks and style/which-image tasks that
    # may not include those exact strings but do present two images and radio buttons
    READY_JS = "() => {" + ROOT_JS + "const t=root?.innerText||'';const radios=document.querySelectorAll('input[type=\"radio\"]').length||0;const imgs=[...document.querySelectorAll('img')].filter(e=>e.complete&&e.naturalWidth>200).length;const readyA=/Generated image 1/i.test(t)&&/Generated image 2/i.test(t)&&/Submit/i.test(t);const readyB=radios>=2&&imgs>=2;return readyA||readyB}"
    SIGNATURE_JS = "() => {" + ROOT_JS + "return (root?.innerText||'').slice(0,12000)}"
    WAIT_TASK_JS = "previous => {" + ROOT_JS + "const text=root?.innerText||'';const radios=document.querySelectorAll('input[type=\"radio\"]').length||0;const imgs=[...document.querySelectorAll('img')].filter(e=>e.complete&&e.naturalWidth>200).length;const readyA=/Generated image 1/i.test(text)&&/Generated image 2/i.test(text)&&/Submit/i.test(text);const readyB=radios>=2&&imgs>=2;const ready=readyA||readyB;const signature=text.slice(0,12000);return ready&&(!previous||signature!==previous)}"
    PAGE_STATE_JS = "previous => {" + ROOT_JS + "const text=root?.innerText||'';const login=!!document.querySelector('input[type=\"password\"]')||/sign in|log in|login|iniciar sesi.n/i.test(text);if(login)return {kind:'LOGIN',signature:''};const radios=document.querySelectorAll('input[type=\"radio\"]').length||0;const imgs=[...document.querySelectorAll('img')].filter(e=>e.complete&&e.naturalWidth>200).length;const readyA=/Generated image 1/i.test(text)&&/Generated image 2/i.test(text)&&/Submit/i.test(text);const readyB=radios>=2&&imgs>=2;const ready=readyA||readyB;const signature=text.slice(0,12000);return ready&&(!previous||signature!==previous)?{kind:'TASK',signature}:false}"
    LOGIN_EXIT_JS = "() => {" + ROOT_JS + "const text=root?.innerText||'';return !document.querySelector('input[type=\"password\"]')&&!/sign in|log in|login|iniciar sesi.n/i.test(text)}"
    SUBMISSION_JS = "before => {" + ROOT_JS + "const text=(root?.innerText||'').slice(0,12000);return location.href!==before.url||text!==before.signature||/To the next task!|submitted|success|\\bOK\\b/i.test(text)}"

    async def is_task_available(self, page):
        try:
            if await page.evaluate(self.READY_JS):
                return True
        except Exception:
            pass
        for frame in getattr(page, 'frames', ())[1:]:
            try:
                if await frame.evaluate(self.READY_JS):
                    return True
            except Exception:
                continue
        return False

    async def wait_for_task(self, page, timeout=15000, previous_signature=None, poll_ms=3000):
        """Wait for task using short poll loops to tolerate transient CDP closures.

        Break the long wait into repeated short `page.wait_for_function` calls of
        `poll_ms` milliseconds. If no result in a poll, continue until overall
        timeout elapses. Other exceptions are propagated to the caller so higher
        layers can trigger reconnection.
        """
        deadline = None if not timeout else monotonic() + timeout / 1000
        arg = previous_signature or ""
        effective_poll = min(poll_ms, timeout) if timeout else poll_ms
        while True:
            try:
                await page.wait_for_function(self.WAIT_TASK_JS, arg=arg, timeout=effective_poll)
                return True
            except PlaywrightTimeoutError:
                # poll timed out, check overall deadline
                if deadline is not None and monotonic() >= deadline:
                    raise PlaywrightTimeoutError(f'no task within {timeout}ms')
                await asyncio.sleep(0)
                continue
            except Exception:
                # let caller handle connection errors (reconnect)
                raise

    async def wait_for_page_state(self, page, previous_signature=None, timeout=0):
        handle = await page.wait_for_function(self.PAGE_STATE_JS, arg=previous_signature or "", timeout=timeout)
        return await handle.json_value()

    async def wait_for_page_state_any_frame(self, page, previous_signature=None, timeout=0, poll_ms=400):
        """Like wait_for_page_state but also watches nested iframes.

        The task UI is served inside iframes, so a page-level wait_for_function
        never sees it. Frames come and go, so this re-reads page.frames on every
        poll instead of racing one waiter per frame.
        """
        deadline = None if not timeout else monotonic() + timeout / 1000
        arg = previous_signature or ""
        while True:
            login_state = None
            for index, frame in enumerate(page.frames):
                try:
                    state = await frame.evaluate(self.PAGE_STATE_JS, arg)
                except Exception:
                    continue
                if not state:
                    continue
                if state.get('kind') == 'TASK':
                    state['frame'] = frame
                    return state
                # A stray frame mentioning "log in" must not outrank a real task,
                # so only the top document may report LOGIN, and only if no
                # frame turned out to hold a task.
                if index == 0 and state.get('kind') == 'LOGIN':
                    login_state = dict(state, frame=frame)
            if login_state:
                return login_state
            if deadline is not None and monotonic() >= deadline:
                raise PlaywrightTimeoutError(f'no task state within {timeout}ms')
            await asyncio.sleep(poll_ms / 1000)

    async def wait_for_login_exit(self, page, timeout=0):
        await page.wait_for_function(self.LOGIN_EXIT_JS, timeout=timeout)
        return True

    async def wait_for_submission(self, page, before_signature, timeout=15000):
        await page.wait_for_function(
            self.SUBMISSION_JS,
            arg={"signature": before_signature, "url": page.url},
            timeout=timeout,
        )
        return True

    async def get_task_signature(self, page):
        try:
            return await page.evaluate(self.SIGNATURE_JS)
        except Exception:
            return ""

    async def find_task_frame(self, page):
        """Return the frame holding the task.

        The annotation platform nests the task inside iframes, so the top-level
        document is usually just a shell. Falls back to the page itself.
        """
        for frame in page.frames:
            try:
                if await frame.evaluate(self.READY_JS):
                    return frame
            except Exception:
                continue
        return page

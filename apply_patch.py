import re
from pathlib import Path
import difflib

def replace_file(path, new_text):
    p=Path(path)
    before = p.read_text()
    p.write_text(new_text)
    return before, new_text

# detector.py
p = Path('app/task/detector.py')
s = p.read_text()
old_pat = re.compile(r"async def wait_for_task\([\s\S]*?return True\n", re.M)
new_block = '''async def wait_for_task(self, page, timeout=15000, previous_signature=None, poll_ms=3000):
        """Wait for task using short poll loops to tolerate transient CDP closures.

        Break the long wait into repeated short `page.wait_for_function` calls of
        `poll_ms` milliseconds. If no result in a poll, continue until overall
        timeout elapses. Other exceptions are propagated to the caller so higher
        layers can trigger reconnection.
        """
        deadline = None if not timeout else monotonic() + timeout / 1000
        arg = previous_signature or ""
        while True:
            try:
                await page.wait_for_function(self.WAIT_TASK_JS, arg=arg, timeout=poll_ms)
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
'''
if not old_pat.search(s):
    print('ERROR: detector.wait_for_task pattern not found')
    raise SystemExit(1)
ns = old_pat.sub(new_block, s, count=1)

# runtime.py
pr = Path('app/automation/runtime.py')
rs = pr.read_text()
old_pat_r = re.compile(r"async def wait_for_task\([\s\S]*?return page\n", re.M)
new_block_r = '''async def wait_for_task(self, previous_signature=None, timeout_ms=15000, trace=None):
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
'''
if not old_pat_r.search(rs):
    print('ERROR: runtime.wait_for_task pattern not found')
    raise SystemExit(1)
# ensure import for PlaywrightTimeoutError
if 'TimeoutError as PlaywrightTimeoutError' not in rs:
    rs = rs.replace('from app.task.detector import TaskDetector', 'from app.task.detector import TaskDetector\nfrom playwright.async_api import TimeoutError as PlaywrightTimeoutError')

rrs = old_pat_r.sub(new_block_r, rs, count=1)

# lab_runtime.py
pl = Path('app/automation/lab_runtime.py')
ls = pl.read_text()
# replace __init__
old_init = re.compile(r"class LabRuntime:\n\s+def __init__\(self, detector=None\):[\s\S]*?\n\s+", re.M)
new_init = 'class LabRuntime:\n    def __init__(self, detector=None, manager=None):\n        self.detector = detector or LabDetector()\n        self.manager = manager\n\n'
if not re.search(r"def __init__\(self, detector=None\):", ls):
    print('ERROR: LabRuntime.__init__ pattern not found')
    raise SystemExit(1)
ls2 = re.sub(r"def __init__\(self, detector=None\):\n\s+self.detector = detector or LabDetector\(\)\n", "def __init__(self, detector=None, manager=None):\n        self.detector = detector or LabDetector()\n        self.manager = manager\n", ls, count=1)

# replace submit function
old_submit_pat = re.compile(r"async def submit\(self, page, previous_signature=None, timeout=30000\):[\s\S]*?return True\n", re.M)
new_submit = '''async def submit(self, page, previous_signature=None, timeout=30000, poll_ms=3000):
        await self.detector.wait_for_submit_enabled(page, timeout=timeout)
        button = page.locator('form button[type="submit"], button[type="submit"]').first
        await button.click(timeout=10000)
        if previous_signature:
            deadline = None if not timeout else monotonic() + timeout / 1000
            arg = previous_signature
            while True:
                try:
                    await page.wait_for_function(SUBMITTED_JS, arg=arg, timeout=poll_ms)
                    break
                except PlaywrightTimeoutError:
                    if deadline is not None and monotonic() >= deadline:
                        raise PlaywrightTimeoutError(f'no submission within {timeout}ms')
                    continue
                except Exception as exc:
                    msg = str(exc)
                    if ('Connection closed' in msg or 'TargetClosedError' in msg) and self.manager:
                        # attempt to reconnect and retry
                        page = await self.manager.start()
                        continue
                    raise
        return True
'''
if not old_submit_pat.search(ls2):
    print('ERROR: LabRuntime.submit pattern not found')
    raise SystemExit(1)
ls3 = old_submit_pat.sub(new_submit, ls2, count=1)
# ensure imports
if 'TimeoutError as PlaywrightTimeoutError' not in ls3:
    ls3 = ls3.replace('import logging', 'import logging\nfrom playwright.async_api import TimeoutError as PlaywrightTimeoutError\nfrom time import monotonic')
elif 'monotonic' not in ls3:
    ls3 = ls3.replace('import logging', 'import logging\nfrom time import monotonic')

# main.py: replace runtime instantiation
pm = Path('app/main.py')
ms = pm.read_text()
if 'runtime = LabRuntime(detector=detector)' not in ms:
    print('ERROR: instantiation line not found in main.py')
    raise SystemExit(1)
ms2 = ms.replace('runtime = LabRuntime(detector=detector)', 'runtime = LabRuntime(detector=detector, manager=manager)')

# write files
p.write_text(ns)
pr.write_text(rrs)
pl.write_text(ls3)
pm.write_text(ms2)

# produce unified diffs
for path, before_text, after_text in [('app/task/detector.py', s, ns), ('app/automation/runtime.py', rs, rrs), ('app/automation/lab_runtime.py', ls, ls3), ('app/main.py', ms, ms2)]:
    print('--- Diff for', path, '---')
    before_lines = before_text.splitlines(keepends=False)
    after_lines = after_text.splitlines(keepends=False)
    for line in difflib.unified_diff(before_lines, after_lines, fromfile=path, tofile=path, lineterm=''):
        print(line)

print('\nPatch applied successfully')

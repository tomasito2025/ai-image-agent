"""Navigates from the Mindrift shell to the external labeling platform.

Mindrift itself never hosts the task. It renders a "Your Platform Link" panel
in a nested iframe with an "Open External Platform" anchor; clicking it opens
the real annotation tool (label-*.azurewebsites.net) in a new tab. Everything
the agent evaluates lives on that page.
"""
from __future__ import annotations

import asyncio
import logging
import re

log = logging.getLogger('agent')

LINK_TEXTS = ('open external platform', 'external platform', 'annotation tool')
LAB_URL_PATTERN = re.compile(r'(label-[\w-]+\.[\w.-]*azurewebsites\.net|/annotation/)', re.I)
MINDRIFT_HOSTS = ('mindrift.toloka.ai', 'workspace.toloka.ai', 'a9s.toloka.ai')

READY_JS = """() => {
  const text = (document.body?.innerText || '');
  const radios = document.querySelectorAll('input[type="radio"][name="selected_image"]').length
    || document.querySelectorAll('input[type="radio"]').length;
  const loaded = [...document.querySelectorAll('img')].filter(e => e.complete && e.naturalWidth > 200).length;
  return /Generated image 1/i.test(text) && /Generated image 2/i.test(text) && radios >= 2 && loaded >= 2;
}"""


def is_lab_page(page) -> bool:
    """True when the URL looks like the external annotation tool, not Mindrift."""
    try:
        url = page.url or ''
    except Exception:
        return False
    if not url.startswith('http'):
        return False
    if any(host in url for host in MINDRIFT_HOSTS):
        return False
    return bool(LAB_URL_PATTERN.search(url))


def find_lab_page(context):
    """Return an already-open lab tab, preferring the most recently opened."""
    for page in reversed(context.pages):
        if not page.is_closed() and is_lab_page(page):
            return page
    return None


async def find_external_link(context):
    """Locate the 'Open External Platform' control across every tab and frame.

    The panel is inside a cross-origin iframe, so a page-level query misses it.
    """
    for page in reversed(context.pages):
        if page.is_closed():
            continue
        for frame in page.frames:
            for text in LINK_TEXTS:
                try:
                    candidates = frame.get_by_role('link', name=re.compile(text, re.I))
                    count = await candidates.count()
                except Exception:
                    continue
                for index in range(count):
                    candidate = candidates.nth(index)
                    try:
                        if await candidate.is_visible():
                            return page, candidate
                    except Exception:
                        continue
    return None, None


async def open_lab(context, timeout_ms=25000):
    """Return the lab page, clicking through Mindrift's link when needed.

    Clicks the real anchor rather than navigating to its href directly so the
    signed redirect keeps its opener and referrer.
    """
    existing = find_lab_page(context)
    if existing is not None:
        log.info('LAB_TAB_REUSED url=%s', existing.url[:100])
        return existing

    source, link = await find_external_link(context)
    if link is None:
        raise RuntimeError(
            'external platform link not found - open the Mindrift task so the '
            '"Open External Platform" panel is visible'
        )

    popup_task = asyncio.create_task(context.wait_for_event('page', timeout=timeout_ms))
    try:
        await link.click(timeout=timeout_ms)
        lab = await popup_task
        log.info('LAB_OPENED_IN_NEW_TAB')
    except Exception:
        popup_task.cancel()
        await asyncio.gather(popup_task, return_exceptions=True)
        lab = source
        log.info('LAB_OPENED_IN_SAME_TAB')

    try:
        await lab.wait_for_load_state('domcontentloaded', timeout=timeout_ms)
    except Exception:
        pass
    return lab


async def wait_for_lab_ready(page, timeout_ms=30000):
    """Wait until both generated images have decoded and the radios exist."""
    await page.wait_for_function(READY_JS, timeout=timeout_ms)
    return True

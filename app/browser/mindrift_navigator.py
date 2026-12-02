"""
Autonomous Mindrift navigator.
Knows how to: detect login, find available tasks, click them,
open the external annotation lab (label-*.azurewebsites.net).

The two entry points used by app/main.py are:
  - open_lab(context, timeout_ms)  →  returns a Playwright Page (the lab)
  - ensure_on_mindrift(page)        →  navigates to Mindrift if not there
"""
from __future__ import annotations

import asyncio
import logging
import re
from playwright.async_api import TimeoutError as PlaywrightTimeout

log = logging.getLogger('agent')

MINDRIFT_BASE = 'https://mindrift.toloka.ai'

# URL patterns that identify the external annotation tool (NOT Mindrift itself)
_LAB_MARKERS = [
    'azurewebsites.net',
    'annotation-studio',
    'label-',
    'swan-worker',
    'toloka-endpoint.workers.dev',
    'a9s.toloka.ai/annotation',
]
_MINDRIFT_HOSTS = ('mindrift.toloka.ai', 'workspace.toloka.ai')


def _is_lab_url(url: str) -> bool:
    if not url or not url.startswith('http'):
        return False
    if any(h in url for h in _MINDRIFT_HOSTS):
        return False
    return any(m in url for m in _LAB_MARKERS)


def _is_mindrift_url(url: str) -> bool:
    return any(h in (url or '') for h in _MINDRIFT_HOSTS)


# ── helpers ───────────────────────────────────────────────────────────────────

async def _safe_pages(context):
    try:
        return [p for p in context.pages if not p.is_closed()]
    except Exception:
        return []


async def _find_lab_page(context):
    """Return an already-open annotation lab tab, or None."""
    for p in reversed(await _safe_pages(context)):
        try:
            if _is_lab_url(p.url or ''):
                log.info('[NAV] Existing lab tab found: %s', (p.url or '')[:80])
                return p
        except Exception:
            continue
    return None


async def _click_external_link(context, timeout_ms=20000):
    """Click 'Open External Platform' and return the lab page, or None."""
    TEXTS = [
        re.compile(r'open external platform', re.I),
        re.compile(r'external platform', re.I),
        re.compile(r'open task', re.I),
        re.compile(r'annotation tool', re.I),
    ]
    for p in reversed(await _safe_pages(context)):
        for frame in p.frames:
            for pattern in TEXTS:
                try:
                    link = frame.get_by_role('link', name=pattern).first
                    if not await link.count() or not await link.is_visible():
                        continue
                    log.info('[NAV] Clicking "%s" link', pattern.pattern)
                    popup_coro = context.wait_for_event('page', timeout=timeout_ms)
                    popup_task = asyncio.create_task(popup_coro)
                    try:
                        await link.click(timeout=6000)
                        lab = await popup_task
                        await lab.wait_for_load_state('domcontentloaded', timeout=timeout_ms)
                        log.info('[NAV] Lab opened in new tab: %s', (lab.url or '')[:80])
                        return lab
                    except Exception:
                        popup_task.cancel()
                        await asyncio.gather(popup_task, return_exceptions=True)
                        # Maybe it navigated in-place
                        if _is_lab_url(p.url or ''):
                            return p
                except Exception:
                    continue
    return None


async def _find_lab_frame(context):
    """
    If Mindrift embeds the lab in a cross-origin iframe, just return the iframe.
    Playwright Frame objects support evaluate, locator, etc., just like Pages.
    """
    for p in await _safe_pages(context):
        if not _is_mindrift_url(p.url or ''):
            continue
        for frame in p.frames:
            try:
                if frame.is_detached():
                    continue
            except Exception:
                continue
            url = frame.url or ''
            if _is_lab_url(url) and url != (p.url or ''):
                log.info('[NAV] Embedded lab iframe found: %s', url[:80])
                return frame
    return None


async def _click_available_task(context, timeout_ms=20000):
    """Find an available task on the Mindrift dashboard and click it."""
    SELECTORS = [
        # Direct task/project links
        'a[href*="/a9s?"]',
        'a[href*="task"]',
        'a[href*="project"]',
        # CTA buttons
        'button:has-text("Take task")',
        'button:has-text("Start task")',
        'button:has-text("Start")',
        'button:has-text("Open")',
        # Generic task cards/items
        '[class*="task-card"] a',
        '[class*="TaskItem"] a',
        '[class*="task-item"] a',
        '[class*="project-card"] a',
        '[data-testid*="task"]',
    ]
    pages = [p for p in await _safe_pages(context) if _is_mindrift_url(p.url or '')]
    if not pages:
        return False
    page = pages[0]
    for sel in SELECTORS:
        try:
            els = page.locator(sel)
            n = await els.count()
            for i in range(min(n, 3)):
                try:
                    el = els.nth(i)
                    if await el.is_visible():
                        log.info('[NAV] Clicking task element: %s (i=%d)', sel, i)
                        await el.click(timeout=6000)
                        await page.wait_for_timeout(3000)
                        return True
                except Exception:
                    continue
        except Exception:
            continue
    return False


# ── public API ────────────────────────────────────────────────────────────────

async def ensure_on_mindrift(page, timeout_ms=15000):
    """Navigate to Mindrift if the page isn't already there."""
    if not _is_mindrift_url(page.url or ''):
        log.info('[NAV] Navigating to mindrift.toloka.ai')
        await page.goto(MINDRIFT_BASE, wait_until='domcontentloaded', timeout=timeout_ms)
        await page.wait_for_timeout(2000)


async def wait_for_login(page, timeout_s: int = 300) -> bool:
    """
    Block until the user is logged into Mindrift (manual login).
    Returns True when logged in, False on timeout.
    """
    log.info('[NAV] Waiting for Mindrift login (up to %ds)…', timeout_s)
    deadline = asyncio.get_event_loop().time() + timeout_s
    while asyncio.get_event_loop().time() < deadline:
        url = page.url or ''
        try:
            content = await page.content()
        except Exception:
            content = ''
        logged_in = (
            _is_mindrift_url(url)
            and 'login' not in url.lower()
            and 'sign-in' not in url.lower()
            and any(kw in content.lower() for kw in ('task', 'project', 'dashboard', 'available'))
        )
        if logged_in:
            log.info('[NAV] Login detected')
            return True
        await asyncio.sleep(3)
    log.warning('[NAV] Login wait timed out after %ds', timeout_s)
    return False


async def open_lab(context, timeout_ms: int = 45000):
    """
    Main entry point used by app/main.py.

    Strategy:
    1. Already-open lab tab   → return it immediately
    2. Embedded cross-origin iframe  → return the frame
    3. "Open External Platform" link visible  → click it, return new tab
    4. Wait and loop until one of the above is found or timeout.
    """
    log.info('[NAV] Waiting for you to open a task in Mindrift...')
    deadline = asyncio.get_event_loop().time() + (timeout_ms / 1000)
    
    while asyncio.get_event_loop().time() < deadline:
        # 1. Existing lab tab
        lab = await _find_lab_page(context)
        if lab:
            return lab

        # 2. Embedded iframe
        lab = await _find_lab_frame(context)
        if lab:
            return lab

        # 3. External platform link
        lab = await _click_external_link(context, timeout_ms=5000)
        if lab:
            return lab
            
        await asyncio.sleep(2)

    raise RuntimeError(
        'Mindrift annotation lab not found. '
        'Make sure you are in the project and the task is visible.'
    )

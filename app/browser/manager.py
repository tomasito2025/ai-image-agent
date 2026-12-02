from __future__ import annotations

import asyncio
import logging
from time import monotonic
from typing import Optional

from playwright.async_api import async_playwright

from app.security.sanitizer import sanitize

log = logging.getLogger('agent')


class BrowserManager:
    """Manage connection to an existing browser via CDP.

    This manager prefers connecting over CDP to an externally started
    browser (e.g. Edge started with --remote-debugging-port=9222). It
    exposes `connect()` / `disconnect()` / `get_page()` and keeps a
    `context` attribute compatible with the rest of the code that expects
    a Playwright context-like object with `.pages` and `wait_for_event`.

    Playwright is used because it provides a robust async CDP client with
    `connect_over_cdp` and works well for attaching to an already-running
    browser without launching a new one.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self._playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self._lock = asyncio.Lock()

    # Backwards-compatible name used elsewhere in the codebase
    async def start(self):
        return await self.connect()

    async def connect(self, retries: int | None = None, backoff: float = 1.0):
        """Ensure we are connected to a browser and return a usable Page.

        Retries a few times on transient failures. Exceptions bubble up on
        permanent failure so callers can decide how to recover.
        """
        async with self._lock:
            if self.page is not None:
                try:
                    if not self.page.is_closed():
                        self._configure_page(self.page)
                        return self.page
                except Exception:
                    # stale page object; continue to reconnect
                    pass

            retries = retries if retries is not None else getattr(self.cfg, 'max_retries', 2)
            last_exc = None
            for attempt in range(max(1, retries)):
                try:
                    if not self._playwright:
                        self._playwright = await async_playwright().start()

                    if getattr(self.cfg, 'browser_cdp_mode', False):
                        cdp_url = getattr(self.cfg, 'browser_cdp_url', '')
                        self.browser = await self._playwright.chromium.connect_over_cdp(cdp_url)
                        # Use the first context of the connected browser
                        self.context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
                        pages = list(self.context.pages)
                        if pages:
                            self.page = pages[0]
                        else:
                            # create a new page in the connected browser
                            self.page = await self.context.new_page()
                    else:
                        profile = getattr(self.cfg, 'browser_profile_dir', '.browser-profile')
                        headless = not getattr(self.cfg, 'browser_headless', False)
                        channel = getattr(self.cfg, 'browser_channel', None)
                        self.context = await self._playwright.chromium.launch_persistent_context(profile, headless=headless, channel=channel)
                        self.browser = self.context
                        pages = list(self.context.pages)
                        self.page = pages[0] if pages else await self.context.new_page()

                    # sensible default timeouts
                    self._configure_page(self.page)

                    # Log sanitized URL (do not leak tokens/cookies)
                    try:
                        url = sanitize(getattr(self.cfg, 'browser_cdp_url', '') or '')
                        log.info('[CDP] CDP_CONNECTED url=%s', url[:140])
                    except Exception:
                        log.info('[CDP] CDP_CONNECTED')

                    return self.page

                except Exception as exc:  # transient failure; try again
                    last_exc = exc
                    msg = str(exc)
                    log.warning('CDP connect attempt %d failed: %s', attempt + 1, sanitize(msg))
                    # ensure we clean up partially-opened resources before retrying
                    try:
                        await self.disconnect()
                    except Exception:
                        pass
                    # exponential-ish backoff
                    await asyncio.sleep(backoff * (1 + attempt * 0.5))
                    continue

            # If we get here, all attempts failed
            raise last_exc

    def _configure_page(self, page):
        try:
            page.set_default_timeout(getattr(self.cfg, 'dom_timeout', 1500))
            page.set_default_navigation_timeout(getattr(self.cfg, 'page_load_timeout', 8000))
        except Exception:
            pass

    async def get_page(self):
        """Return a usable Page, reconnecting if necessary."""
        if self.page is not None:
            try:
                if not self.page.is_closed():
                    return self.page
            except Exception:
                pass
        return await self.connect()

    async def disconnect(self):
        """Close the page/browser/context and stop Playwright gracefully."""
        async with self._lock:
            # close page
            try:
                if self.page and not self.page.is_closed():
                    try:
                        await self.page.close()
                    except Exception:
                        pass
            except Exception:
                pass

            # close browser/context
            try:
                if self.browser:
                    try:
                        await self.browser.close()
                    except Exception:
                        pass
            except Exception:
                pass

            # stop playwright runtime
            try:
                if self._playwright:
                    await self._playwright.stop()
            except Exception:
                pass

            self.page = None
            self.context = None
            self.browser = None
            self._playwright = None

    # Alias for older code that calls close()
    async def close(self):
        await self.disconnect()


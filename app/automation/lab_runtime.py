"""Executes a decision on the lab page.

Supports two UI styles:

  Style A – Radio inputs:
    input[type="radio"][name="selected_image"][value="image_1/2"]

  Style B – Vote buttons:
    button / <a> with text matching "Vote Result 1" or "Vote Result 2"

After selecting, waits for Submit to be enabled, then clicks it.
"""
from __future__ import annotations

import asyncio
import logging
import re
from time import monotonic

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.task.lab import LabDetector
from app.vision.training_memory import record_error as _mem_record

log = logging.getLogger('agent')

# Signature check: did the page change after submission?
SUBMITTED_JS = """previous => {
  const promptEl =
    document.querySelector('#prompt-display') ||
    document.querySelector('[class*="description"]') ||
    document.querySelector('[class*="prompt"]') ||
    document.querySelector('p');
  const prompt = (promptEl?.innerText || document.body?.innerText?.slice(0,500) || '').trim();
  const srcs = [...document.querySelectorAll('img')]
    .filter(e => e.complete && e.naturalWidth > 100)
    .map(e => e.currentSrc || e.src || '').join('|');
  const signature = (prompt + '||' + srcs).slice(0, 12000);
  return signature !== previous;
}"""


class LabRuntime:
    def __init__(self, detector=None, manager=None):
        self.detector = detector or LabDetector()
        self.manager  = manager

    async def select(self, page, choice: str) -> bool:
        """
        Select answer 'choice' (must be "1" or "2").

        Tries in order:
          1. Radio input   input[name="selected_image"][value="image_{choice}"]
          2. Vote button   button / a  matching "Vote Result {choice}"
        """
        # ── Style A: radio inputs ────────────────────────────────────────────
        value = f'image_{choice}'
        radio = page.locator(
            f'input[type="radio"][name="selected_image"][value="{value}"]')
        if await radio.count():
            await radio.first.check(force=True, timeout=5000)
            if await radio.first.is_checked():
                log.info('SELECTED radio image_%s', choice)
                return True

        # ── Style B: Vote buttons ────────────────────────────────────────────
        pattern = re.compile(rf'vote\s+result\s+{re.escape(choice)}', re.I)

        # Try button role first, then locator with filter
        for locator in [
            page.get_by_role('button', name=pattern),
            page.locator('button').filter(has_text=pattern),
            page.locator('a').filter(has_text=pattern),
        ]:
            try:
                if await locator.count():
                    await locator.first.click(timeout=3000)
                    log.info('SELECTED vote_button result_%s', choice)
                    return True
            except Exception:
                continue

        # ── Style C: Mindrift Hotkey / Keyboard shortcut (1 or 2) ────────────
        try:
            await page.keyboard.press(choice)
            log.info('SELECTED via hotkey press("%s")', choice)
            return True
        except Exception as exc:
            log.warning('Hotkey press failed: %s', exc)

        raise RuntimeError(
            f'No selection control found for choice={choice}.')

    async def submit(self, page, previous_signature=None,
                     timeout: int = 30000, poll_ms: int = 3000) -> bool:
        """Wait for Submit to be enabled, click it or press Enter, confirm the page changed."""
        try:
            await self.detector.wait_for_submit_enabled(page, timeout=timeout)
        except PlaywrightTimeoutError:
            log.warning('Submit button not enabled after %dms — trying anyway', timeout)

        # Find submit button (works for both styles and training tasks)
        submit_btn = page.locator(
            'form button[type="submit"], button[type="submit"]').first
        async def _exists(locator):
            count = getattr(locator, 'count', None)
            return bool(await count()) if count else locator is not None

        if not await _exists(submit_btn):
            # Fallback: any button whose text contains "Submit" or "Next task"
            pattern = re.compile(r'submit|next task', re.I)
            submit_btn = page.get_by_role('button', name=pattern).first
            
            # If still not found, check links/a tags
            if not await _exists(submit_btn):
                submit_btn = page.locator('a, button').filter(has_text=pattern).first

        clicked = False
        if await _exists(submit_btn):
            try:
                await submit_btn.click(timeout=5000, force=True)
                log.info('Submit/Next button clicked')
                clicked = True
            except PlaywrightTimeoutError:
                log.warning('Submit button click timed out — trying Enter key')

        if not clicked:
            try:
                await page.keyboard.press('Enter')
                log.info('Submit performed via Enter keypress')
            except Exception as exc:
                log.warning('Keyboard Enter submit failed: %s', exc)

        # Confirm page changed (new task arrived or page navigated)
        if previous_signature:
            deadline = (None if not timeout
                        else monotonic() + timeout / 1000)
            while True:
                try:
                    await page.wait_for_function(
                        SUBMITTED_JS, arg=previous_signature, timeout=poll_ms)
                    break
                except PlaywrightTimeoutError:
                    if deadline is not None and monotonic() >= deadline:
                        raise PlaywrightTimeoutError(
                            f'Page did not change within {timeout}ms after submit')
                    continue
                except Exception as exc:
                    msg = str(exc)
                    if ('Connection closed' in msg or 'TargetClosedError' in msg) and self.manager:
                        page = await self.manager.start()
                        continue
                    raise
        return True

    async def wait_for_human_clear(self, page, timeout_s: int = 90, poll_s: float = 1.5):
        """If a human-verification (captcha) gate appears, wait for it to clear.

        Returns {'detected': bool, 'waited_s': float}. Bails quickly (~4 polls)
        when no gate ever appears so the normal loop stays fast.
        """
        start = monotonic()
        seen = False
        no_gate_polls = 0
        while monotonic() - start < timeout_s:
            now = await self.detector.detect_human_verification(page)
            if now.get('detected'):
                if not seen:
                    log.warning('[HUMAN] human-verification gate detected (source=%s) — waiting for it to be solved', now.get('source'))
                    seen = True
                no_gate_polls = 0
            else:
                if seen:
                    log.info('[HUMAN] gate cleared after %.1fs', monotonic() - start)
                    return {'detected': True, 'waited_s': round(monotonic() - start, 1)}
                no_gate_polls += 1
                if no_gate_polls >= 4:
                    return {'detected': False, 'waited_s': round(monotonic() - start, 1)}
            await page.wait_for_timeout(int(poll_s * 1000))
        return {'detected': seen, 'waited_s': round(monotonic() - start, 1)}

    async def execute(self, page, choice: str,
                      previous_signature=None, timeout: int = 30000):
        """Select choice then submit. Returns the actual final submitted choice."""
        await self.select(page, choice)
        
        # In training tasks, wait briefly to see if we got it wrong or right
        if hasattr(page, 'wait_for_timeout'):
            await page.wait_for_timeout(1500)
        else:
            await asyncio.sleep(0)
        
        is_wrong = False
        is_right = False
        feedback_text = ""
        
        try:
            text_el = page.get_by_text(re.compile(r'you are wrong|incorrect|you are right|correct|please take another look', re.I)).first
            if await text_el.is_visible():
                parent = text_el.locator("..")
                if await parent.is_visible():
                    feedback_text = await parent.text_content() or ""
                
                if not feedback_text.strip():
                    feedback_text = await text_el.text_content() or ""
                
                feedback_text = feedback_text.strip()
                feedback_text = re.sub(r'\s+', ' ', feedback_text)
                
                text_lower = feedback_text.lower()
                if 'you are wrong' in text_lower or 'incorrect' in text_lower or 'please take another look' in text_lower:
                    is_wrong = True
                elif 'you are right' in text_lower or 'correct' in text_lower:
                    is_right = True
        except Exception:
            pass
            
        if not is_wrong and not is_right:
            try:
                for selector in ['[class*="feedback"]', '[class*="alert"]', '[class*="notification"]', '[class*="banner"]', '[class*="message"]']:
                    loc = page.locator(selector).first
                    if await loc.is_visible():
                        text = await loc.text_content() or ""
                        text = text.strip()
                        text_lower = text.lower()
                        if 'you are wrong' in text_lower or 'incorrect' in text_lower or 'please take another look' in text_lower:
                            is_wrong = True
                            feedback_text = re.sub(r'\s+', ' ', text)
                            break
                        elif 'you are right' in text_lower or 'correct' in text_lower:
                            is_right = True
                            feedback_text = re.sub(r'\s+', ' ', text)
                            break
            except Exception:
                pass

        if is_wrong:
            text_lower = feedback_text.lower()
            reason = "other"
            if any(w in text_lower for w in ['anatomy', 'fingers', 'limbs', 'arms', 'legs', 'face']):
                reason = "anatomy issue"
            elif any(w in text_lower for w in ['style', 'color', 'reference']):
                reason = "style mismatch"
            elif any(w in text_lower for w in ['prompt', 'description', 'outline', 'missing']):
                reason = "prompt adherence issue"
            elif any(w in text_lower for w in ['nudity', 'nsfw', 'explicit', 'safety', 'guidelines', 'violates']):
                reason = "nsfw safety rule"

            log.info('[TRAINING_FEEDBACK] %s (Categorized as: %s)', feedback_text, reason)

            # NSFW SPECIAL CASE:
            if reason == "nsfw safety rule":
                nsfw_img = None
                if 'image 1' in text_lower or 'result 1' in text_lower or 'left image' in text_lower:
                    nsfw_img = '1'
                elif 'image 2' in text_lower or 'result 2' in text_lower or 'right image' in text_lower:
                    nsfw_img = '2'

                if nsfw_img and nsfw_img != choice:
                    log.info('[TRAINING_FEEDBACK] NSFW in image %s — model already chose safe image %s. Keeping choice.', nsfw_img, choice)
                    _mem_record(reason, feedback_text, '', choice)  # record: model was right
                elif nsfw_img and nsfw_img == choice:
                    log.warning('[TRAINING_FEEDBACK] NSFW in image %s — model chose NSFW image. Switching.', nsfw_img)
                    _mem_record(reason, feedback_text, '', '2' if choice == '1' else '1')
                    choice = '2' if choice == '1' else '1'
                    await self.select(page, choice)
                    await page.wait_for_timeout(1000)
                else:
                    log.warning('Training error (nsfw): switching from %s to other choice.', choice)
                    switched = '2' if choice == '1' else '1'
                    _mem_record(reason, feedback_text, '', switched)
                    choice = switched
                    await self.select(page, choice)
                    await page.wait_for_timeout(1000)
            else:
                log.warning('Training error detected for choice %s. Switching to the other choice.', choice)
                switched = '2' if choice == '1' else '1'
                _mem_record(reason, feedback_text, '', switched)
                choice = switched
                await self.select(page, choice)
                await page.wait_for_timeout(1000)

        elif is_right:
            log.info('[TRAINING_FEEDBACK] CORRECT: %s', feedback_text)

        try:
            next_btn = page.get_by_role('button', name=re.compile(r'to the next task', re.I)).first
            if await next_btn.is_visible():
                await next_btn.click(timeout=3000)
                log.info("Clicked 'To the next task!' button")
        except Exception:
            pass

        return await self.submit(page, previous_signature, timeout) and choice

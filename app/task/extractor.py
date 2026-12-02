import re
import logging
from .models import TaskData, ImageData, ResponseControl
from .context import TaskContext
from app.security.sanitizer import sanitize

logger = logging.getLogger('agent')

class TaskExtractor:
    async def _snapshot(self, page):
        """Take a DOM snapshot and return a serializable structure with images and controls."""
        return await page.evaluate("""() => {
            const attrs = e => Object.fromEntries([...e.attributes].map(a => [a.name, a.value]));
            const visible = e => { try { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; } catch (err) { return false; } };

            // Try to find the task scope first
            const scopes = ['[data-testid="task"]','[data-testid*="annotation" i]','[data-testid*="task" i]','main','[role="main"]'];
            let scope_selector = 'body', root = document.body;
            for (const selector of scopes) {
                const candidate = document.querySelector(selector);
                if (!candidate) continue;
                const text = candidate.innerText || '';
                if (/Generated image 1|prompt|criteria|evaluation|Which image better/i.test(text) || candidate.querySelector('img,canvas,svg,[style*="background-image"]')) {
                    scope_selector = selector;
                    root = candidate;
                    break;
                }
            }

            // IMAGE EXTRACTION: prefer explicit comparison-image selectors
            let images = Array.from(root.querySelectorAll('[data-test*="image" i], .comparison-image, img.task-image'))
                .filter(visible)
                .map((e, dom_index) => {
                    const bg = getComputedStyle(e).backgroundImage || '';
                    const src = e.currentSrc || e.src || (bg && bg !== 'none' ? bg : '');
                    const r = e.getBoundingClientRect();
                    return { index: dom_index, dom_index, scope_selector, element_type: e.tagName.toLowerCase(), src: src || '', alt: e.alt || e.getAttribute('aria-label') || '', width: e.naturalWidth || Math.round(r.width) || 0, height: e.naturalHeight || Math.round(r.height) || 0, nearby_text: (e.parentElement?.innerText || '').slice(0,300), attributes: attrs(e) };
                });

            // Fallback: first two sufficiently large images
            if (images.length < 2) {
                const allImgs = Array.from(root.querySelectorAll('img')).filter(visible);
                const big = allImgs.filter(img => (img.naturalWidth || img.width) > 200 && (img.naturalHeight || img.height) > 200).slice(0,2).map((e, dom_index) => {
                    const bg = getComputedStyle(e).backgroundImage || '';
                    const src = e.currentSrc || e.src || (bg && bg !== 'none' ? bg : '');
                    const r = e.getBoundingClientRect();
                    return { index: dom_index, dom_index, scope_selector, element_type: e.tagName.toLowerCase(), src: src || '', alt: e.alt || e.getAttribute('aria-label') || '', width: e.naturalWidth || Math.round(r.width) || 0, height: e.naturalHeight || Math.round(r.height) || 0, nearby_text: (e.parentElement?.innerText || '').slice(0,300), attributes: attrs(e) };
                });
                images = images.concat(big).slice(0,2);
            }

            // PROMPT EXTRACTION
            let prompt = '';
            const h = root.querySelector('h1, h2, [class*="prompt" i]');
            if (h && h.innerText && h.innerText.trim()) prompt = h.innerText.trim();
            if (!prompt) {
                const ps = Array.from(root.querySelectorAll('p'));
                const found = ps.find(p => /\bimage\b|which image|compare|better/i.test(p.innerText || ''));
                if (found) prompt = (found.innerText || '').trim();
            }

            // CONTROLS: radios first
            const controls = [];
            Array.from(root.querySelectorAll('input[type="radio"]')).forEach(radio => {
                if (!visible(radio)) return;
                const labelEl = radio.labels && radio.labels[0];
                const label = (labelEl && labelEl.innerText) || radio.getAttribute('aria-label') || radio.value || '';
                controls.push({ index: controls.length, value: radio.value || '', text: (label||'').trim(), tag: radio.tagName.toLowerCase(), attributes: attrs(radio) });
            });

            // Buttons fallback
            if (controls.length === 0) {
                Array.from(root.querySelectorAll('button')).forEach(btn => {
                    if (!visible(btn)) return;
                    const txt = (btn.innerText || '').trim();
                    if (/\bleft\b|\bright\b|\bfirst\b|\bsecond\b|\boption\b|\bimage\b|\bchoose\b|\bselect\b/i.test(txt)) {
                        controls.push({ index: controls.length, value: btn.getAttribute('data-value') || '', text: txt, tag: btn.tagName.toLowerCase(), attributes: attrs(btn) });
                    }
                });
            }

            return { url: location.href, title: document.title || '', body: root?.innerText || '', prompt_text: prompt, images, controls };
        """)

    def _parts(self, s):
        return [x.strip() for x in re.split(r'\n+', s or '') if x.strip()]

    def _prompt(self, d):
        prompt = (d.get('prompt_text') or '').strip()
        if prompt:
            return prompt, []
        lines = self._parts(d.get('body', ''))
        for i, line in enumerate(lines):
            match = re.match(r'^(?:source\s+context\s*/\s*)?prompt\s*:\s*(.+)$', line, re.I)
            if match:
                return match.group(1).strip(), []
            if re.match(r'^(?:source\s+context\s*/\s*)?prompt\s*$', line, re.I) and i + 1 < len(lines):
                return lines[i + 1], []
        keys = ('which image', 'compare', 'choose', 'better', 'describe')
        for line in lines:
            if any(k in line.lower() for k in keys):
                return line, []
        return (d.get('title') or '').strip(), []

    def _specs(self, d):
        keys = ('specification','criteria','criterion','instructions','evaluation','reglas','criterios','especificaciones')
        return [x for x in self._parts(d.get('body','')) if any(k in x.lower() for k in keys)]

    def _images(self, d):
        out = []
        for i, x in enumerate(d.get('images', [])):
            # basic filtering: avoid tiny images, logos, icons
            blob = (x.get('alt','') + ' ' + x.get('nearby_text','') + ' ' + x.get('src','')).lower()
            if x.get('width',0) < 50 or x.get('height',0) < 50:
                continue
            if any(k in blob for k in ('logo','avatar','icon','favicon','banner','advert')):
                continue
            confidence = 1.0
            out.append(ImageData(i+1, x.get('element_type'), sanitize(x.get('src','')), x.get('alt',''), x.get('width',0), x.get('height',0), x.get('nearby_text',''), x.get('attributes',{}), confidence, x.get('dom_index',0), x.get('scope_selector','')))
        # ensure we return up to 2 images
        return out[:2]

    def _controls(self, d):
        out = []
        for x in d.get('controls',[]):
            val = str(x.get('value','')).strip()
            text = (x.get('text') or '').strip()
            # normalize values for common patterns
            if not val:
                # try to infer 1/2 from text
                m = re.search(r'\b(left|first|1)\b', text, re.I)
                if m:
                    val = '1'
                else:
                    m2 = re.search(r'\b(right|second|2)\b', text, re.I)
                    if m2:
                        val = '2'
            if not text and val:
                text = val
            if val:
                out.append(ResponseControl(val, text, x.get('tag'), x.get('attributes',{}), 0.9))

        # if still empty, try fallback: create two generic choices if two images exist
        if not out and len(d.get('images',[])) >= 2:
            out.append(ResponseControl('1','Left', 'button', {}, 0.9))
            out.append(ResponseControl('2','Right', 'button', {}, 0.9))
        return out

    async def capture_context(self, page):
        d = await self._snapshot(page)
        task_prompt, candidates = self._prompt(d)
        context = TaskContext(page, d.get('url',''), d.get('title',''), d.get('body',''), d.get('images',[]), d.get('controls',[]), task_prompt, self._specs(d), {'prompt_candidates': candidates}, raw=d)

        # Detailed logging
        try:
            imgs = context.raw.get('images', [])
            ctrls = context.raw.get('controls', [])
            logger.info(f"EXTRACTION: Captured url={context.url} images={len(imgs)} controls={len(ctrls)} title={context.title!r}")
            if imgs:
                logger.info(f"EXTRACTION: first image src={sanitize(imgs[0].get('src',''))[:200]}")
            logger.info(f"EXTRACTION: prompt_preview={(task_prompt or '')[:200]!r}")
        except Exception as exc:
            logger.debug("EXTRACTION: logging failed: %s", str(exc))
        return context

    async def extract_prompt(self, page):
        return (await self.capture_context(page)).prompt

    async def extract_specifications(self, page):
        return (await self.capture_context(page)).instructions

    async def extract_images(self, page):
        context = await self.capture_context(page)
        imgs = self._images(context.raw)
        logger.info(f"Extracted images: {len(imgs)}")
        if imgs:
            logger.info(f"Extracted images first URL: {imgs[0].src}")
        return imgs

    async def extract_response_controls(self, page):
        context = await self.capture_context(page)
        ctrls = self._controls(context.raw)
        logger.info("Found controls: %s", [c.text or c.value for c in ctrls])
        return ctrls

    async def extract_task(self, page, context=None):
        context = context or await self.capture_context(page)
        d = context.raw
        images = self._images(d)
        controls = self._controls(d)
        task_prompt = context.prompt or ''

        # Validation logging
        if len(images) < 2:
            logger.warning("EXTRACTOR: Menos de 2 imágenes (found=%d)", len(images))
        if not task_prompt:
            logger.warning("EXTRACTOR: Sin prompt")
        if len(controls) < 2:
            logger.warning("EXTRACTOR: Menos de 2 opciones (found=%d)", len(controls))

        logger.info(f"EXTRACTOR: Returning TaskData images={len(images)} controls={len(controls)} prompt_present={bool(task_prompt)}")

        return TaskData(task_prompt, context.instructions, images, controls, {'title': sanitize(d.get('title','')), 'prompt_candidates': context.task_metadata.get('prompt_candidates',[])})

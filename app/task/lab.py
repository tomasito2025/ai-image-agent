"""Detection and extraction for the external annotation tool (the "lab").

Supports TWO lab UI styles:

  Style A – Radio-input style (original):
    #prompt-display                         structured prompt
    img[alt^="Generated image N"]           the two images
    input[type="radio"][name="selected_image"][value="image_1/2"]
    form button[type="submit"]

  Style B – Vote-button style (current Mindrift/Reindeer):
    Prompt text near the top of the page
    Three image panels (Result 1 | Reference | Result 2)
    button / a with text matching "Vote Result 1" / "Vote Result 2"
    button "Submit"

The JS helpers auto-detect which style is active so the Python layer
never needs to know.
"""
from __future__ import annotations

import re

from app.security.sanitizer import sanitize
from app.task.context import TaskContext
from app.task.models import ImageData, ResponseControl, TaskData

# ── Detection helpers (JS) ────────────────────────────────────────────────────

IS_LAB_JS = """() => !!(
  document.querySelector('#prompt-display') ||
  document.querySelector('input[name="selected_image"]') ||
  [...document.querySelectorAll('button,a')].some(
    b => /vote\\s+result\\s*\\d/i.test(b.textContent || b.innerText || '')
  )
)"""

READY_JS = """() => {
  const hasVote = [...document.querySelectorAll('button,a')].filter(
    b => /vote\\s+result\\s*\\d/i.test(b.textContent || b.innerText || '')
  ).length >= 2;
  const hasRadio = document.querySelectorAll(
    'input[type="radio"][name="selected_image"]'
  ).length >= 2;
  const largeImgs = [...document.querySelectorAll('img')].filter(
    e => e.complete && e.naturalWidth > 100 && e.naturalHeight > 100
  ).length;
  const bodyLen = (document.body?.innerText || '').trim().length;
  return (hasVote || hasRadio) && largeImgs >= 2 && bodyLen > 30;
}"""

SIGNATURE_JS = """() => {
  const getPrompt = () => {
    const clean = (t) => {
      if (!t) return '';
      t = t.trim();
      if (t.includes('relies on your own expertise') || t.length < 5) return '';
      if (/you have completed \\d+\\/\\d+.*tasks|the task expires in|training stage|stage \\d+\\/\\d+/.test(t)) return '';
      return t;
    };
    let promptContainer = [...document.querySelectorAll('div, p, label, span, h1, h2, h3, h4, h5, th')].find(
      e => /source\\s+context\\s*\\/\\s*prompt/i.test(e.innerText || e.textContent || '')
    );
    if (promptContainer) {
       let parent = promptContainer.parentElement;
       if (parent) {
           let elements = parent.querySelectorAll('div, p, span, blockquote, pre, code');
           for (let el of elements) {
               let txt = clean(el.innerText || el.textContent);
               if (txt && !/source\\s+context/i.test(txt)) return txt;
           }
       }
    }
    let candidates = [
      document.querySelector('#prompt-display'),
      document.querySelector('[class*="description"]'),
      document.querySelector('[class*="prompt"]'),
      document.querySelector('[class*="task-text"]'),
      document.querySelector('[class*="annotation"] p'),
    ];
    for (let c of candidates) {
      let txt = clean(c?.innerText || c?.textContent);
      if (txt) return txt;
    }
    let bqs = document.querySelectorAll('blockquote, pre, code');
    for (let b of bqs) {
      let txt = clean(b.innerText || b.textContent);
      if (txt) return txt;
    }
    let ps = document.querySelectorAll('p');
    for (let p of ps) {
      let txt = clean(p.innerText || p.textContent);
      if (txt) return txt;
    }
    return '';
  };
  const promptText = getPrompt() || (document.body?.innerText?.slice(0,500) || '').trim();
  const srcs = [...document.querySelectorAll('img')]
    .filter(e => e.complete && e.naturalWidth > 100 && e.naturalHeight > 100)
    .map(e => e.currentSrc || e.src || '')
    .filter(Boolean).join('|');
  return (promptText + '||' + srcs).slice(0, 12000);
}"""

WAIT_NEW_TASK_JS = """previous => {
  // Auto-dismiss interstitials
  const popups = [...document.querySelectorAll('button, a')].filter(b => {
    const t = (b.textContent || b.innerText || '').trim().toLowerCase();
    return t === 'to the task' || t === 'go to task' || t.includes('understand') || t === 'entendido' || t === 'got it' || t === 'ok';
  });
  popups.forEach(b => {
    const r = b.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) b.click();
  });

  const hasVote = [...document.querySelectorAll('button,a')].filter(
    b => /vote\\s+result\\s*\\d/i.test(b.textContent || b.innerText || '')
  ).length >= 2;
  const hasRadio = document.querySelectorAll(
    'input[type="radio"][name="selected_image"]'
  ).length >= 2;
  const largeImgs = [...document.querySelectorAll('img')].filter(
    e => e.complete && e.naturalWidth > 100 && e.naturalHeight > 100
  );
  
  const getPrompt = () => {
    const clean = (t) => {
      if (!t) return '';
      t = t.trim();
      if (t.includes('relies on your own expertise') || t.length < 5) return '';
      if (/you have completed \\d+\\/\\d+.*tasks|the task expires in|training stage|stage \\d+\\/\\d+/.test(t)) return '';
      return t;
    };
    let promptContainer = [...document.querySelectorAll('div, p, label, span, h1, h2, h3, h4, h5, th')].find(
      e => /source\\s+context\\s*\\/\\s*prompt/i.test(e.innerText || e.textContent || '')
    );
    if (promptContainer) {
       let parent = promptContainer.parentElement;
       if (parent) {
           let elements = parent.querySelectorAll('div, p, span, blockquote, pre, code');
           for (let el of elements) {
               let txt = clean(el.innerText || el.textContent);
               if (txt && !/source\\s+context/i.test(txt)) return txt;
           }
       }
    }
    let candidates = [
      document.querySelector('#prompt-display'),
      document.querySelector('[class*="description"]'),
      document.querySelector('[class*="prompt"]'),
      document.querySelector('[class*="task-text"]'),
      document.querySelector('[class*="annotation"] p'),
    ];
    for (let c of candidates) {
      let txt = clean(c?.innerText || c?.textContent);
      if (txt) return txt;
    }
    let bqs = document.querySelectorAll('blockquote, pre, code');
    for (let b of bqs) {
      let txt = clean(b.innerText || b.textContent);
      if (txt) return txt;
    }
    let ps = document.querySelectorAll('p');
    for (let p of ps) {
      let txt = clean(p.innerText || p.textContent);
      if (txt) return txt;
    }
    return '';
  };
  const promptText = getPrompt();

  if (!(hasVote || hasRadio) || largeImgs.length < 2 || !promptText) return false;
  const srcs = largeImgs.map(e => e.currentSrc || e.src || '').join('|');
  const sig = (promptText + '||' + srcs).slice(0, 12000);
  return (!previous || sig !== previous) ? sig : false;
}"""

HUMAN_VERIFICATION_JS = """() => {
  const text = (document.body?.innerText || '').toLowerCase();
  const textHits =
    /verify you are human|are you a human|are you a robot|i'm not a robot|human verification|security check|please wait while we verify|complete a captcha|check the box|before you can continue|confirm you are human/i.test(text);
  const frames = [...document.querySelectorAll('iframe')].map(f => f.src || '').join('|');
  const frameHits =
    /(hcaptcha|recaptcha|turnstile|cf-challenge|px-captcha|arkose|funcaptcha|cloudflare|hc-captcha)/i.test(frames);
  const elHits =
    document.querySelectorAll('[class*="captcha"],[id*="captcha"],[class*="challenge"],[class*="verification"],[class*="turnstile"],[class*="h-captcha"]').length;
  return {
    detected: !!(textHits || frameHits || elHits > 0),
    source: textHits ? 'text' : (frameHits ? 'frame' : (elHits > 0 ? 'elements' : 'none')),
  };
}"""

SUBMIT_ENABLED_JS = """() => {
  const b = document.querySelector(
    'form button[type="submit"], button[type="submit"]'
  );
  if (b && !b.disabled) return true;
  // Vote-style: submit is always enabled once a vote is made
  const voted = document.querySelectorAll('[class*="selected"],[class*="active"],[class*="voted"]');
  const submitBtn = [...document.querySelectorAll('button, a')].find(
    b => {
      const t = (b.textContent || b.innerText || '').trim().toLowerCase();
      return t === 'submit' || t.includes('next task');
    }
  );
  return !!(submitBtn && (!submitBtn.disabled || submitBtn.tagName === 'A'));
}"""

# ── Snapshot (full DOM extraction) ───────────────────────────────────────────

SNAPSHOT_JS = r"""() => {
  const visible = e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 &&
           s.display !== 'none' && s.visibility !== 'hidden';
  };
  const attrs = e => Object.fromEntries([...e.attributes].map(a => [a.name, a.value]));

  // ── Detect style ──────────────────────────────────────────────────────────
  const radioInputs  = [...document.querySelectorAll('input[type="radio"][name="selected_image"]')];
  const voteButtons  = [...document.querySelectorAll('button,a')].filter(
    b => /vote\s+result\s*\d/i.test(b.textContent || b.innerText || '')
  );
  const isVoteStyle  = voteButtons.length >= 2;

  // ── Prompt text ───────────────────────────────────────────────────────────
  const getPrompt = () => {
    const clean = (t) => {
      if (!t) return '';
      t = t.trim();
      if (t.includes('Important: Contextual hints') || t.includes('contextual hints') || t.includes('relies on your own expertise') || t.length < 5) return '';
      if (/^annotation tool/i.test(t) || /^instructions/i.test(t) || /^faq/i.test(t) || t.includes('Visual Quality & Aesthetic Comparison')) return '';
      if (/you have completed \d+\/\d+.*tasks|the task expires in|training stage|stage \d+\/\d+/.test(t)) return '';
      return t;
    };
    let promptContainer = [...document.querySelectorAll('div, p, label, span, h1, h2, h3, h4, h5, th')].find(
      e => /source\s+context\s*\/\s*prompt/i.test(e.innerText || e.textContent || '')
    );
    if (promptContainer) {
       let parent = promptContainer.parentElement;
       if (parent) {
           let elements = parent.querySelectorAll('div, p, span, blockquote, pre, code');
           for (let el of elements) {
               let txt = clean(el.innerText || el.textContent);
               if (txt && !/source\s+context/i.test(txt)) return txt;
           }
       }
    }
    let candidates = [
      document.querySelector('#prompt-display'),
      document.querySelector('[class*="description"]'),
      document.querySelector('[class*="prompt"]'),
      document.querySelector('[class*="task-text"]'),
      document.querySelector('[class*="annotation"] p'),
    ];
    for (const c of candidates) {
      let txt = clean(c?.innerText || c?.textContent);
      if (txt) return txt;
    }
    let bqs = document.querySelectorAll('blockquote, pre, code');
    for (let b of bqs) {
      let txt = clean(b.innerText || b.textContent);
      if (txt) return txt;
    }
    let ps = document.querySelectorAll('p');
    for (let p of ps) {
      let txt = clean(p.innerText || p.textContent);
      if (txt) return txt;
    }
    return '';
  };
  let promptText = getPrompt() || (document.body?.innerText || '').trim().slice(0, 500);

  // ── Images ────────────────────────────────────────────────────────────────
  let images = [];
  let reference_images = [];

  if (isVoteStyle) {
    // Each vote button lives near its result image.
    // Walk up the DOM from the button to find a sibling/parent img.
    voteButtons.slice(0, 2).forEach((btn, i) => {
      const m = /(\d+)/.exec(btn.textContent || btn.innerText || '');
      const idx = m ? parseInt(m[1], 10) : (i + 1);
      let img = null;
      // Search up to 5 ancestor levels
      let node = btn.parentElement;
      for (let depth = 0; depth < 6 && node; depth++) {
        img = node.querySelector('img');
        if (img && img.naturalWidth > 100) break;
        img = null;
        node = node.parentElement;
      }
      if (!img) {
        // Fallback: find nth large image on the page (skip center/ref)
        const allLarge = [...document.querySelectorAll('img')]
          .filter(e => e.naturalWidth > 100);
        // Heuristic: pick left-most or right-most depending on idx
        img = allLarge[idx === 1 ? 0 : allLarge.length - 1] || null;
      }
      if (img) {
        images.push({
          index: idx,
          src: img.currentSrc || img.src || '',
          alt: img.alt || `Result ${idx}`,
          width: img.naturalWidth || 0,
          height: img.naturalHeight || 0,
          nearby_text: (btn.textContent || btn.innerText || '').trim().slice(0, 100),
          element_type: 'img',
          dom_index: i,
          scope_selector: 'body',
          attributes: attrs(img),
        });
      }
    });
    // If we still don't have 2, use largest non-reference images
    if (images.length < 2) {
      const all = [...document.querySelectorAll('img')]
        .filter(e => e.naturalWidth > 100)
        .sort((a, b) => b.naturalWidth - a.naturalWidth);
      // Exclude reference (center): look for a "Reference" label nearby
      const nonRef = all.filter(img => {
        const pText = (img.parentElement?.innerText || '').toLowerCase();
        return !pText.includes('reference') && !(/ref\b/i.test(pText));
      });
      const pool = nonRef.length >= 2 ? nonRef : all;
      images = pool.slice(0, 2).map((e, i) => ({
        index: i + 1,
        src: e.currentSrc || e.src || '',
        alt: e.alt || `Image ${i + 1}`,
        width: e.naturalWidth,
        height: e.naturalHeight,
        nearby_text: (e.closest('div')?.innerText || '').trim().slice(0, 100),
        element_type: 'img',
        dom_index: i,
        scope_selector: 'body',
        attributes: attrs(e),
      }));
    }
  } else {
    // Radio style: prioritized heuristic
    const allLarge = [...document.querySelectorAll('img')]
      .filter(e => visible(e) && e.naturalWidth > 100);

    const isTutorialOrExample = img => {
      let node = img.parentElement;
      for (let depth = 0; depth < 6 && node; depth++) {
        const txt = (node.innerText || node.textContent || '').toLowerCase();
        const cls = (node.className || '').toString().toLowerCase();
        const idStr = (node.id || '').toString().toLowerCase();
        if (cls.includes('tutorial') || cls.includes('example') || cls.includes('instruction') || cls.includes('guide') ||
            idStr.includes('tutorial') || idStr.includes('example') || idStr.includes('instruction') || idStr.includes('guide') ||
            txt.includes('example task') || txt.includes('tutorial') || txt.includes('instructions')) {
          return true;
        }
        node = node.parentElement;
      }
      return false;
    };

    const taskLarge = allLarge.filter(img => !isTutorialOrExample(img));

    // Priority 1: Exact matches for "Generated image 1" and "Generated image 2"
    const img1 = taskLarge.find(img => /^Generated image 1$/i.test((img.alt || '').trim()));
    const img2 = taskLarge.find(img => /^Generated image 2$/i.test((img.alt || '').trim()));

    let pool = [];
    if (img1 && img2) {
      pool = [img1, img2];
    } else {
      const nonRef = taskLarge.filter(img => {
        const pText = (img.parentElement?.innerText || '').toLowerCase();
        if (pText.includes('reference') || /ref\b/i.test(pText)) return false;
        if (pText.includes('radio button') || pText.includes('image selection') || 
            pText.includes('example') || pText.includes('instruction') || 
            pText.includes('tutorial')) {
          return false;
        }
        return true;
      });

      if (nonRef.length >= 2) {
        pool = nonRef.slice(0, 2);
      } else if (taskLarge.length >= 2) {
        pool = taskLarge.slice(0, 2);
      } else {
        pool = allLarge.slice(0, 2);
      }
    }

    images = pool.slice(0, 2).map((e, i) => {
      const m = /(\d+)/.exec(e.alt || '');
      return {
        index: m ? parseInt(m[1], 10) : (i + 1),
        src: e.currentSrc || e.src || '',
        alt: e.alt || `Result ${i + 1}`,
        width: e.naturalWidth || 0,
        height: e.naturalHeight || 0,
        nearby_text: (e.closest('.image-panel, div')?.innerText || '').trim().slice(0, 300),
        element_type: 'img',
        dom_index: i,
        scope_selector: 'body',
        attributes: attrs(e),
      };
    });
    images.sort((a, b) => a.index - b.index);
  }

  // ── Reference Images (Contextual hints) ──────────────────────────────────
  let referenceImage = null;
  const allLargeRefs = [...document.querySelectorAll('img')].filter(e => visible(e) && e.naturalWidth > 100);
  for (const img of allLargeRefs) {
    let node = img.parentElement;
    let found = false;
    for (let depth = 0; depth < 5 && node; depth++) {
      const txt = (node.innerText || node.textContent || '').toLowerCase();
      if ((txt.includes('reference') && !txt.includes('result')) || txt.includes('contextual hint')) {
        found = true;
        break;
      }
      node = node.parentElement;
    }
    if (found) {
      reference_images.push({
        src: img.currentSrc || img.src || '',
        alt: img.alt || 'Reference',
        width: img.naturalWidth,
        height: img.naturalHeight
      });
    }
  }
  if (reference_images.length === 0 && allLargeRefs.length >= 3) {
    const midImg = allLargeRefs[Math.floor(allLargeRefs.length / 2)];
    reference_images.push({
      src: midImg.currentSrc || midImg.src || '',
      alt: midImg.alt || 'Reference',
      width: midImg.naturalWidth,
      height: midImg.naturalHeight
    });
  }
  referenceImage = reference_images.length > 0 ? reference_images[0] : null;

  // ── Controls ──────────────────────────────────────────────────────────────
  let controls = [];
  if (isVoteStyle) {
    controls = voteButtons.slice(0, 2).map((btn, i) => {
      const m = /(\d+)/.exec(btn.textContent || btn.innerText || '');
      const v = m ? m[1] : String(i + 1);
      return {
        index: i,
        value: v,
        raw_value: v,
        text: (btn.textContent || btn.innerText || '').trim().slice(0, 80),
        tag: btn.tagName.toLowerCase(),
        checked: false,
        vote_style: true,
        attributes: attrs(btn),
      };
    }).sort((a, b) => parseInt(a.value) - parseInt(b.value));
  } else {
    controls = radioInputs.map((e, i) => {
      const m = /(\d+)/.exec(e.value || '');
      return {
        index: i,
        value: m ? m[1] : (e.value || ''),
        raw_value: e.value || '',
        text: (e.closest('.image-panel')?.querySelector('.panel-header')?.innerText || '').trim().slice(0, 60),
        tag: 'input',
        checked: e.checked,
        vote_style: false,
        attributes: attrs(e),
      };
    });
  }

  const submit = document.querySelector('form button[type="submit"], button[type="submit"]')
    || [...document.querySelectorAll('button')].find(
       b => /^submit$/i.test((b.textContent || b.innerText || '').trim()));

  // Build criteria (radio style only)
  const criteria = [];
  if (!isVoteStyle) {
    const promptNode = document.querySelector('#prompt-display');
    const pText = (promptNode?.innerText || '').trim();
    let heading = '';
    for (const line of pText.split('\n')) {
      const row = line.trim();
      if (!row) continue;
      if (!row.includes('\t')) { heading = row; continue; }
      const [requirement, category] = row.split('\t');
      criteria.push({ heading, requirement: requirement.trim(), category: (category || '').trim() });
    }
  }

  return {
    url: location.href,
    title: document.title || '',
    task_title: (document.querySelector('h1, h2')?.innerText || '').trim(),
    full_context: (document.body?.innerText || '').trim().slice(0, 2000),
    body: promptText,
    prompt_text: promptText,
    criteria,
    images,
    reference_images,
    reference_image: referenceImage,
    controls,
    submit: submit ? { text: (submit.innerText || '').trim(), disabled: !!submit.disabled } : null,
    lab: true,
    vote_style: isVoteStyle,
  };
}"""


_UI_NOISE_RE = re.compile(
    r'^(?:'
    r'contextual\s+hint(?:\s+reference)?(?:\s+image)?'
    r'|reference(?:\s+image)?\s*(?:\d*)?'
    r'|generated\s+image\s*\d*'
    r'|result\s*\d*'
    r'|vote\s+result\s*\d*'
    r'|submit|next\s+task'
    r')\s*$',
    re.I,
)

# Lines that belong to the exam/training chrome, not to the task prompt.
_EXAM_NOISE_RE = re.compile(
    r'^(?:'
    r'you\s+have\s+completed\s+\d+\s*/\s*\d+.*?tasks?'
    r'|the\s+task\s+expires?\s+in'
    r'|training\s+stage'
    r'|stage\s+\d+\s*/\s*\d+'
    r')\b.*$',
    re.I,
)


def _normalize_prompt(text: str) -> str:
    lines = []
    for raw in (text or '').split('\n'):
        row = raw.strip()
        if not row:
            continue
        if _UI_NOISE_RE.match(row):
            continue
        if _EXAM_NOISE_RE.match(row):
            continue
        lines.append(re.sub(r'\t+', ' — ', row))
    return '\n'.join(lines)


def _extract_contextual_hints(data: dict) -> list[str]:
    """Extract client-supplied contextual hints without mixing in UI labels."""
    explicit = data.get('contextual_hints') or []
    if isinstance(explicit, str):
        explicit = [explicit]
    hints = [_normalize_prompt(str(x)) for x in explicit if str(x).strip()]
    if hints:
        return list(dict.fromkeys(hints))

    text = data.get('full_context') or data.get('body') or ''
    lines = [x.strip() for x in str(text).splitlines() if x.strip()]
    collecting = False
    for line in lines:
        match = re.search(r'(?:important\s*:\s*)?contextual\s+hints?\s*[:\-]?\s*(.*)', line, re.I)
        if match:
            collecting = True
            remainder = match.group(1).strip()
            if remainder:
                hints.append(remainder)
            continue
        if not collecting:
            continue
        if re.match(
            r'^(?:generated\s+image|result\s*\d|reference(?:\s+image)?|vote\s+result|submit|next\s+task)\b',
            line, re.I
        ):
            break
        if 'relies on your own expertise' in line.lower():
            continue
        hints.append(line)
        if len(hints) >= 5:
            break
    return list(dict.fromkeys(hints))


def _merge_prompt_and_hints(prompt: str, hints: list[str]) -> str:
    prompt = _normalize_prompt(prompt)
    clean_hints = [h for h in hints if h and h.lower() not in prompt.lower()]
    if not clean_hints:
        return prompt
    return f"{prompt}\n\nContextual hints:\n" + '\n'.join(clean_hints)


class LabDetector:
    """Waits on the lab page for a task whose signature differs from the last."""

    async def is_lab(self, page):
        try:
            return bool(await page.evaluate(IS_LAB_JS))
        except Exception:
            return False

    async def is_ready(self, page):
        try:
            return bool(await page.evaluate(READY_JS))
        except Exception:
            return False

    async def get_signature(self, page):
        try:
            return await page.evaluate(SIGNATURE_JS)
        except Exception:
            return ''

    async def wait_for_task(self, page, previous_signature=None, timeout=0):
        handle = await page.wait_for_function(
            WAIT_NEW_TASK_JS, arg=previous_signature or '', timeout=timeout)
        return await handle.json_value()

    async def wait_for_submit_enabled(self, page, timeout=30000):
        await page.wait_for_function(SUBMIT_ENABLED_JS, timeout=timeout)
        return True

    async def detect_human_verification(self, page):
        """Return {'detected': bool, 'source': str} for captcha/human-check frames."""
        try:
            return await page.evaluate(HUMAN_VERIFICATION_JS)
        except Exception:
            return {'detected': False, 'source': 'none'}


class LabExtractor:
    """Extracts the task from the lab page DOM."""

    async def snapshot(self, page):
        return await page.evaluate(SNAPSHOT_JS)

    @staticmethod
    def specifications(data):
        out = []
        for item in data.get('criteria') or []:
            heading     = item.get('heading') or ''
            requirement = item.get('requirement') or ''
            category    = item.get('category') or ''
            if not requirement:
                continue
            label = f'{heading}: {requirement}' if heading else requirement
            out.append(f'{label} [{category}]' if category else label)
        return out

    @staticmethod
    def images(data):
        out = []
        for item in data.get('images') or []:
            out.append(ImageData(
                index=item.get('index') or len(out) + 1,
                element_type=item.get('element_type', 'img'),
                src=sanitize(item.get('src', '')),
                alt=item.get('alt', ''),
                width=item.get('width', 0),
                height=item.get('height', 0),
                nearby_text=item.get('nearby_text', ''),
                attributes=item.get('attributes', {}),
                confidence=1.0,
                dom_index=item.get('dom_index', 0),
                scope_selector=item.get('scope_selector', 'body'),
            ))
        return out[:2]

    @staticmethod
    def reference_images(data):
        out = []
        # Accept either a list under 'reference_images' or a single dict under
        # legacy key 'reference_image' used in some snapshots/tests.
        refs = data.get('reference_images') or []
        if not refs and data.get('reference_image'):
            refs = [data.get('reference_image')]
        for item in refs or []:
            out.append(ImageData(
                index=len(out) + 1,
                element_type=item.get('element_type', 'img'),
                src=sanitize(item.get('src', '')),
                alt=item.get('alt', 'Reference'),
                width=item.get('width', 0),
                height=item.get('height', 0),
            ))
        return out

    @staticmethod
    def controls(data):
        """Return controls sorted by value (1, 2). Handles both styles."""
        unique = {}
        for item in data.get('controls') or []:
            value = str(item.get('value', '')).strip()
            if value in ('1', '2'):
                unique.setdefault(value, ResponseControl(
                    value,
                    item.get('text', ''),
                    item.get('tag', 'input'),
                    item.get('attributes', {}),
                    1.0,
                    item.get('index', 0),
                ))
        return [unique[k] for k in ('1', '2') if k in unique]

    async def capture_context(self, page):
        data = await self.snapshot(page)
        hints = _extract_contextual_hints(data)
        prompt = _merge_prompt_and_hints(data.get('prompt_text', ''), hints)
        specifications = self.specifications(data)
        specifications.extend(
            f'Contextual hint: {hint}' for hint in hints
            if f'Contextual hint: {hint}' not in specifications
        )
        return TaskContext(
            page, data.get('url', ''), data.get('title', ''), data.get('body', ''),
            data.get('images', []), data.get('controls', []),
            prompt, specifications,
            {'lab': True, 'submit': data.get('submit'),
             'vote_style': data.get('vote_style', False),
             'contextual_hints': hints},
            raw=data,
        )

    async def extract_task(self, page, context=None):
        context = context or await self.capture_context(page)
        data = context.raw
        return TaskData(
            context.prompt, context.instructions,
            self.images(data), self.controls(data),
            {'title': sanitize(data.get('title', '')), 'lab': True,
             'vote_style': data.get('vote_style', False),
             'contextual_hints': context.task_metadata.get('contextual_hints', []),
             'raw': data},
            reference_images=self.reference_images(data)
        )

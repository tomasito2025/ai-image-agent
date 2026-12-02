"""Interactive, non-submitting DOM diagnostic for an authorized image-evaluation task.

Launches Chromium, pauses for manual login/navigation, then inspects the current
page and prints likely prompt, specification/category, image, and response-control
elements. It deliberately does not click response controls or submit anything.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from playwright.async_api import async_playwright


SENSITIVE = re.compile(
    r"(?i)(workerid|worker_id|hitid|hit_id|assignmentid|assignment_id|token|session|authorization|password|credential)"
)


def scrub(value: str | None) -> str | None:
    if not value:
        return value
    return "[REDACTED]" if SENSITIVE.search(value) else value


async def inspect(page) -> dict[str, Any]:
    return await page.evaluate(
        """
        () => {
          const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
          const attrs = el => {
            const out = {};
            for (const name of ['id','class','role','aria-label','name','type','alt','src','href','data-testid']) {
              if (el.hasAttribute(name)) out[name] = el.getAttribute(name);
            }
            return out;
          };
          const record = (el, reason) => ({
            tag: el.tagName.toLowerCase(), reason,
            text: clean(el.innerText || el.textContent).slice(0, 500),
            attrs: attrs(el),
          });
          const semantic = [...document.querySelectorAll('main,[role="main"],form,article,section,h1,h2,h3,p,label,legend,[aria-label],[data-testid*="prompt" i],[data-testid*="instruction" i],[data-testid*="criteria" i]')];
          const textMatches = /(prompt|instruction|category|categories|specification|criteria|image|option|response|answer|rating|choice)/i;
          const prompt = semantic.filter(e => textMatches.test(e.id+' '+e.className+' '+e.getAttribute('aria-label')+' '+clean(e.innerText))).slice(0, 80)
            .map(e => record(e, 'semantic text/label'));
          const images = [...document.images].map(e => ({...record(e, 'img element'), url: e.currentSrc || e.src, alt: e.alt || ''}));
          const controls = [...document.querySelectorAll('button,input,select,textarea,[role="button"],[role="radio"],[role="checkbox"]')]
            .map(e => record(e, 'interactive control'));
          return {title: document.title, url: location.href, prompt, images, controls};
        }
        """
    )


async def main() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)
        page = await browser.new_page()
        await page.goto("about:blank")
        print("Chromium abierto. Inicia sesión y navega manualmente hasta la tarea.")
        input("Cuando la tarea esté visible, pulsa Enter aquí para inspeccionar (sin responder): ")
        result = await inspect(page)
        result["url"] = scrub(result.get("url"))
        for image in result.get("images", []):
            image["url"] = scrub(image.get("url"))
            image["attrs"] = {k: scrub(v) for k, v in image.get("attrs", {}).items()}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("Diagnóstico terminado; no se hizo clic ni se envió ninguna respuesta.")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

from app.browser.manager import BrowserManager
from app.config import Config
from app.diagnostics import require_diagnostics
from app.security.sanitizer import sanitize

URL = "https://workspace.toloka.ai/annotation/reindeer.019f842c-45ea-70d9-ad2e-027f528ed48a"


async def main() -> None:
    cfg = Config(browser_context_mode="persistent", browser_channel="chromium", browser_headless=False)
    require_diagnostics(cfg, captures=True)
    out = Path("artifacts/label_capture")
    out.mkdir(parents=True, exist_ok=True)
    manager = BrowserManager(cfg)
    failures = []
    try:
        page = await manager.start()
        page.on("requestfailed", lambda r: failures.append({"url": sanitize(r.url), "failure": sanitize(str(r.failure or ""))}))
        try:
            await page.goto(URL, wait_until="networkidle", timeout=30000)
        except Exception:
            await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.gather(
            page.locator('img,canvas,svg,[style*="background-image"]').first.wait_for(state="visible", timeout=8000),
            page.locator('input[type=radio],input[type=checkbox],select,textarea,button,[role=button]').first.wait_for(state="visible", timeout=8000),
            return_exceptions=True,
        )
        data = await page.evaluate("""() => {
          const visible = e => { const r=e.getBoundingClientRect(),s=getComputedStyle(e); return !!(r.width&&r.height&&s.display!=='none'&&s.visibility!=='hidden') };
          const text = e => (e.innerText||e.textContent||'').trim();
          const label = e => { const id=e.id; const explicit=id ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null; return text(explicit||e.closest('label')||e) };
          const attrs = e => Object.fromEntries([...e.attributes].filter(a=>a.name.startsWith('data-')).map(a=>[a.name,a.value]));
          return {
            bodyText: document.body?.innerText||document.body?.textContent||'',
            headings: [...document.querySelectorAll('h1,h2,h3,p,label,legend')].map(e=>({tag:e.tagName.toLowerCase(),text:text(e),visible:visible(e)})),
            images: [...document.querySelectorAll('img')].map(e=>({src:e.currentSrc||e.src||'',alt:e.alt||'',width:e.naturalWidth||e.width||0,height:e.naturalHeight||e.height||0,visible:visible(e)})),
            controls: [...document.querySelectorAll('input[type=radio],input[type=checkbox],select,textarea,input[type=text]')].map(e=>({type:e.tagName==='SELECT'?'select':e.tagName==='TEXTAREA'?'text':(e.type||'text'),label:label(e),options:e.tagName==='SELECT'?[...e.options].map(o=>text(o)):[],element_id:e.id||'',name:e.name||'',visible:visible(e),data:attrs(e)})),
            buttons: [...document.querySelectorAll('button,[role=button],input[type=submit],input[type=button]')].map(e=>({text:text(e),id:e.id||'',ariaLabel:e.getAttribute('aria-label')||'',visible:visible(e),data:attrs(e)})),
            scripts: [...document.scripts].map(e=>({src:e.src||'',type:e.type||'',id:e.id||'',inline:e.src?'':(e.textContent||'').slice(0,10000)})),
            globals: ['__data','task','projectData','taskUrl','__APP_STATE','__INITIAL_STATE'].reduce((o,k)=>{try{if(window[k]!==undefined)o[k]=JSON.stringify(window[k])}catch(x){o[k]='[unserializable]'}return o},{}),
            dataAttributes: [...document.querySelectorAll('[data-testid],[data-test-id],[data-state],[data-value],[data-action],[data-role],[data-component],[data-slot],[data-qa],[data-cy]')].map(e=>({tag:e.tagName.toLowerCase(),id:e.id||'',data:attrs(e)})).filter(x=>Object.keys(x.data).length),
            html: document.documentElement.outerHTML
          };
        }""")
        local_images = []
        for i, image in enumerate(data["images"], 1):
            src = image.get("src", "")
            if not src.startswith(("http://", "https://")):
                continue
            suffix = Path(urlsplit(src).path).suffix or ".img"
            target = out / f"img_{i:03d}{suffix[:8]}"
            try:
                response = await page.request.get(src, timeout=30000)
                if response.ok:
                    target.write_bytes(await response.body())
                    image["local_path"] = str(target)
                    local_images.append(str(target))
            except Exception as exc:
                image["download_error"] = sanitize(str(exc))
        report = {
            "task_prompt": next((x["text"] for x in data["headings"] if x["tag"] in ("h1","h2") and x["text"]), ""),
            "instructions": "\n".join(x["text"] for x in data["headings"] if x["tag"] in ("p","label","legend") and x["text"]),
            "body_text_first_2000": sanitize(data["bodyText"])[:2000],
            "images": data["images"],
            "response_controls": data["controls"],
            "action_buttons": data["buttons"],
            "globals": data["globals"],
            "data_attributes": data["dataAttributes"],
            "scripts": data["scripts"],
            "final_url": sanitize(page.url),
            "network_failures": failures,
            "downloaded_images": local_images,
        }
        (out / "page.html").write_text(data["html"], encoding="utf-8")
        (out / "capture.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        await page.screenshot(path=str(out / "page.png"), full_page=True)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        await manager.close()

if __name__ == "__main__":
    asyncio.run(main())

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from app.browser.manager import BrowserManager
from app.config import Config
from app.diagnostics import require_diagnostics
from app.security.sanitizer import sanitize


SECRET = re.compile(
    r"(?i)(token|authorization|cookie|session|password|credential|workerid|hitid|assignmentid)(\s*[=:]\s*)([^\s\"'<>;,}]+)"
)
PROJECT_TERMS = ("project", "proyecto", "task", "tarea", "open", "abrir", "ver tarea", "external platform")


def clean_text(value: object) -> str:
    return SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", sanitize(str(value or "")))


def clean_url(value: str) -> str:
    try:
        p = urlsplit(value or "")
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return clean_text(value).split("?", 1)[0].split("#", 1)[0]


async def inspect_frame(frame, index: int) -> dict:
    try:
        data = await frame.evaluate(
            """() => ({
              html: document.documentElement?.outerHTML || '',
              links: [...document.querySelectorAll('a')].map((e,i)=>({index:i,text:(e.innerText||e.textContent||'').trim(),href:e.href||'',target:e.target||'',ariaLabel:e.getAttribute('aria-label')||'',data:{...e.dataset}})),
              buttons: [...document.querySelectorAll('button')].map((e,i)=>({index:i,text:(e.innerText||e.textContent||'').trim(),type:e.type||'',ariaLabel:e.getAttribute('aria-label')||'',disabled:!!e.disabled,data:{...e.dataset}})),
              iframes: [...document.querySelectorAll('iframe')].map((e,i)=>({index:i,src:e.src||'',name:e.name||'',title:e.title||'',sandbox:e.getAttribute('sandbox')||'',accessible:(()=>{try{return !!e.contentDocument}catch(_){return false}})()})),
              scripts: [...document.scripts].map((e,i)=>({index:i,type:e.type||'',src:e.src||'',id:e.id||'',data:{...e.dataset},inline:(e.src?'':(e.textContent||'').slice(0,20000))})),
              globals: ['__data','__APP_STATE','__INITIAL_STATE'].reduce((o,k)=>{try{if(window[k]!==undefined)o[k]=JSON.stringify(window[k])}catch(e){o[k]='[unserializable]'}return o},{}),
              localStorage: (()=>{const o={};try{for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i);o[k]=localStorage.getItem(k)}}catch(e){o.__error=String(e)}return o})(),
              sessionStorage: (()=>{const o={};try{for(let i=0;i<sessionStorage.length;i++){const k=sessionStorage.key(i);o[k]=sessionStorage.getItem(k)}}catch(e){o.__error=String(e)}return o})(),
              bodyText: document.body?.innerText || '',
              title: document.title || ''
            })"""
        )
        data["html"] = clean_text(data["html"])
        data["bodyText"] = clean_text(data["bodyText"])
        data["title"] = clean_text(data["title"])
        for link in data["links"]:
            link["href"] = clean_url(link["href"])
            link["text"] = clean_text(link["text"])
            link["ariaLabel"] = clean_text(link["ariaLabel"])
            link["data"] = {clean_text(k): "[REDACTED]" for k in link["data"]}
        for button in data["buttons"]:
            button["text"] = clean_text(button["text"])
            button["ariaLabel"] = clean_text(button["ariaLabel"])
            button["data"] = {clean_text(k): "[REDACTED]" for k in button["data"]}
        for item in data["iframes"]:
            item["src"] = clean_url(item["src"])
        for script in data["scripts"]:
            script["src"] = clean_url(script["src"])
            script["inline"] = clean_text(script["inline"])
            script["data"] = {clean_text(k): "[REDACTED]" for k in script["data"]}
        data["globals"] = {clean_text(k): clean_text(v) for k, v in data["globals"].items()}
        data["localStorage"] = {clean_text(k): "[REDACTED]" for k in data["localStorage"]}
        data["sessionStorage"] = {clean_text(k): "[REDACTED]" for k in data["sessionStorage"]}
        blob = data["bodyText"].casefold()
        data["project_matches"] = [term for term in PROJECT_TERMS if term in blob]
        return {"index": index, "url": clean_url(frame.url), "name": clean_text(frame.name), "accessible": True, **data}
    except Exception as exc:
        return {"index": index, "url": clean_url(frame.url), "name": clean_text(frame.name), "accessible": False, "error": clean_text(exc)}


async def main() -> None:
    cfg = Config(browser_context_mode="persistent", browser_channel="chromium", browser_headless=False)
    require_diagnostics(cfg, captures=True)
    manager = BrowserManager(cfg)
    out = Path("artifacts/diagnostics/page_map")
    out.mkdir(parents=True, exist_ok=True)
    try:
        page = await manager.start()
        if page.url in ("", "about:blank"):
            await page.goto("https://mindrift.toloka.ai/a9s", wait_until="domcontentloaded", timeout=30000)
        print("Chromium abierto. Deja visible la pagina a mapear; se capturara inmediatamente.")
        await page.locator("body").wait_for(state="attached", timeout=cfg.page_load_timeout)
        pages = [p for p in manager.context.pages if not p.is_closed()]
        report = {"pages": []}
        for pi, current in enumerate(pages):
            await current.screenshot(path=str(out / f"page_{pi}_full.png"), full_page=True)
            frames = [await inspect_frame(frame, fi) for fi, frame in enumerate(current.frames)]
            report["pages"].append({"index": pi, "url": clean_url(current.url), "title": clean_text(await current.title()), "frames": frames})
        (out / "page_map.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"MAP_SAVED: {(out / 'page_map.json').resolve()}")
    finally:
        await manager.close()


if __name__ == "__main__":
    asyncio.run(main())


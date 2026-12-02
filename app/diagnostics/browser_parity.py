from __future__ import annotations
import argparse, asyncio, importlib.metadata, json, re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from app.browser.manager import BrowserManager
from app.config import Config
from app.diagnostics import require_diagnostics
from app.security.sanitizer import sanitize

TERMS=('open external platform','external platform','open','external','platform','toloka','label','annotation')
SECRET=re.compile(r'(?i)\b(password|passwd|token|authorization|cookie|workerid|hitid|assignmentid|session(?:id)?)\b\s*[:=]\s*[^\s,;]+')
OPAQUE=re.compile(r'(?i)^(?:[0-9a-f]{24,}|[0-9a-f]{8}-[0-9a-f-]{27,}|[A-Za-z0-9_-]{32,})$')

def sanitize_text(value,limit=None):
    text=SECRET.sub(lambda m:f'{m.group(1)}=<redacted>',sanitize(str(value or '')))
    return text[:limit] if limit else text

def sanitize_url(value):
    try:
        p=urlsplit(value or ''); path='/'.join('[redacted]' if OPAQUE.match(x) else sanitize_text(x) for x in p.path.split('/'))
        return urlunsplit((p.scheme,p.netloc,path,'',''))
    except Exception: return sanitize_text(value).split('?',1)[0].split('#',1)[0]

def classify_browser(channel):
    channel=(channel or '').strip().lower()
    if channel not in ('chromium','msedge'): raise ValueError('browser must be chromium or msedge')
    return {'browser_type':'chromium','browser_channel':channel}

def matches(value):
    value=value.casefold(); return [x for x in TERMS if x in value]

@dataclass
class Events:
    framenavigated:list; popup:list; page:list; requestfailed:list; http_errors:list; console_errors:list; page_errors:list; xhr_fetch:list; cookies:list

def attach(page,e):
    page.on('framenavigated',lambda f:e.framenavigated.append({'url':sanitize_url(f.url),'name':sanitize_text(f.name)}))
    page.on('popup',lambda p:e.popup.append({'url':sanitize_url(p.url)}))
    page.on('requestfailed',lambda r:e.requestfailed.append({'method':r.method,'url':sanitize_url(r.url),'failure':sanitize_text(r.failure)}))
    page.on('response',lambda r:e.http_errors.append({'status':r.status,'url':sanitize_url(r.url)}) if r.status>=400 else None)
    page.on('console',lambda m:e.console_errors.append({'text':sanitize_text(m.text,2000)}) if m.type=='error' else None)
    page.on('pageerror',lambda x:e.page_errors.append({'text':sanitize_text(x,2000)}))
    page.on('request',lambda r:e.xhr_fetch.append({'method':r.method,'resource_type':r.resource_type,'url':sanitize_url(r.url)}) if r.resource_type in ('xhr','fetch') else None)

async def elements(frame,selector):
    script="""els=>els.map((e,index)=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return {index,visible_text:(e.innerText||e.textContent||'').trim(),aria_label:e.getAttribute('aria-label')||'',role:e.getAttribute('role')||'',tag:e.tagName.toLowerCase(),href:e.href||'',visible:!!(r.width&&r.height&&s.visibility!='hidden'&&s.display!='none'),bounding_box:{x:r.x,y:r.y,width:r.width,height:r.height}}})"""
    try: rows=await frame.locator(selector).evaluate_all(script)
    except Exception as x: return [{'inspection_error':sanitize_text(x)}]
    for row in rows:
        row['visible_text']=sanitize_text(row['visible_text'],1000); row['aria_label']=sanitize_text(row['aria_label'],1000)
        row['href_sanitized']=sanitize_url(row.pop('href','')); row['matches']=matches(' '.join((row['visible_text'],row['aria_label'],row['href_sanitized'])))
    return rows

async def inspect(page,index):
    frames=[]; locations=[]
    for fi,frame in enumerate(page.frames):
        anchors=await elements(frame,'a'); buttons=await elements(frame,'button, [role="button"]')
        for row in anchors+buttons:
            if row.get('visible') and 'open external platform' in row.get('matches',[]): locations.append('MAIN_DOCUMENT' if frame==page.main_frame else 'IFRAME')
        frames.append({'frame_index':fi,'frame_name':sanitize_text(frame.name),'sanitized_url':sanitize_url(frame.url),'parent_frame':page.frames.index(frame.parent_frame) if frame.parent_frame in page.frames else None,'anchors':anchors,'buttons':buttons})
    try: visible=await page.locator('body').inner_text(timeout=3000)
    except Exception as x: visible=f'[inspection error: {sanitize_text(x)}]'
    try: ready=await page.evaluate('document.readyState')
    except Exception: ready='UNKNOWN'
    return {'page_index':index,'title':sanitize_text(await page.title()),'sanitized_url':sanitize_url(page.url),'document_ready_state':ready,'frames_count':len(page.frames),'visible_text_length':len(visible),'visible_text_first_2000':sanitize_text(visible,2000),'frames':frames,'external_platform_location':locations[0] if locations else 'UNKNOWN','sees_link':bool(locations)}

def parse_diagnostic(value):
    data=value if isinstance(value,dict) else json.loads(Path(value).read_text(encoding='utf-8'))
    if not isinstance(data,dict) or data.get('schema_version')!=1 or 'browser' not in data or 'pages' not in data: raise ValueError('invalid browser parity diagnostic')
    return data

def compare_diagnostics(chromium,edge):
    c,e=parse_diagnostic(chromium),parse_diagnostic(edge); cp=c['pages'][-1] if c['pages'] else {}; ep=e['pages'][-1] if e['pages'] else {}
    cjs=c['events']['console_errors']+c['events']['page_errors']; ejs=e['events']['console_errors']+e['events']['page_errors']
    return {'Chromium ve el link':'YES' if any(p.get('sees_link') for p in c['pages']) else 'NO','Edge ve el link':'YES' if any(p.get('sees_link') for p in e['pages']) else 'NO','Chromium tiene el mismo numero de paginas':'YES' if len(c['pages'])==len(e['pages']) else 'NO','Chromium tiene los mismos frames':'YES' if cp.get('frames_count')==ep.get('frames_count') else 'NO','URL equivalente':'YES' if cp.get('sanitized_url')==ep.get('sanitized_url') else 'NO','Contenido visible equivalente':'YES' if (cp.get('visible_text_first_2000'),cp.get('visible_text_length'))==(ep.get('visible_text_first_2000'),ep.get('visible_text_length')) else 'NO','Diferencias de JavaScript':'YES' if cjs!=ejs else 'NO','Hay request failures':'YES' if c['events']['requestfailed'] or e['events']['requestfailed'] else 'NO'}

async def run(channel,screenshot=False):
    classify_browser(channel); cfg=Config(); require_diagnostics(cfg,captures=screenshot); manager=BrowserManager(cfg,channel); e=Events([],[],[],[],[],[],[],[],[]); outdir=Path('artifacts/diagnostics'); outdir.mkdir(parents=True,exist_ok=True)
    try:
        page=await manager.start(); manager.context.on('page',lambda p:(e.page.append({'url':sanitize_url(p.url)}),attach(p,e))); attach(page,e)
        print(f'{channel} abierto. Navegando a https://mindrift-platform.com/ ...')
        await page.goto('https://mindrift-platform.com/', wait_until='domcontentloaded', timeout=30000)
        try: await page.wait_for_load_state('networkidle', timeout=15000)
        except Exception: pass
        input('Si requiere login, completalo manualmente. Pulsa ENTER para inspeccionar: ')
        pages=[await inspect(p,i) for i,p in enumerate(manager.context.pages)]
        for c in await manager.context.cookies():
            e.cookies.append({'name':sanitize_text(c.get('name')),'domain':sanitize_text(c.get('domain')),'path':sanitize_text(c.get('path')),'secure':bool(c.get('secure')),'httpOnly':bool(c.get('httpOnly')),'sameSite':sanitize_text(c.get('sameSite'))})
        report={'schema_version':1,'browser':{**classify_browser(channel),'browser_version':manager.browser.version,'playwright_version':importlib.metadata.version('playwright'),'user_agent':sanitize_text(await page.evaluate('navigator.userAgent')),'platform':sanitize_text(await page.evaluate('navigator.platform')),'viewport':page.viewport_size,'locale':await page.evaluate('navigator.language'),'timezone':await page.evaluate('Intl.DateTimeFormat().resolvedOptions().timeZone'),'headless':cfg.browser_headless},'context_pages_count':len(manager.context.pages),'pages':pages,'events':asdict(e)}
        output=outdir/f'browser_parity_{channel}.json'; output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        if screenshot: await page.screenshot(path=str(outdir/f'mindrift_page_{channel}.png'))
        print(f'Diagnóstico: {output}'); other=outdir/f'browser_parity_{"msedge" if channel=="chromium" else "chromium"}.json'
        if other.exists():
            c=report if channel=='chromium' else parse_diagnostic(other); edge=report if channel=='msedge' else parse_diagnostic(other)
            for q,a in compare_diagnostics(c,edge).items(): print(f'{q}: {a}')
        return output
    finally: await manager.close()

def main():
    p=argparse.ArgumentParser(); p.add_argument('--browser',choices=('chromium','msedge')); p.add_argument('--screenshot',action='store_true'); p.add_argument('--compare',nargs=2); a=p.parse_args()
    if a.compare:
        for q,v in compare_diagnostics(*a.compare).items(): print(f'{q}: {v}')
    else: asyncio.run(run(a.browser or Config().browser_channel,a.screenshot))
if __name__=='__main__': main()


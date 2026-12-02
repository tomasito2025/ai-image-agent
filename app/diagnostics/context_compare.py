import argparse, asyncio, json, re
from pathlib import Path
from app.config import Config
from app.diagnostics import require_diagnostics
from app.browser.manager import BrowserManager
from app.security.sanitizer import sanitize

def url_clean(url):
    return re.sub(r'(?i)([?&](token|session|workerId|hitId|assignmentId|authorization|password|credential)=[^&]*)','',sanitize(url or '')).split('#')[0]
def state(text,url):
    s=(text+' '+url).lower()
    if re.search(r'login|sign in|log in',s): return 'LOGIN'
    if re.search(r'external platform',s): return 'EXTERNAL_PLATFORM'
    if re.search(r'mindrift|project',s): return 'MINDRIFT_PROJECT'
    if re.search(r'label|annotation',s): return 'LABEL'
    if re.search(r'error|failed',s): return 'ERROR'
    if re.search(r'loading',s): return 'LOADING'
    return 'UNKNOWN'
def fail_kind(f):
    s=(f or '').lower()
    if 'dns' in s or 'name_not_resolved' in s: return 'DNS'
    if 'timeout' in s: return 'timeout'
    if 'cors' in s: return 'CORS'
    if 'blocked' in s: return 'blocked'
    if 'connect' in s: return 'connection'
    return 'unknown'
async def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--mode',choices=['isolated','persistent'],required=True); ap.add_argument('--browser',choices=['chromium','msedge'],default=None); a=ap.parse_args()
    cfg=Config(browser_context_mode=a.mode, browser_channel=a.browser or Config().browser_channel, browser_headless=False)
    require_diagnostics(cfg)
    m=BrowserManager(cfg); js=[]; failures=[]; nav=[]
    try:
        p=await m.start(); print(f'BROWSER: {cfg.browser_channel}\nCONTEXT MODE: {a.mode}\nPROFILE: {Path(cfg.browser_profile_dir).resolve() if a.mode=="persistent" else "temporary isolated"}')
        def on_error(e): js.append(sanitize(str(e)))
        def on_console(x):
            if x.type=='error': js.append(sanitize(x.text))
        def on_fail(r): failures.append({'url':url_clean(r.url),'status':None,'resource_type':r.resource_type,'failure':fail_kind(r.failure or '')})
        def on_response(r):
            if r.status>=400: failures.append({'url':url_clean(r.url),'status':r.status,'resource_type':r.request.resource_type,'failure':('HTTP 4xx' if r.status<500 else 'HTTP 5xx')})
        p.on('pageerror',on_error); p.on('console',on_console); p.on('requestfailed',on_fail); p.on('response',on_response); p.on('framenavigated',lambda f: nav.append(url_clean(f.url)))
        input('Start manual session and open the project. Press ENTER: ')
        pages=[]
        # Edge may close or replace the initial tab while opening the SPA.
        live_pages=[page for page in m.context.pages if not page.is_closed()]
        for page in live_pages:
            try: txt=await page.locator('body').inner_text(timeout=2000)
            except Exception: txt=''
            try: title=await page.title()
            except Exception: title='[CLOSED DURING SNAPSHOT]'
            try: ready=await page.evaluate('document.readyState')
            except Exception: ready='unknown'
            try: frames=[{'index':i,'parent':(f.parent_frame.url if f.parent_frame else None),'origin':re.match(r'^[^:]+://[^/]+',f.url).group(0) if re.match(r'^[^:]+://[^/]+',f.url) else '','sanitized_url':url_clean(f.url)} for i,f in enumerate(page.frames)]
            except Exception: frames=[]
            pages.append({'title':sanitize(title),'url':url_clean(page.url),'state':state(txt,page.url),'readyState':ready,'frames':frames,'visible_text':len(txt)})
        result={'mode':a.mode,'browser':cfg.browser_channel,'pages':pages,'js_errors':js,'request_failures':failures,'redirect_initial':nav[0] if nav else (pages[0]['url'] if pages else ''),'redirect_final':nav[-1] if nav else (pages[0]['url'] if pages else '')}
        out=Path('artifacts/diagnostics'); out.mkdir(parents=True,exist_ok=True); (out/f'context_compare_{a.mode}_{cfg.browser_channel}.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        q=next((x for x in pages if x['state'] not in ('UNKNOWN','LOGIN')), pages[0] if pages else {'title':'','url':'','state':'UNKNOWN','frames':[],'visible_text':0})
        print(f'MODE: {a.mode}\nBROWSER: {cfg.browser_channel}\nPAGE:\nTITLE: {q["title"]}\nURL: {q["url"]}\nSTATE: {q["state"]}\nFRAMES: {len(q["frames"])}\nPAGES: {len(pages)}\nVISIBLE_TEXT: {q["visible_text"]}\nJS_ERRORS: {len(js)}\nREQUEST_FAILURES: {len(failures)}')
        if a.mode=='persistent': print('SESSION_PERSISTENCE: PASS' if q['state']!='LOGIN' else 'SESSION_PERSISTENCE: FAIL')
    finally: await m.close()
if __name__=='__main__': asyncio.run(main())


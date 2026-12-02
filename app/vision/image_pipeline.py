from __future__ import annotations

import asyncio, base64, hashlib, io, re, time
from collections import OrderedDict
from dataclasses import dataclass
from PIL import Image

@dataclass
class PreparedImage:
    image_url: str
    original_size: tuple[int,int]
    resized_size: tuple[int,int]
    resize_time: float = 0.0
    encoding_time: float = 0.0
    source: str = 'url'

class ImageCache:
    def __init__(self,max_items=64): self.max_items=max_items; self._items=OrderedDict()
    def get(self,key):
        value=self._items.get(key)
        if value is not None: self._items.move_to_end(key)
        return value
    def put(self,key,value):
        self._items[key]=value; self._items.move_to_end(key)
        while len(self._items)>self.max_items: self._items.popitem(last=False)
    def __len__(self): return len(self._items)

class ImagePreparer:
    def __init__(self,max_dimension=1536,max_parallel=2,cache=None):
        self.max_dimension=max_dimension; self.semaphore=asyncio.Semaphore(max_parallel); self.cache=cache or ImageCache()

    @staticmethod
    def needs_vision(context): return len(context.images)>=2

    def _resize_encode(self,data):
        resize_start=time.perf_counter()
        with Image.open(io.BytesIO(data)) as image:
            image=image.convert('RGB'); original=image.size
            if max(image.size)>self.max_dimension: image.thumbnail((self.max_dimension,self.max_dimension),Image.Resampling.LANCZOS)
            resized=image.size; resize_time=time.perf_counter()-resize_start; encode_start=time.perf_counter(); out=io.BytesIO(); image.save(out,format='JPEG',quality=82,optimize=True)
        encoded=base64.b64encode(out.getvalue()).decode('ascii')
        return original,resized,resize_time,time.perf_counter()-encode_start,'data:image/jpeg;base64,'+encoded

    async def _fetch_bytes(self, page, src):
        """Download through the browser context so session cookies/auth apply."""
        # `page` may be a Frame (the task lives in an iframe); Frame has no
        # .request, but its owning Page does.
        api = getattr(page, 'request', None) or page.page.request
        response = await api.get(src)
        if not response.ok:
            raise RuntimeError(f'image fetch HTTP {response.status}')
        return await response.body()

    async def _screenshot_bytes(self, page, item):
        # The lab snapshot carries an exact CSS selector; the generic DOM
        # snapshot only knows the element's position within its scope.
        css = item.get('css')
        if css:
            return await page.locator(css).first.screenshot(type='png')
        selector = 'img,canvas,svg,[style*="background-image"]'
        dom_index = int(item.get('dom_index', item.get('index', 0)))
        scope = item.get('scope_selector') or 'body'
        return await page.locator(scope).first.locator(selector).nth(dom_index).screenshot(type='png')

    @staticmethod
    def _clean_src(src):
        src = (src or '').strip()
        match = re.match(r'^url\((["\']?)(.*?)\1\)$', src, re.I)
        return match.group(2).strip() if match else src

    async def _prepare(self, page, item):
        # Always inline as base64: remote URLs are session-protected on the
        # annotation platform, so the vision API cannot fetch them itself.
        src = self._clean_src(item.get('src'))
        if src:
            cached = self.cache.get(src)
            if cached:
                return cached
        async with self.semaphore:
            if src:
                cached = self.cache.get(src)
                if cached:
                    return cached
            data = source = None
            if src.startswith('data:image/') and ',' in src:
                try:
                    data, source = base64.b64decode(src.split(',', 1)[1]), 'data_url'
                except Exception:
                    data = None
            elif src.startswith(('http://', 'https://')) and page is not None:
                try:
                    data, source = await self._fetch_bytes(page, src), 'url_download'
                except Exception:
                    data = None
            if data is None:
                if page is None:
                    raise RuntimeError('cannot prepare image without a page')
                data, source = await self._screenshot_bytes(page, item), 'element_screenshot'
            key = src or 'bytes:' + hashlib.sha256(data).hexdigest()
            cached = self.cache.get(key)
            if cached:
                return cached
            original, resized, resize_time, encoding_time, url = await asyncio.to_thread(self._resize_encode, data)
            result = PreparedImage(url, original, resized, resize_time, encoding_time, source=source)
            self.cache.put(key, result)
            return result

    async def prepare(self,context,trace=None):
        # Order matters: image 1 must stay image 1 or the vision answer maps to
        # the wrong radio. When the snapshot knows the real positions (the lab
        # reads them from alt="Generated image N"), trust them; only fall back
        # to "biggest two" when positions are unknown.
        images=context.images
        if images and all(x.get('index') for x in images):
            items=sorted(images,key=lambda x:x['index'])[:2]
        else:
            items=sorted(images,key=lambda x:(x.get('width',0)*x.get('height',0)),reverse=True)[:2]
        if len(items)<2: return []
        started=time.perf_counter(); results=await asyncio.gather(*(self._prepare(context.page,item) for item in items)); total=time.perf_counter()-started
        if trace:
            trace.durations['image_discovery']=trace.durations.get('image_discovery',0.0)
            trace.durations['image_resize']=sum(x.resize_time for x in results)
            trace.durations['image_encoding']=sum(x.encoding_time for x in results)
            trace.durations['image_prepare']=total
        return results

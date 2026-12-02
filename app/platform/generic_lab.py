from .adapter import PlatformAdapter
class GenericLabAdapter(PlatformAdapter):
    def get_platform_name(self): return "EXTERNAL_LAB"
    async def _text(self, page):
        try: return (await page.title()) + " " + (await page.locator("body").inner_text(timeout=3000))
        except Exception: return ""
    async def is_login_page(self, page):
        text=(await self._text(page)).lower()
        try: return await page.locator('input[type="password"]').count()>0 or any(x in text for x in ("sign in","log in","login","iniciar sesión"))
        except Exception: return False
    async def is_task_page(self, page):
        text=(await self._text(page)).lower()
        return any(x in text for x in ("prompt","instructions","criteria","evaluation"))
    async def detect(self, page):
        return bool(await self._text(page)) and not (await self.is_login_page(page))

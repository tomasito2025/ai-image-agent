class HealthMonitor:
    async def check(self, manager, adapter, detector):
        page=manager.page
        if not page or page.is_closed(): return False
        try: await page.url; await adapter.is_login_page(page); await detector.is_task_available(page); return True
        except Exception: return False

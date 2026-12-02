class RecoveryManager:
    def __init__(self, config): self.config=config; self.errors=0
    async def recover(self, page):
        for attempt in range(self.config.max_retries):
            try:
                await page.reload(wait_until="domcontentloaded"); self.errors=0; return True
            except Exception:
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=self.config.page_load_timeout)
                    self.errors=0; return True
                except Exception:
                    if attempt + 1 == self.config.max_retries: break
        self.errors += 1; return False

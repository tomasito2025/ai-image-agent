async def capture_task_screenshot(page,task_selector=None):
 if task_selector:
  try: return await page.locator(task_selector).screenshot(type='png')
  except Exception: pass
 return await page.screenshot(type='png',full_page=False)

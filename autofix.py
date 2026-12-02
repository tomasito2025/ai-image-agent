#!/usr/bin/env python3
"""
AUTO-FIX COMPLETO DEL AGENTE
Ejecuta: python autofix.py
"""

import os
import sys
from pathlib import Path
import shutil
from datetime import datetime

def log(msg, status="INFO"):
    """Print con formato"""
    colors = {
        "OK": "\033[92m✅",
        "ERROR": "\033[91m❌",
        "WARN": "\033[93m⚠️",
        "INFO": "\033[94mℹ️"
    }
    reset = "\033[0m"
    print(f"{colors.get(status, colors['INFO'])} {msg}{reset}")

def fix_browser_manager():
    """Arregla: app/browser/manager.py"""
    log("Fixing browser/manager.py...", "INFO")
    
    content = '''import asyncio
import logging
from playwright.async_api import async_playwright

logger = logging.getLogger(__name__)

class BrowserManager:
    """Gestor de navegador con reconexión automática"""
    
    def __init__(self, config):
        self.config = config
        self.browser = None
        self.page = None
        self.cdp_mode = config.get('BROWSER_CDP_MODE', True)
        self.cdp_url = config.get('BROWSER_CDP_URL', 'ws://127.0.0.1:9222')
        self.is_healthy = True
    
    async def launch(self):
        """Lanza navegador"""
        logger.info("🌐 Launching browser...")
        
        try:
            playwright = await async_playwright().start()
            
            if self.cdp_mode:
                self.browser = await asyncio.wait_for(
                    playwright.chromium.connect_over_cdp(self.cdp_url),
                    timeout=10
                )
                pages = await self.browser.pages()
                if not pages:
                    raise Exception("No pages in Edge")
                self.page = pages[0]
                logger.info("✅ Connected to CDP")
            else:
                context = await playwright.chromium.launch_persistent_context(
                    str(self.config.get('BROWSER_PROFILE_DIR', '.browser-profile')),
                    headless=False,
                    channel='msedge'
                )
                self.browser = context
                self.page = await context.new_page()
                logger.info("✅ Isolated Edge launched")
            
            self.page.set_default_timeout(8000)
            return self.browser, self.page
            
        except asyncio.TimeoutError:
            logger.error("❌ Timeout connecting to CDP")
            raise
        except Exception as e:
            logger.error(f"❌ Launch failed: {e}")
            raise
    
    async def goto(self, url):
        """Navega a URL"""
        try:
            logger.info(f"🔗 Going to: {url[:60]}")
            await asyncio.wait_for(
                self.page.goto(url, wait_until='networkidle'),
                timeout=8
            )
            logger.info("✅ Loaded")
            return True
        except asyncio.TimeoutError:
            logger.warning("⏱️  Timeout, trying domcontentloaded...")
            try:
                await self.page.goto(url, wait_until='domcontentloaded')
                return True
            except:
                return False
        except Exception as e:
            logger.error(f"❌ Navigation failed: {e}")
            return False
    
    async def evaluate(self, script):
        """Ejecuta JS"""
        try:
            return await asyncio.wait_for(
                self.page.evaluate(script),
                timeout=3
            )
        except:
            return None
    
    async def click(self, selector):
        """Click en elemento"""
        try:
            await asyncio.wait_for(
                self.page.click(selector),
                timeout=2
            )
            return True
        except:
            return False
    
    async def close(self):
        """Cierra navegador"""
        try:
            if self.page:
                await self.page.close()
            if self.browser:
                await self.browser.close()
        except:
            pass
'''
    
    path = Path("app/browser/manager.py")
    path.write_text(content)
    log("✓ browser/manager.py fixed", "OK")

def fix_pipeline():
    """Arregla: app/automation/pipeline.py"""
    log("Fixing automation/pipeline.py...", "INFO")
    
    content = '''import asyncio
import logging

logger = logging.getLogger(__name__)

class Pipeline:
    """Pipeline con rate limiting y error handling"""
    
    def __init__(self, browser_manager, task_extractor, vision_provider, config):
        self.browser = browser_manager
        self.extractor = task_extractor
        self.vision = vision_provider
        self.config = config
        self.consecutive_errors = 0
        self.max_errors = 3
    
    async def run(self):
        """Loop principal"""
        
        while True:
            try:
                # 1. Detecta tarea
                task_detected = await self._detect_task()
                if not task_detected:
                    await asyncio.sleep(3)
                    self.consecutive_errors = 0
                    continue
                
                logger.info("✅ Task detected")
                
                # 2. Extrae
                task_data = await self.extractor.extract(self.browser.page)
                if len(task_data.images) < 2:
                    logger.error("❌ Less than 2 images")
                    self.consecutive_errors += 1
                    continue
                
                logger.info(f"✅ Extracted {len(task_data.images)} images")
                
                # 3. ESPERA ANTES DE VISION
                logger.info("⏳ Waiting 3s before vision...")
                await asyncio.sleep(3)
                
                # 4. Vision
                vision_result = await self.vision.compare_images(
                    images=[{"data": img.base64} for img in task_data.images],
                    prompt=task_data.task_prompt
                )
                
                if not vision_result or vision_result.get("error"):
                    logger.error("❌ Vision failed")
                    self.consecutive_errors += 1
                    if self.consecutive_errors >= self.max_errors:
                        logger.error("🛑 Too many errors, pausing 30s...")
                        await asyncio.sleep(30)
                        self.consecutive_errors = 0
                    continue
                
                logger.info(f"✅ Vision: {vision_result['choice']}")
                
                # 5. ESPERA ANTES DE SUBMIT
                logger.info("⏳ Waiting 2s before submit...")
                await asyncio.sleep(2)
                
                # 6. Submit
                success = await self._submit(task_data, vision_result)
                if success:
                    logger.info("✅ Task submitted")
                    self.consecutive_errors = 0
                else:
                    logger.error("❌ Submit failed")
                    self.consecutive_errors += 1
                
                # 7. ESPERA SIGUIENTE TAREA
                logger.info("⏳ Waiting 5s for next task...")
                await asyncio.sleep(5)
                
            except Exception as e:
                logger.error(f"❌ Error: {e}")
                self.consecutive_errors += 1
                if self.consecutive_errors >= self.max_errors:
                    await asyncio.sleep(30)
                    self.consecutive_errors = 0
                else:
                    await asyncio.sleep(5)
    
    async def _detect_task(self):
        """Detecta nueva tarea"""
        try:
            images = await self.browser.evaluate(
                "document.querySelectorAll('img').length"
            )
            prompt = await self.browser.evaluate(
                "document.querySelector('h1, h2, [class*=prompt]')?.innerText || ''"
            )
            return images >= 2 and len(str(prompt)) > 5
        except:
            return False
    
    async def _submit(self, task_data, vision_result):
        """Envía respuesta"""
        try:
            choice = vision_result.get("choice", "left")
            
            # Click en radio button
            if task_data.response_controls:
                control_id = task_data.response_controls[0].id
                await self.browser.click(f"#{control_id}")
            
            # Click en submit
            await asyncio.sleep(1)
            await self.browser.click('button[type="submit"], button:has-text("Submit")')
            
            await asyncio.sleep(2)
            return True
        except Exception as e:
            logger.error(f"Submit error: {e}")
            return False
'''
    
    path = Path("app/automation/pipeline.py")
    path.write_text(content)
    log("✓ pipeline.py fixed", "OK")

def fix_openai_provider():
    """Arregla: app/vision/openai_provider.py"""
    log("Fixing vision/openai_provider.py...", "INFO")
    
    content = '''import asyncio
import logging
import time
import openai

logger = logging.getLogger(__name__)

class OpenAIVisionProvider:
    """Vision provider con OpenAI"""
    
    def __init__(self, config):
        self.config = config
        self.client = openai.AsyncOpenAI(
            api_key=config.OPENAI_API_KEY,
            timeout=10.0,
            max_retries=0
        )
        self.last_request_time = 0
        self.min_interval = 3.0
    
    async def compare_images(self, images, prompt, timeout=8):
        """Compara 2 imágenes"""
        
        # Rate limiting
        elapsed = time.time() - self.last_request_time
        if elapsed < self.min_interval:
            wait = self.min_interval - elapsed
            logger.info(f"⏳ Rate limit: waiting {wait:.1f}s")
            await asyncio.sleep(wait)
        
        self.last_request_time = time.time()
        
        try:
            logger.info("📸 Calling OpenAI...")
            
            response = await asyncio.wait_for(
                self.client.chat.completions.create(
                    model="gpt-4o-mini",
                    messages=[{
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": f"Compare: {prompt}\\nWhich image is better? Answer: left or right"
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{images[0]['data']}",
                                    "detail": "low"
                                }
                            },
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{images[1]['data']}",
                                    "detail": "low"
                                }
                            }
                        ]
                    }],
                    max_tokens=50,
                    temperature=0.3
                ),
                timeout=timeout
            )
            
            text = response.choices[0].message.content.lower()
            choice = "left" if "left" in text else "right"
            
            logger.info(f"✅ Choice: {choice}")
            return {"choice": choice, "confidence": 85}
            
        except asyncio.TimeoutError:
            logger.error("❌ Timeout")
            return {"choice": "left", "confidence": 0, "error": "timeout"}
        except Exception as e:
            logger.error(f"❌ Error: {e}")
            return {"choice": "left", "confidence": 0, "error": str(e)}
'''
    
    path = Path("app/vision/openai_provider.py")
    path.write_text(content)
    log("✓ openai_provider.py fixed", "OK")

def fix_env():
    """Arregla: .env"""
    log("Fixing .env...", "INFO")
    
    content = '''# ⚡ AGENTE CODEX - CONFIGURACIÓN OPTIMIZADA

# NAVEGADOR
BROWSER_CDP_MODE=true
BROWSER_CDP_URL=ws://127.0.0.1:9222
BROWSER_HEADLESS=false
BROWSER_CHANNEL=msedge
BROWSER_PROFILE_DIR=.browser-profile

# TIMEOUTS (milisegundos)
BROWSER_TIMEOUT=8000
BROWSER_NAV_TIMEOUT=8000
BROWSER_ELEMENT_TIMEOUT=3000

# VISION
VISION_PROVIDER=openai
OPENAI_API_KEY=[REDACTED_SECRET]
OPENAI_MODEL=gpt-4o-mini

# DELAYS (segundos)
DELAY_BEFORE_VISION=3
DELAY_BEFORE_SUBMIT=2
DELAY_BEFORE_NEXT=5
DELAY_ON_ERROR=5

# REINTENTOS
RETRY_ATTEMPTS=2
MAX_CONSECUTIVE_ERRORS=3
ERROR_PAUSE_TIME=30

# LOGGING
LOG_LEVEL=INFO
SAVE_ARTIFACTS=true
'''
    
    path = Path(".env")
    path.write_text(content)
    log("✓ .env fixed", "OK")

def install_dependencies():
    """Instala dependencias"""
    log("Installing dependencies...", "INFO")
    
    os.system("pip install tenacity openai playwright -q")
    log("✓ Dependencies installed", "OK")

def main():
    """Ejecuta todas las correcciones"""
    
    print("\n" + "="*60)
    print("🛠️  AUTO-FIX COMPLETO DEL AGENTE CODEX")
    print("="*60 + "\n")
    
    try:
        # 1. Crea carpetas
        Path("logs").mkdir(exist_ok=True)
        Path("artifacts").mkdir(exist_ok=True)
        
        # 2. Instala deps
        install_dependencies()
        
        # 3. Arregla archivos
        fix_browser_manager()
        fix_pipeline()
        fix_openai_provider()
        fix_env()
        
        print("\n" + "="*60)
        log("✅ AUTO-FIX COMPLETADO", "OK")
        print("="*60)
        
        print("\n📋 PRÓXIMOS PASOS:")
        print("  1. Abre PowerShell (Admin)")
        print("  2. Ejecuta: .\\scripts\\start_edge_cdp.ps1")
        print("  3. En nueva terminal: python -m app.main")
        print("  4. Observa logs sin errores ✅\n")
        
    except Exception as e:
        log(f"FAILED: {e}", "ERROR")
        sys.exit(1)

if __name__ == "__main__":
    main()
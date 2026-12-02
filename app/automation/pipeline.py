import asyncio
import time
import logging
import base64
import io

try:
    import aiohttp
except Exception:
    aiohttp = None

try:
    from PIL import Image
except Exception:
    Image = None

from app.performance import PerfTrace
from app.task.fingerprint import TaskFingerprint
from app.task.deduplicator import TaskDeduplicator
from app.task.extractor import TaskExtractor
from app.vision.image_pipeline import ImagePreparer

logger = logging.getLogger('agent')

class TaskPipeline:
    def __init__(self, provider, extractor=None, deduplicator=None, image_preparer=None):
        self.vision_provider = provider
        self.task_extractor = extractor or TaskExtractor()
        self.deduplicator = deduplicator or TaskDeduplicator()
        self.image_pipeline = image_preparer or ImagePreparer()
        self.page = None
        self._stop = False

    async def set_page(self, page):
        self.page = page

    async def _detect_task(self):
        """Detecta nueva tarea de comparaciÃ³n en la pÃ¡gina actual."""
        if self.page is None:
            logger.debug("_detect_task: no page set")
            return False
        try:
            task_data = await self.task_extractor.extract_task(self.page)
        except Exception as exc:
            logger.error("Task detection failed during extract: %s", str(exc))
            return False

        # ValidaciÃ³n
        imgs = getattr(task_data, 'images', [])
        prompt = getattr(task_data, 'task_prompt', None) or getattr(task_data, 'prompt', None)
        ctrls = getattr(task_data, 'response_controls', None) or getattr(task_data, 'response_controls', [])

        if len(imgs) < 2:
            logger.warning("Task detection failed: < 2 images (found=%d)", len(imgs))
            return False

        if not prompt or not str(prompt).strip():
            logger.warning("Task detection failed: no prompt")
            return False

        if len(ctrls) < 1:
            logger.warning("Task detection failed: no controls found")
            return False

        logger.info("Task detected: %s", str(prompt)[:200])
        return True

    async def _download_image(self, url, timeout=10):
        """Download image bytes, preserving the authenticated browser session."""
        if not url:
            return None
        try:
            if self.page:
                try:
                    try:
                        resp = await self.page.request.get(url, timeout=timeout * 1000)
                    except TypeError:
                        # Lightweight test doubles and older Playwright wrappers
                        # may not expose the timeout keyword.
                        resp = await self.page.request.get(url)
                    if resp and resp.ok:
                        return await resp.body()
                except Exception as e:
                    logger.debug("Authenticated Playwright request failed: %s", e)
            if aiohttp is None:
                return None
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        return await resp.read()
                    logger.warning("Image download returned status %s for %s", resp.status, url)
                    return None
        except Exception as exc:
            logger.warning("Failed to download image %s: %s", url, str(exc))
            return None

    async def _normalize_image(self, image_bytes, max_side=1024):
        """Normalize image bytes: resize and return base64-encoded jpeg bytes."""
        if not image_bytes:
            return None
        try:
            if Image is None:
                # PIL not available: return base64 of original
                return base64.b64encode(image_bytes).decode('ascii')
            img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
            w, h = img.size
            scale = min(1.0, float(max_side) / max(w, h))
            if scale < 1.0:
                img = img.resize((int(w*scale), int(h*scale)), Image.LANCZOS)
            out = io.BytesIO()
            img.save(out, format='JPEG', quality=90)
            b = out.getvalue()
            return base64.b64encode(b).decode('ascii')
        except Exception as exc:
            logger.debug("_normalize_image failed: %s", exc)
            try:
                return base64.b64encode(image_bytes).decode('ascii')
            except Exception:
                return None

    async def _prepare_images(self, task_data):
        """Prepara imÃ¡genes para visiÃ³n: descarga, normaliza y codifica."""
        prepared = []
        imgs = getattr(task_data, 'images', [])
        for i, img in enumerate(imgs):
            try:
                logger.info("Preparing image %d/%d src=%s", i+1, len(imgs), getattr(img, 'src', '')[:200])
                image_bytes = await self._download_image(getattr(img, 'src', ''))
                if not image_bytes:
                    logger.warning("Failed to download image %d", i)
                    continue
                normalized = await self._normalize_image(image_bytes)
                if not normalized:
                    logger.warning("Failed to normalize image %d", i)
                    continue
                prepared.append({
                    'index': i,
                    'data': normalized,
                    'label': f'Image {i+1}',
                    'orig': img,
                })
            except Exception as exc:
                logger.error("Exception preparing image %s: %s", getattr(img,'src',''), str(exc))
        logger.info("Prepared %d/%d images", len(prepared), min(2, len(imgs)))
        return prepared

    async def _call_vision(self, images, prompt, timeout=60):
        """Llama al proveedor de visiÃ³n con timeout."""
        if self.vision_provider is None:
            logger.error("Vision provider not configured")
            return None
        logger.info("Calling vision provider (model=%s)â€¦",
                    getattr(self.vision_provider, 'model', '?'))
        try:
            # Prefer compare_images (returns VisionResult from updated provider)
            if hasattr(self.vision_provider, 'compare_images'):
                coro = self.vision_provider.compare_images(images=images, prompt=prompt)
            elif hasattr(self.vision_provider, 'analyze_task_from_b64'):
                b64_1 = images[0].get('data', '') if len(images) > 0 else ''
                b64_2 = images[1].get('data', '') if len(images) > 1 else ''
                coro = self.vision_provider.analyze_task_from_b64(prompt, [], b64_1, b64_2)
            else:
                logger.error("Vision provider has no usable API")
                return None

            resp = await asyncio.wait_for(coro, timeout=timeout)
            logger.info("Vision response: answer=%s confidence=%s",
                        getattr(resp, 'suggested_answer', '?'),
                        getattr(resp, 'confidence', '?'))
            return resp
        except asyncio.TimeoutError:
            logger.error("Vision timeout after %ds", timeout)
            return None
        except Exception as e:
            logger.error("Vision call failed: %s", str(e))
            return None

    async def _decide_and_map(self, vision_response, task_data):
        """Interpreta la respuesta y la mapea a un control del task_data."""
        if not vision_response:
            logger.warning("No vision response, skipping")
            return None
        # vision_response expected to provide a 'choice' or 'decision'
        decision = None
        if isinstance(vision_response, dict):
            decision = vision_response.get('choice') or vision_response.get('decision') or vision_response.get('choice_label')
        else:
            # try to stringify
            decision = str(vision_response)
        decision = (decision or '').lower()
        logger.info("Decision: %s", decision)

        controls = getattr(task_data, 'response_controls', []) or []
        if not controls:
            logger.warning("No controls to map to")
            return None

        # mapping rules
        left_keys = ['left','first','image_a','option_a','a']
        right_keys = ['right','second','image_b','option_b','b']
        # exact mapping
        if any(k in decision for k in left_keys):
            control = controls[0] if len(controls) > 0 else None
        elif any(k in decision for k in right_keys):
            control = controls[1] if len(controls) > 1 else (controls[0] if controls else None)
        else:
            logger.warning("Unknown decision: %s", decision)
            return None

        if control is None:
            logger.warning("Could not map decision to a control")
            return None

        label = getattr(control, 'label', None) or getattr(control, 'text', None) or getattr(control, 'value', None)
        logger.info("Mapped to control: %s", str(label))
        return control

    async def _submit_response(self, control):
        """Hace click en el control y en submit, espera confirmaciÃ³n."""
        if self.page is None:
            logger.error("No page set for submission")
            return False
        try:
            label = getattr(control, 'label', None) or getattr(control, 'text', None) or getattr(control, 'value', '')
            logger.info("Submitting: %s", label)
            # Try by id
            id_attr = None
            try:
                attrs = getattr(control, 'attributes', {}) or {}
                id_attr = attrs.get('id') or getattr(control, 'id', None)
            except Exception:
                id_attr = None

            clicked = False
            if id_attr:
                try:
                    await self.page.click(f"#{id_attr}")
                    clicked = True
                except Exception:
                    logger.debug("Click by id failed: %s", id_attr)
            # Try by input value
            if not clicked and getattr(control,'value',None):
                try:
                    await self.page.click(f"input[value=\"{control.value}\"]")
                    clicked = True
                except Exception:
                    logger.debug("Click by input[value] failed for %s", control.value)
            # Try by button text
            if not clicked and label:
                try:
                    await self.page.click(f"button:has-text(\"{label}\")")
                    clicked = True
                except Exception:
                    logger.debug("Click by button text failed for %s", label)
            # Last resort: click first radio
            if not clicked:
                try:
                    await self.page.click('input[type="radio"]')
                    clicked = True
                except Exception:
                    logger.debug("Fallback click radio failed")

            await self.page.wait_for_timeout(500)

            # Click submit
            submit_selectors = ['button[type="submit"]', 'input[type="submit"]']
            submitted = False
            for sel in submit_selectors:
                try:
                    await self.page.click(sel)
                    submitted = True
                    break
                except Exception:
                    continue
            if not submitted:
                # try button with Submit text (case-insensitive)
                try:
                    await self.page.click('button:has-text("Submit")')
                    submitted = True
                except Exception:
                    logger.debug('Submit button click failed by text')

            if submitted:
                try:
                    await self.page.wait_for_navigation(timeout=5000)
                except Exception:
                    await self.page.wait_for_timeout(1000)
                logger.info('Response submitted')
                return True
            else:
                logger.warning('Submit button not found')
                return False
        except Exception as e:
            logger.error('Submit failed: %s', str(e))
            return False

    async def run(self, page=None):
        """Loop principal del pipeline. Si se pasa page, lo asigna."""
        if page is not None:
            await self.set_page(page)
        if self.page is None:
            raise RuntimeError('No page set for pipeline run')

        logger.info('Pipeline started')
        while not self._stop:
            try:
                # 1. Detecta
                ok = await self._detect_task()
                if not ok:
                    await self.page.wait_for_timeout(2000)
                    continue

                # 2. Extrae (ya hecho en detect but re-extract to get full task)
                task_data = await self.task_extractor.extract_task(self.page)

                # 3. Prepara imÃ¡genes
                images = await self._prepare_images(task_data)
                if len(images) < 2:
                    logger.error('Not enough images after prepare')
                    await self.page.wait_for_timeout(2000)
                    continue

                # 4. Llama visiÃ³n
                # For vision provider we pass list of base64 image data
                vision_images = [ {'index': p['index'], 'data': p['data'], 'label': p['label']} for p in images[:2] ]
                prompt = getattr(task_data, 'task_prompt', None) or getattr(task_data, 'prompt', '')
                vision_response = await self._call_vision(vision_images, prompt)

                # 5. Decide
                control = await self._decide_and_map(vision_response, task_data)

                # 6. EnvÃ­a
                if control:
                    await self._submit_response(control)

                # 7. Espera siguiente tarea
                await self.page.wait_for_timeout(3000)

            except asyncio.CancelledError:
                logger.info('Pipeline cancelled')
                break
            except Exception as e:
                logger.error('Pipeline error: %s', str(e), exc_info=True)
                await self.page.wait_for_timeout(5000)

        logger.info('Pipeline stopped')

    async def stop(self):
        self._stop = True

    # Backwards-compatible API used by app/main.py
    async def process(self, page, signature=None, trace=None):
        """
        Detect task, prepare images, call vision. Returns result dict.
        Does NOT submit â€” submission is handled by main.py -> handle_result.
        """
        await self.set_page(page)
        start = time.perf_counter()
        try:
            task = await self.task_extractor.extract_task(page)
            prompt = getattr(task, 'task_prompt', None) or getattr(task, 'prompt', '')
            image_sources = '|'.join(getattr(img, 'src', '') for img in getattr(task, 'images', []))
            fingerprint = TaskFingerprint.create(signature or f'{prompt}||{image_sources}')
            if self.deduplicator.seen(fingerprint):
                return {'status': 'SAME_TASK', 'task': task, 'vision': None}
            images = await self._prepare_images(task)
            if len(images) < 2:
                logger.warning('process: only %d image(s) found — retrying extraction', len(images))
                for attempt in range(3):
                    await page.wait_for_timeout(1500)
                    task = await self.task_extractor.extract_task(page)
                    images = await self._prepare_images(task)
                    if len(images) >= 2:
                        break
                if len(images) < 2:
                    logger.warning('process: only %d image(s) found after retries', len(images))
                    return {'status': 'IMAGE_EXTRACTION_UNCERTAIN', 'task': task, 'vision': None}
            prompt = getattr(task, 'task_prompt', None) or getattr(task, 'prompt', '')
            logger.info("[PROMPT_EXTRACT] len=%d preview=%s", len(prompt), repr(prompt[:120]))
            if not prompt or not str(prompt).strip():
                logger.warning('process: no prompt text found')
                return {'status': 'PROMPT_EXTRACTION_UNCERTAIN', 'task': task, 'vision': None}
            vision_images = [
                {'index': p['index'], 'data': p['data'], 'label': p['label']}
                for p in images[:2]
            ]
            
            orig_1 = images[0].get('orig') if len(images) > 0 else None
            orig_2 = images[1].get('orig') if len(images) > 1 else None
            logger.info("OPCION 1 alt=%s src=%s", getattr(orig_1, 'alt', ''), str(getattr(orig_1, 'src', ''))[:100])
            logger.info("OPCION 2 alt=%s src=%s", getattr(orig_2, 'alt', ''), str(getattr(orig_2, 'src', ''))[:100])
            
            # Prepare reference images if available
            references = []
            ref_images = getattr(task, 'reference_images', [])
            for rimg in ref_images:
                try:
                    ref_bytes = await self._download_image(getattr(rimg, 'src', ''))
                    if ref_bytes:
                        normalized_ref = await self._normalize_image(ref_bytes)
                        if normalized_ref:
                            references.append(normalized_ref)
                except Exception as e:
                    logger.warning('Failed to prepare reference image: %s', str(e))
            
# For process() we call compare_images which takes reference parameter
            if self.vision_provider is None:
                return {'status': 'VISION_PROVIDER_NOT_CONFIGURED', 'task': task, 'vision': None}
                
            vision_timeout = float(getattr(self.vision_provider, 'timeout', 120.0))
            b64_1 = images[0].get('data', '') if len(images) > 0 else ''
            b64_2 = images[1].get('data', '') if len(images) > 1 else ''
            
            try:
                # Prefer analyze_task_from_b64 when available so we can pass base64 directly
                if hasattr(self.vision_provider, 'analyze_task_from_b64'):
                    b64_ref = references if references else None
                    try:
                        coro = self.vision_provider.analyze_task_from_b64(prompt, [], b64_1, b64_2, b64_ref, task_id=(signature or fingerprint))
                    except TypeError:
                        coro = self.vision_provider.analyze_task_from_b64(prompt, [], b64_1, b64_2, b64_ref)
                elif hasattr(self.vision_provider, 'analyze_task'):
                    try:
                        coro = self.vision_provider.analyze_task(prompt, [], b64_1, b64_2, task_id=(signature or fingerprint))
                    except TypeError:
                        coro = self.vision_provider.analyze_task(prompt, [], b64_1, b64_2)
                elif hasattr(self.vision_provider, 'compare_images'):
                    ref_data = {'data': references[0], 'label': 'Reference'} if references else None
                    try:
                        coro = self.vision_provider.compare_images(images=vision_images, prompt=prompt, reference=ref_data)
                    except TypeError:
                        coro = self.vision_provider.compare_images(vision_images, prompt, reference=ref_data)
                else:
                    return {'status': 'VISION_PROVIDER_NOT_CONFIGURED', 'task': task, 'vision': None}

                vision_response = await asyncio.wait_for(coro, timeout=vision_timeout)
            except asyncio.TimeoutError:
                logger.error("Vision timeout after %.0fs", vision_timeout)
                return {
                    'status': 'VISION_TIMEOUT', 'task': task, 'vision': None,
                    'error': f'La evaluación visual superó {vision_timeout:.0f} segundos.',
                    'prompt': prompt, 'b64_1': b64_1, 'b64_2': b64_2, 'specifications': getattr(task, 'specifications', []) or getattr(task, 'criteria', []),
                }
            except Exception as e:
                logger.error("Vision call failed: %s", str(e))
                return {
                    'status': 'VISION_FAILED', 'task': task, 'vision': None,
                    'error': str(e),
                    'prompt': prompt, 'b64_1': b64_1, 'b64_2': b64_2, 'specifications': getattr(task, 'specifications', []) or getattr(task, 'criteria', []),
                }
                
            if vision_response is None:
                return {
                    'status': 'VISION_FAILED', 'task': task, 'vision': None,
                    'error': 'El proveedor no devolviÃ³ un resultado.',
                    'prompt': prompt, 'b64_1': b64_1, 'b64_2': b64_2, 'specifications': getattr(task, 'specifications', []) or getattr(task, 'criteria', []),
                }
            # Always use b64 for display â€” HTTP URLs from Mindrift require session cookies
            img1_src = f"data:image/jpeg;base64,{b64_1}" if b64_1 else getattr(images[0].get('orig'), 'src', '') if len(images) > 0 else ''
            img2_src = f"data:image/jpeg;base64,{b64_2}" if b64_2 else getattr(images[1].get('orig'), 'src', '') if len(images) > 1 else ''

            total_ms = (time.perf_counter() - start) * 1000
            self.deduplicator.mark_seen(fingerprint)
            return {
                'status': 'NEW_TASK',
                'task': task,
                'prompt': prompt,
                'specifications': getattr(task, 'specifications', []) or getattr(task, 'criteria', []),
                'image_url_1': img1_src,
                'image_url_2': img2_src,
                'b64_1': b64_1,
                'b64_2': b64_2,
                'prepared_images': images[:2],
                'reference_prepared': bool(references),
                'vision': vision_response,
                'metrics': {'total_ms': total_ms, 'vision_ms': getattr(vision_response, 'processing_time_ms', 0)},
            }
        except Exception as exc:
            logger.error('process failed: %s', str(exc), exc_info=True)
            return {'status': 'CYCLE_ERROR', 'error': str(exc), 'vision': None}




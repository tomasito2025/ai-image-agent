"""Entry point: connects to Edge over CDP and runs the full task pipeline.

Flow:
  CDP connect → navigate to Mindrift lab → wait for task →
  extract images + prompt → call vision API → decide → submit →
  emit [PROGRESS] event → repeat up to max_tasks.

GUI events (written to stdout, parsed by the GUI launcher):
  [STATE] status=<INITIALIZING|ANALYZING_IMAGES|WAITING_FOR_HUMAN_DECISION|...>
  [PROMPT] text=<url_encoded_prompt>
  [TRANSLATION] text=<url_encoded_spanish_text>
  [REQUIREMENTS] must_have=<json_array> must_not_have=<json_array>
  [IMAGE_URLS] img1=<url> img2=<url>
  [AI_RECOMMENDATION] answer=1 confidence=0.91 reasoning=<url_encoded>
  [AWAIT_HUMAN_DECISION] answer=1 confidence=0.91
  [PROGRESS] completed=N total=M answer=X confidence=0.92 ms=1234
  [TASK_DONE] task_num=N max_tasks=M
  [MAX_TASKS_REACHED] completed=N
  [AGENT_ERROR] msg=...
"""
from __future__ import annotations

import argparse, asyncio, logging, os, signal, sys, urllib.parse
from pathlib import Path

# Prevent UnicodeEncodeError crashes on Windows CMD
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.config import Config
from app.browser.manager import BrowserManager
from app.browser.recovery import RecoveryManager
from app.browser.mindrift_navigator import open_lab, ensure_on_mindrift
from app.automation.pipeline import TaskPipeline
from app.automation.lab_runtime import LabRuntime
from app.task.lab import LabDetector, LabExtractor
from app.task.deduplicator import TaskDeduplicator
from app.vision.factory import create_vision_provider
from app.vision.image_pipeline import ImagePreparer
from app.security.sanitizer import sanitize

LOG_DIR = Path('logs')


def setup_logging(verbose=False):
    LOG_DIR.mkdir(exist_ok=True)
    handlers = [
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_DIR / 'agent.log', encoding='utf-8'),
    ]

    class TaggingFormatter(logging.Formatter):
        TAG_MAP = [
            ('STARTUP',    ['STARTING']),
            ('CDP',        ['CDP_CONNECTED', 'CDP_READY', 'CDP']),
            ('NAV',        ['[NAV]']),
            ('BROWSER',    ['BROWSER', 'LAB_ATTACHED', 'LAB_TAB_REUSED']),
            ('TASK',       ['TASK_DETECTED', 'NO_TASK', 'SAME_TASK', 'TASK']),
            ('EXTRACTION', ['EXTRACTION', 'IMAGE_EXTRACTION', 'PROMPT_EXTRACTION']),
            ('VISION',     ['VISION', 'VISION_PROVIDER', 'ANALYZE', 'DECISION']),
            ('BLUESMINDS', ['BLUESMINDS', 'api.bluesminds.com']),
            ('PIPELINE',   ['PIPELINE', 'TIMING']),
            ('RUNTIME',    ['SUBMITTED', 'SUBMIT_FAILED', 'RUNTIME', 'SELECTED']),
            ('PROGRESS',   ['[PROGRESS]', '[TASK_DONE]', '[MAX_TASKS']),
            ('ERROR',      ['ERROR', 'CYCLE_ERROR', 'EXCEPTION', 'STOPPED after']),
            ('SHUTDOWN',   ['CLOSING', 'STOPPED', 'SHUTDOWN']),
        ]

        def format(self, record: logging.LogRecord) -> str:
            msg = super().format(record)
            upper = msg.upper()
            tag = None
            for t, keys in self.TAG_MAP:
                for k in keys:
                    if k in upper:
                        tag = t
                        break
                if tag:
                    break
            return (f'[{tag}] ' if tag else '') + msg

    fmt = '[%(asctime)s] %(levelname)s %(message)s'
    formatter = TaggingFormatter(fmt=fmt, datefmt='%H:%M:%S')
    for h in handlers:
        h.setFormatter(formatter)
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        handlers=handlers, force=True)
    return logging.getLogger('agent')


log = logging.getLogger('agent')


def describe_provider(cfg):
    p = (cfg.vision_provider or '').lower().strip()
    if not p or p == 'none':
        return 'VISION disabled (VISION_PROVIDER=none)'
    if p == 'cascade':
        q_key = os.getenv('QWEN_API_KEY', '')
        q_url = os.getenv('QWEN_BASE_URL', 'https://ws-gq9n6w8fxo7h3a1m.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1')
        q_fast = os.getenv('QWEN_FAST_MODEL', 'qwen-vl-max')
        q_plus = os.getenv('QWEN_PLUS_MODEL', 'qwen-vl-plus')
        return (f'VISION provider=cascade fast_model={q_fast} plus_model={q_plus} '
                f'base_url={q_url} key={"set" if q_key else "MISSING"}')
    return (f'VISION provider={cfg.vision_provider} model={cfg.vision_model} '
            f'base_url={cfg.vision_base_url} '
            f'key={"set" if cfg.vision_api_key else "MISSING"}')



def _emit(event: str, **kwargs):
    """Emit a structured machine-readable event for the GUI parser."""
    parts = ' '.join(f'{k}={urllib.parse.quote(str(v), safe="")}' for k, v in kwargs.items())
    print(f'[{event}] {parts}', flush=True)


async def handle_result(result, runtime, cfg, page, signature, task_num, max_tasks):
    """Log outcome and submit when allowed. Returns status string."""
    status = result.get('status', 'UNKNOWN')

    if status == 'SAME_TASK':
        log.debug('SAME_TASK (already processed)')
        return status

    # ── Emit UI context immediately ──
    prompt_text = result.get('prompt', '')
    specs = result.get('specifications', [])
    
    if prompt_text:
        log.info('[PROMPT_EXTRACT] len=%d preview=%s', len(prompt_text), repr(prompt_text[:120]))
        _emit('PROMPT', text=prompt_text)
        from app.vision.translator import translate_prompt_to_spanish
        translation = translate_prompt_to_spanish(prompt_text)
        _emit('TRANSLATION', text=translation)
        
        from app.vision.decomposer import decompose_prompt
        import json as _json
        req_set = decompose_prompt(prompt_text, specs)
        _emit('REQUIREMENTS',
              must_have=_json.dumps(req_set.must_haves, ensure_ascii=False),
              must_not_have=_json.dumps(req_set.must_not_haves, ensure_ascii=False))

    b64_1 = result.get('b64_1', '')
    b64_2 = result.get('b64_2', '')
    img1 = f"data:image/jpeg;base64,{b64_1}" if b64_1 else result.get('image_url_1', '')
    img2 = f"data:image/jpeg;base64,{b64_2}" if b64_2 else result.get('image_url_2', '')
    if img1 or img2:
        _emit('IMAGE_URLS', img1=img1, img2=img2)
    # ─────────────────────────────────

    if status in ('PROMPT_EXTRACTION_UNCERTAIN', 'IMAGE_EXTRACTION_UNCERTAIN', 'DOM_ONLY'):
        log.warning('%s — human review required', status)
        _emit('STATE', status='INSUFFICIENT_EVIDENCE')
        return status

    if status == 'VISION_PROVIDER_NOT_CONFIGURED':
        log.error('VISION_PROVIDER_NOT_CONFIGURED — set VISION_PROVIDER/VISION_API_KEY in .env')
        _emit('STATE', status='VISION_FAILED')
        return status

    if status == 'VISION_TIMEOUT':
        msg = result.get('error', 'La evaluación visual excedió el tiempo permitido.')
        log.error('VISION_TIMEOUT — %s', msg)
        _emit('STATE', status='VISION_FAILED', msg=msg)
        _emit('AGENT_ERROR', msg=msg)
        return status

    if status == 'VISION_FAILED':
        msg = result.get('error', 'El proveedor de visión no pudo completar la evaluación.')
        log.error('VISION_FAILED — %s', sanitize(msg))
        _emit('STATE', status='VISION_FAILED', msg=msg)
        _emit('AGENT_ERROR', msg=msg)
        return status

    if status == 'CYCLE_ERROR':
        log.error('CYCLE_ERROR: %s', result.get('error', ''))
        _emit('STATE', status='ERROR', msg=result.get('error', ''))
        return status

    vision = result.get('vision')
    if vision is None:
        log.warning('No vision result in pipeline output (status=%s)', status)
        _emit('STATE', status='VISION_FAILED')
        return status

    from app.vision.evaluator_engine import EvaluatorEngine
    from app.vision.human_decisions import record_human_decision
    from app.vision.translator import translate_reasoning_to_spanish

    # Translate reasoning to simple Spanish for GUI
    reasoning_es = translate_reasoning_to_spanish(vision.reasoning)

    import json
    raw_data_json = json.dumps(getattr(vision, 'raw_data', {}) or {})
    
    # Emit AI Recommendation with Spanish reasoning & raw_data
    _emit('AI_RECOMMENDATION',
          answer=vision.suggested_answer,
          confidence=f'{vision.confidence:.2f}',
          reasoning=vision.reasoning[:400],
          reasoning_es=reasoning_es[:500],
          raw_data=raw_data_json)

    # Log and emit human-friendly card (wrapped in try-except to prevent encoding crash)
    card_str = ""
    try:
        _card_engine = EvaluatorEngine()
        card_str = _card_engine.format_recommendation_card(prompt_text, vision)
        log.info("%s", card_str)
        _emit('CARD_TEXT', text=card_str)
    except Exception as exc:
        log.warning("Could not format recommendation card: %s", exc)

    metrics = result.get('metrics', {})
    if metrics.get('total_ms'):
        log.info('[PIPELINE] TIMING total=%.0fms', metrics['total_ms'])

    if not cfg.auto_submit:
        log.info('[PIPELINE] AUTO_SUBMIT=false (Human-in-the-Loop) — Awaiting human decision.')
        _emit('STATE', status='WAITING_FOR_HUMAN_DECISION')
        _emit('AWAIT_HUMAN_DECISION',
              answer=vision.suggested_answer,
              confidence=f'{vision.confidence:.2f}')
        _emit_progress(task_num, max_tasks, vision.suggested_answer,
                       vision.confidence, metrics.get('total_ms', 0))
        return 'DECIDED_NO_SUBMIT'

    if vision.confidence < cfg.vision_min_confidence:
        log.warning('Confidence %.2f below VISION_MIN_CONFIDENCE %.2f — skipping submit',
                    vision.confidence, cfg.vision_min_confidence)
        _emit('STATE', status='LOW_CONFIDENCE')
        return 'DECIDED_LOW_CONFIDENCE'

    _emit('STATE', status='SUBMITTING')
    try:
        # Wait out any human-verification (captcha) gate before selecting/submitting.
        hv = await runtime.wait_for_human_clear(page, timeout_s=90)
        if hv.get('detected'):
            log.info('[HUMAN] human-verification resolved after %.1fs', hv.get('waited_s', 0))
        actual_choice = await runtime.execute(page, vision.suggested_answer, signature)
        submitted = actual_choice if actual_choice in ('1', '2') else vision.suggested_answer
        record_human_decision(prompt_text, vision.suggested_answer, vision.confidence, submitted, vision.reasoning)
        log.info('SUBMITTED answer=%s', submitted)
        _emit('STATE', status='SUBMITTED')
        _emit_progress(task_num, max_tasks, submitted,
                       vision.confidence, metrics.get('total_ms', 0))
        return 'SUBMITTED'
    except Exception as exc:
        log.error('SUBMIT_FAILED: %s', sanitize(str(exc)))
        _emit('STATE', status='SUBMIT_FAILED')
        return 'SUBMIT_FAILED'


def _emit_progress(task_num: int, max_tasks: int, answer: str,
                   confidence: float, ms: float):
    """Write machine-readable progress line for the GUI parser."""
    total = max_tasks if max_tasks > 0 else '?'
    print(f'[PROGRESS] completed={task_num} total={total} '
          f'answer={answer} confidence={confidence:.2f} ms={ms:.0f}',
          flush=True)


async def run(once=False, timeout_ms=0, verbose=False, max_tasks: int = 0):
    global log
    log = setup_logging(verbose)
    cfg = Config()

    log.info('[STARTUP] STARTING env=%s cdp=%s url=%s',
             cfg.app_environment, cfg.browser_cdp_mode, cfg.browser_cdp_url)
    try:
        from app import __release__, __version__
        log.info('[STARTUP] VERSION=%s (%s)', __version__, __release__)
    except Exception:
        pass
    log.info(describe_provider(cfg))
    if max_tasks > 0:
        log.info('[STARTUP] MAX_TASKS=%d', max_tasks)

    manager  = BrowserManager(cfg)
    recovery = RecoveryManager(cfg)
    detector = LabDetector()
    extractor = LabExtractor()
    provider  = create_vision_provider(cfg)
    pipeline  = TaskPipeline(
        provider,
        extractor=extractor,
        deduplicator=TaskDeduplicator(cfg.max_seen_tasks),
        image_preparer=ImagePreparer(cfg.vision_max_image_size,
                                     cfg.vision_max_parallel_images),
    )
    runtime = LabRuntime(detector=detector, manager=manager)

    stop = asyncio.Event()

    def request_stop(*_):
        if not stop.is_set():
            log.info('[SHUTDOWN] SHUTDOWN requested')
            stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, ValueError):
            signal.signal(sig, request_stop)

    page        = None
    last_status = None
    task_count  = 0

    try:
        # ── Connect to browser ────────────────────────────────────────────────
        page = await manager.start()
        log.info('[CDP] CDP_CONNECTED url=%s', sanitize(page.url)[:140])

        if not cfg.browser_cdp_mode:
            log.info('Browser launched. Log in to Mindrift and the agent will take over.')

        # ── Navigate to annotation lab ────────────────────────────────────────
        log.info('[NAV] Waiting for lab to be opened manually…')
        page = await open_lab(manager.context, timeout_ms=cfg.page_load_timeout * 10)
        log.info('[BROWSER] LAB_ATTACHED url=%s', sanitize(page.url)[:140])

        # ── Main loop ─────────────────────────────────────────────────────────
        previous_signature = None

        while (not stop.is_set()
               and recovery.errors < cfg.max_consecutive_errors):

            # Check task limit
            if max_tasks > 0 and task_count >= max_tasks:
                log.info('[MAX_TASKS_REACHED] completed=%d', task_count)
                print(f'[MAX_TASKS_REACHED] completed={task_count}', flush=True)
                break

            try:
                # Wait for a new (or first) task
                waiter  = asyncio.create_task(
                    detector.wait_for_task(page, previous_signature,
                                           timeout=timeout_ms))
                stopper = asyncio.create_task(stop.wait())
                done, pending = await asyncio.wait(
                    {waiter, stopper}, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

                if waiter not in done:
                    break

                signature          = waiter.result()
                previous_signature = signature
                log.info('[TASK] TASK_DETECTED (task #%d)', task_count + 1)

                result = await pipeline.process(page, signature=signature)
                result_status = result.get('status', 'UNKNOWN')
                retry_same_task = False  # Disabled automatic retries on vision failures to save credits
                if not retry_same_task:
                    task_count += 1
                last_status = await handle_result(
                    result, runtime, cfg, page, signature, task_count, max_tasks)

                if retry_same_task:
                    previous_signature = None
                    log.warning('[VISION] Retrying the current task after a temporary vision failure.')
                    await asyncio.sleep(3)
                    continue

                print(f'[TASK_DONE] task_num={task_count} max_tasks={max_tasks}',
                      flush=True)
                log.info('[TASK_DONE] task_num=%d max_tasks=%d status=%s',
                         task_count, max_tasks, last_status)

                recovery.errors = 0

                if once:
                    break

            except asyncio.CancelledError:
                raise
            except PlaywrightTimeoutError:
                log.info('NO_TASK within %sms', timeout_ms)
                last_status = last_status or 'NO_TASK'
                if once:
                    break
                continue
            except Exception as exc:
                msg = str(exc)
                log.error('[ERROR] CYCLE_ERROR %s: %s', type(exc).__name__, sanitize(msg))
                print(f'[AGENT_ERROR] msg={sanitize(msg)[:200]}', flush=True)
                last_status = last_status or 'CYCLE_ERROR'
                
                if 'TargetClosed' in msg or 'Connection closed' in msg or 'detached' in msg.lower():
                    log.info('[NAV] Re-attaching to lab after navigation/closure...')
                    await asyncio.sleep(2)
                    try:
                        await manager.get_page()
                        page = await open_lab(manager.context, timeout_ms=5000)
                        recovery.errors = 0
                        previous_signature = None
                    except Exception as reconnect_exc:
                        log.warning('[NAV] Re-attach failed: %s', sanitize(str(reconnect_exc)))
                        recovery.errors += 1
                        await asyncio.sleep(2)
                else:
                    if page is not None:
                        await recovery.recover(page)
                    else:
                        recovery.errors += 1
                        
                if once:
                    break

        if recovery.errors >= cfg.max_consecutive_errors:
            log.error('STOPPED after %s consecutive errors', recovery.errors)

    finally:
        log.info('[SHUTDOWN] CLOSING')
        if provider is not None and hasattr(provider, 'close'):
            try:
                await provider.close()
            except Exception:
                pass
        await manager.close()
        log.info('[SHUTDOWN] STOPPED')

    return last_status


def main():
    parser = argparse.ArgumentParser(description='AI-Image-Agent')
    parser.add_argument('--once',       action='store_true',
                        help='process a single task and exit')
    parser.add_argument('--timeout',    type=int, default=0,
                        help='ms to wait for a task (0 = wait forever)')
    parser.add_argument('--verbose',    action='store_true')
    parser.add_argument('--max-tasks',  type=int, default=0,
                        help='stop after N tasks (0 = unlimited)')
    args = parser.parse_args()
    try:
        asyncio.run(run(
            once=args.once,
            timeout_ms=args.timeout,
            verbose=args.verbose,
            max_tasks=args.max_tasks,
        ))
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()

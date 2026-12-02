from __future__ import annotations

import asyncio, json, statistics
from pathlib import Path
from app.automation.runtime import AutomationRuntime
from app.browser.manager import BrowserManager
from app.config import Config
from app.performance import PerfTrace
from app.vision.factory import create_vision_provider
from app.vision.image_pipeline import ImagePreparer

RUNS=5

def p95(values):
    ordered=sorted(values); return ordered[min(len(ordered)-1,max(0,int((len(ordered)-1)*.95+.5)))]
def stats(values): return {'average':statistics.mean(values),'median':statistics.median(values),'p95':p95(values),'min':min(values),'max':max(values)}

async def main():
    cfg=Config(); manager=BrowserManager(cfg); runtime=AutomationRuntime(manager); provider=None; session=PerfTrace(); dom=[]; image=[]; completed=[]
    preparer=ImagePreparer(cfg.vision_max_image_size,cfg.vision_max_parallel_images)
    try:
        await runtime.start(session); page=await runtime.wait_for_task(trace=session)
        contexts=[]
        for i in range(RUNS):
            trace=PerfTrace(); context=await runtime.capture(page,trace); contexts.append(context); dom.append(trace.total); print(f'DOM Task {i+1}: {trace.total:.4f}s')
        trace=PerfTrace(); prepared=await preparer.prepare(contexts[-1],trace); image.append(trace.total)
        print(f'IMAGE EXTRACTION: {trace.total:.4f}s ({len(prepared)} images)')
        try: provider=create_vision_provider(cfg)
        except ValueError as exc: print(f'VISION PROVIDER: NOT CONFIGURED ({exc})')
        if provider is None: print('VISION PROVIDER: NOT CONFIGURED\nEND-TO-END BENCHMARK: BLOCKED')
        else:
            previous=None
            for i in range(RUNS):
                trace=PerfTrace(); page=await runtime.wait_for_task(previous_signature=previous,trace=trace) if previous else await runtime.wait_for_task(trace=trace); context=await runtime.capture(page,trace); previous=context.body_text
                prepared=await preparer.prepare(context,trace)
                with trace.phase('vision',category='external'): decision=await provider.analyze_task(context.prompt,context.instructions,prepared[0],prepared[1])
                await runtime.execute(decision.suggested_answer,page,trace); completed.append(trace.summary()); print(f'Task {i+1}: REAL SUCCESS {trace.total:.4f}s')
    finally:
        if provider and hasattr(provider,'close'): await provider.close()
        await manager.close()
    ds=stats(dom); report={'dom_only':ds,'image_extraction_after':image[0] if image else None,'image_extraction_before':12.037,'vision_configured':provider is not None,'completed_tasks':len(completed),'end_to_end':stats([x['total'] for x in completed]) if completed else None,'connect_cdp':session.durations.get('connect_cdp',0.0)}
    Path('performance_report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(f'DOM ONLY P50: {ds["median"]:.4f}s\nDOM ONLY P95: {ds["p95"]:.4f}s')

if __name__=='__main__': asyncio.run(main())

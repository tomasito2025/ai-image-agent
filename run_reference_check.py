import asyncio
from types import SimpleNamespace
from app.automation.pipeline import TaskPipeline
from app.task.lab import LabExtractor
from tests.test_end_to_end_wiring import REFERENCE_SNAPSHOT, _Page

async def inspect():
    extractor = LabExtractor()
    data = await extractor.snapshot(_Page(REFERENCE_SNAPSHOT))
    print('snapshot keys:', list(data.keys()))
    refs = extractor.reference_images(data)
    print('reference_images() returned count:', len(refs))
    for r in refs:
        print('ref src:', r.src, 'alt:', r.alt)
    ctx = await extractor.capture_context(_Page(REFERENCE_SNAPSHOT))
    print('context.raw keys:', list(ctx.raw.keys()))
    print('context reference_images raw:', ctx.raw.get('reference_images'), 'reference_image:', ctx.raw.get('reference_image'))

asyncio.run(inspect())

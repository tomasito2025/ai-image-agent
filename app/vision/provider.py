class VisionProvider:
    allow_partial_data = False
    requires_prepared_images = True

    async def analyze_task(self, prompt, specifications, image_1, image_2, task_id: str | None = None):
        raise NotImplementedError

"""
validator.py
Image vs Interface Validator for AI Image Evaluator.
"""
from typing import Any, Dict

class ImageValidator:
    IGNORED_TAGS = {
        'button', 'input', 'label', 'select', 'textarea', 'form', 'nav', 'header', 'footer'
    }

    IGNORED_CLASSES = {
        'radio', 'checkbox', 'btn', 'button', 'vote', 'option', 'control', 'nav', 'menu'
    }

    @staticmethod
    def is_valid_image_element(element_dict: Dict[str, Any]) -> bool:
        """
        Determines whether a DOM element dictionary represents a valid visual image
        rather than a UI control (radio button, vote button, text label).
        """
        if not isinstance(element_dict, dict):
            return False

        tag = str(element_dict.get('element_type', '')).lower()
        if tag in ImageValidator.IGNORED_TAGS:
            return False

        nearby_text = str(element_dict.get('nearby_text', '')).lower()
        if any(cls in nearby_text for cls in ['vote result', 'radio', 'select option', 'submit']):
            # If the nearby text explicitly indicates an interactive control button
            if 'vote' in nearby_text or 'radio' in nearby_text:
                return False

        # Check dimensions if available
        width = int(element_dict.get('width', 0) or 0)
        height = int(element_dict.get('height', 0) or 0)
        if width > 0 and height > 0:
            if width < 50 or height < 50:
                # Small icons or UI buttons
                return False

        src = str(element_dict.get('src', '')).strip()
        if not src:
            return False

        return True

    @staticmethod
    def filter_valid_images(images: list) -> list:
        """
        Filters a list of image dicts/objects to retain only valid rendered images.
        """
        valid = []
        for img in images:
            img_dict = img if isinstance(img, dict) else (img.__dict__ if hasattr(img, '__dict__') else {})
            if ImageValidator.is_valid_image_element(img_dict):
                valid.append(img)
        return valid

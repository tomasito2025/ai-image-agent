from dataclasses import dataclass, field
from typing import Any
@dataclass
class ImageData:
 index:int; element_type:str; src:str; alt:str=''; width:int=0; height:int=0; nearby_text:str=''; attributes:dict=field(default_factory=dict); confidence:float=0.0; dom_index:int=0; scope_selector:str='body'
@dataclass
class ResponseControl:
 value:str; text:str; tag:str; attributes:dict=field(default_factory=dict); confidence:float=0.0; dom_index:int=0
@dataclass
class TaskData:
 prompt:str; specifications:list[str]; images:list[ImageData]; response_controls:list[ResponseControl]; source_metadata:dict=field(default_factory=dict); reference_images:list[ImageData]=field(default_factory=list)


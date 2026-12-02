import hashlib,re
from dataclasses import dataclass
from app.security.sanitizer import sanitize
@dataclass(frozen=True)
class TaskFingerprint:
 digest:str
 @classmethod
 def create(cls,signature):
  s=re.sub(r'\s+',' ',sanitize(signature or '').lower()).strip()
  return cls(hashlib.sha256(s.encode()).hexdigest())

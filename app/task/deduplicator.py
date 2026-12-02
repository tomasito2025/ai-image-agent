from collections import OrderedDict
class TaskDeduplicator:
 def __init__(self,max_seen_tasks=100): self.max_seen_tasks=max_seen_tasks; self._seen=OrderedDict()
 def _key(self,f): return getattr(f,'digest',f)
 def seen(self,f): return self._key(f) in self._seen
 def is_new(self,f): return not self.seen(f)
 def mark_seen(self,f):
  k=self._key(f); self._seen[k]=None; self._seen.move_to_end(k)
  while len(self._seen)>self.max_seen_tasks: self._seen.popitem(last=False)
 def clear(self): self._seen.clear()
 def size(self): return len(self._seen)

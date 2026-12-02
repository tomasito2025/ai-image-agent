import time
class PerformanceMonitor:
    def start(self): return time.perf_counter()
    def elapsed_ms(self, start): return (time.perf_counter()-start)*1000

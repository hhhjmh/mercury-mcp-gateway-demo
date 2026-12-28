"""CPython 3.10 on Windows uses ~15.6 ms ticks for monotonic; use QPC for samples."""

import time


def millis(start):
    return round((time.perf_counter() - start) * 1000, 3)

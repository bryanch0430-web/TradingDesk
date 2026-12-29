"""Runs a program unchanged inside this process and prints its time and its largest memory (Windows).

python measure.py script.py ARGS          python measure.py -m module ARGS
"""

import atexit
import ctypes
import os
import runpy
import sys
import time


def peak_mb() -> tuple[float, float]:
    """Largest working set and largest private memory of this process so far."""

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
            (n, ctypes.c_size_t) for n in ("peak", "now", "a", "b", "c", "d", "pagefile", "peak_pagefile")
        ]

    c = Counters()
    c.cb = ctypes.sizeof(c)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    ask = ctypes.windll.psapi.GetProcessMemoryInfo
    ask.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    ask(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.peak / 2**20, c.peak_pagefile / 2**20


def main() -> None:
    began = time.perf_counter()

    def last() -> None:
        work, private = peak_mb()
        print(
            f"MEASURED {time.perf_counter() - began:.0f} s, "
            f"working set {work:.0f} MB, private {private:.0f} MB"
        )

    atexit.register(last)
    if sys.argv[1] == "-m":
        sys.argv = sys.argv[2:]
        sys.path[0] = os.getcwd()  # as python -m does
        runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
    else:
        sys.argv = sys.argv[1:]
        sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))  # as python script.py does
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()

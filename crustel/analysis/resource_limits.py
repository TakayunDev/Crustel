# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Resource controls local to a single analysis subprocess."""

from contextlib import contextmanager
import os
import sys
import time


def _limit(name, default):
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


CPU_LIMIT = _limit("CRUSTEL_CPU_LIMIT", 0)
GPU_LIMIT = min(100, _limit("CRUSTEL_GPU_LIMIT", 100))


def worker_count(default):
    return min(default, CPU_LIMIT) if CPU_LIMIT else default


def restrict_cpu():
    """Restrict the worker and native library threads to a subset of allowed CPUs."""
    if not CPU_LIMIT:
        return
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        mask = ctypes.c_size_t()
        system = ctypes.c_size_t()
        process = ctypes.c_void_p(-1)  # GetCurrentProcess pseudo-handle
        if not kernel.GetProcessAffinityMask(process, ctypes.byref(mask), ctypes.byref(system)):
            raise ctypes.WinError(ctypes.get_last_error())
        allowed = mask.value
        if not allowed or CPU_LIMIT >= allowed.bit_count():
            return
        for _ in range(allowed.bit_count() - CPU_LIMIT):
            allowed &= allowed - 1
        if not kernel.SetProcessAffinityMask(process, ctypes.c_size_t(allowed)):
            raise ctypes.WinError(ctypes.get_last_error())
    elif hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:CPU_LIMIT])


def limited_gpu(device):
    return device.type == "cuda" and 0 < GPU_LIMIT < 100


def batch_size(default, device):
    if not limited_gpu(device):
        return default
    # Smaller bursts also leave room for interactive rendering between kernels.
    divisor = 64 if GPU_LIMIT <= 50 else 32 if GPU_LIMIT <= 75 else 16
    return max(1, default // divisor)


@contextmanager
def gpu_budget(device):
    """Pace short GPU stages. This targets duty cycle, not an instantaneous cap."""
    if not limited_gpu(device):
        yield
        return
    import torch

    start = time.perf_counter()
    yield
    torch.cuda.synchronize(device)
    elapsed = time.perf_counter() - start
    time.sleep(elapsed * (100 - GPU_LIMIT) / GPU_LIMIT)

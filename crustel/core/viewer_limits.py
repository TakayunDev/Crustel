# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Viewer-only worker and cache budgets, independent of model inference limits."""

from dataclasses import dataclass
import os
import sys


PROFILES = ("eco", "standard", "fast", "custom")
RANGES = {
    "thumbnails": (1, 32),
    "headers": (1, 16),
    "radius": (0, 8),
    "memory": (0, 4096),
    "icons": (64, 8192),
}


@dataclass(frozen=True)
class ViewerLimits:
    thumbnails: int = 16
    headers: int = 8
    radius: int = 3
    memory: int = 512  # MiB shared by the neighbors, excluding the displayed image
    icons: int = 2048

    @classmethod
    def from_dict(cls, data):
        values = {}
        if isinstance(data, dict):
            for key, (low, high) in RANGES.items():
                value = data.get(key)
                if type(value) is int:
                    values[key] = min(high, max(low, value))
        return cls(**values)

    @property
    def prefetch_pixels(self):
        return self.memory * 1024**2 // (2 * self.radius * 4) if self.radius else 0


def available_mib():
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                            ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                            ("unused", ctypes.c_uint64 * 5)]

            status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.available // 1024**2
        else:
            return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // 1024**2
    except (AttributeError, OSError, ValueError):
        pass
    return 2048


def resolve_limits(profile, custom):
    if profile == "custom":
        return custom
    threads = os.process_cpu_count() or os.cpu_count() or 4
    free = available_mib()
    if profile == "eco":
        target = ViewerLimits(4, 2, 1, 96, 384)
    elif profile == "fast":
        target = ViewerLimits(24, 12, 5, 1024, 4096)
    else:
        target = ViewerLimits()
        threads = max(1, threads * 2 // 3)

    # Bound concurrent full-size decodes as well as the retained images.
    workers = max(1, min(target.thumbnails, threads, free // 384))
    budget = min(target.memory, max(0, free // 12))
    budget = budget // 32 * 32
    radius = min(target.radius, max(1, workers // 3), budget // 64)
    return ViewerLimits(workers, min(target.headers, (workers + 1) // 2),
                        radius, budget if radius else 0, min(target.icons, max(64, free // 3)))

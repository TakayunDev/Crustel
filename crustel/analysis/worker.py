# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Run the image-processing scripts as a separate bundled worker process."""

from __future__ import annotations

import os
import sys

from crustel.core.i18n_manager import set_language


def _restore_redirected_stdio() -> None:
    """Use the launcher's UTF-8 pipe encoding even for existing Windows streams."""
    if sys.platform != "win32":
        return

    import ctypes
    import msvcrt
    import os

    kernel32 = ctypes.windll.kernel32
    kernel32.GetStdHandle.argtypes = [ctypes.c_long]
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    streams = [("stdout", -11), ("stderr", -12)]
    if "--serve" in sys.argv:
        streams.append(("stdin", -10))
    for stream_name, handle_id in streams:
        stream = getattr(sys, stream_name)
        if stream is not None:
            # Bundled Python can ignore PYTHONIOENCODING and use the ANSI code page.
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            continue
        handle = kernel32.GetStdHandle(handle_id)
        if not handle or handle == ctypes.c_void_p(-1).value:
            continue
        mode = "r" if stream_name == "stdin" else "w"
        flags = os.O_RDONLY if mode == "r" else os.O_WRONLY
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | flags)
        stream = os.fdopen(fd, mode, encoding="utf-8", errors="replace", buffering=1)
        setattr(sys, stream_name, stream)


def main(args: list[str] | None = None) -> None:
    _restore_redirected_stdio()
    set_language(os.environ.get("CRUSTEL_LANG", "ja"))
    worker_args = list(sys.argv[1:] if args is None else args)
    if not worker_args:
        raise SystemExit("Expected a worker module name.")

    worker_module = worker_args[0]
    from .resource_limits import restrict_cpu
    restrict_cpu()
    sys.argv = [f"{worker_module}.py", *worker_args[1:]]

    if worker_module == "cluster_2tier":
        from .cluster_2tier import cli

        cli()
    elif worker_module == "tutorial":
        from .tutorial_samples import serve

        serve()
    elif worker_module == "face_groups":
        from .face_groups import serve

        serve()
    elif worker_module == "find_similar_images":
        from . import find_similar_images

        find_similar_images.main()
    else:
        raise SystemExit(f"Unknown worker module: {worker_module}")


if __name__ == "__main__":
    main()

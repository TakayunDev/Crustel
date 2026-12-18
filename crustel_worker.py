# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Run the image-processing scripts as a separate bundled worker process."""

from __future__ import annotations

import sys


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
    for stream_name, handle_id in (("stdout", -11), ("stderr", -12)):
        stream = getattr(sys, stream_name)
        if stream is not None:
            # Bundled Python can ignore PYTHONIOENCODING and use the ANSI code page.
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            continue
        handle = kernel32.GetStdHandle(handle_id)
        if not handle or handle == ctypes.c_void_p(-1).value:
            continue
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY)
        stream = os.fdopen(fd, "w", encoding="utf-8", errors="replace", buffering=1)
        setattr(sys, stream_name, stream)


def main(args: list[str] | None = None) -> None:
    _restore_redirected_stdio()
    worker_args = list(sys.argv[1:] if args is None else args)
    if not worker_args:
        raise SystemExit("Expected a worker module name.")

    worker_module = worker_args[0]
    sys.argv = [f"{worker_module}.py", *worker_args[1:]]

    if worker_module == "cluster_2tier":
        import cluster_2tier

        args = cluster_2tier.parse_args()
        cluster_2tier.main(
            image_dir=args.image_dir,
            out_dir=args.out_dir,
            cache_file=args.cache_file,
            tag_model=args.tag_model,
            use_cache=not args.no_cache,
            dry_run=args.dry_run,
        )
    elif worker_module == "find_similar_images":
        import find_similar_images

        find_similar_images.main()
    else:
        raise SystemExit(f"Unknown worker module: {worker_module}")


if __name__ == "__main__":
    main()

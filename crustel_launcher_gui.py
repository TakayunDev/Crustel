# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Start the desktop app or dispatch a worker without importing Qt."""
import sys


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        from crustel.core.runtime import MANIFEST, Runtimes
        # Libraries may try to launch a Python helper via sys.executable.
        # A frozen launcher cannot run arbitrary Python modules.
        if sys.argv[1:2] in (["-m"], ["-c"]):
            sys.exit(1)
        if MANIFEST.exists() and sys.argv[1:2] == ["--check-runtime"]:
            try:
                variant = sys.argv[2]
                Runtimes().activate(variant)
                import torch
                import torchvision
                import timm
                if variant == "gpu":
                    if not torch.cuda.is_available():
                        sys.exit(2)
                    sample = torch.ones((16, 16), device="cuda")
                    if (sample @ sample)[0, 0].item() != 16:
                        sys.exit(2)
            except Exception:
                import traceback
                from crustel.analysis.worker import _restore_redirected_stdio
                _restore_redirected_stdio()
                traceback.print_exc()
                sys.exit(1)
            sys.exit(0)
        if MANIFEST.exists() and sys.argv[1:2] == ["--worker"]:
            manager = Runtimes()
            manager.activate(manager.selected())
    if sys.argv[1:2] == ["--worker"]:
        from crustel.analysis.worker import main
        main(sys.argv[2:])
    else:
        from crustel.ui.launcher import main
        sys.exit(main())

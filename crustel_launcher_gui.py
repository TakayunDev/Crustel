# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Start the desktop app or dispatch a worker without importing Qt."""
import sys


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        from crustel.analysis.worker import main
        main(sys.argv[2:])
    else:
        from crustel.ui.launcher import main
        sys.exit(main())

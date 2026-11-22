#!/usr/bin/env python3
"""Starter – die App liegt im Paket devicehub/ (gleichwertig: python3 -m devicehub).

Aufruf:  peripherie.py [--tray] [--test-device]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from devicehub.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

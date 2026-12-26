"""Run apk-anywhere with ``python -m apk_anywhere``. """

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

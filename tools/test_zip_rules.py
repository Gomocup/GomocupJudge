"""Backward-compatible CLI launcher; implementation lives in `gomocup.validator.cli`."""

import os
import sys

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if os.path.isdir(_SRC_DIR) and _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from gomocup.validator.cli import *  # noqa: F401,F403,E402
from gomocup.validator.cli import main  # noqa: E402

if __name__ == "__main__":
    main()

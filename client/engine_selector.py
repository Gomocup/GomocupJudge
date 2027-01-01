"""Backward-compatible shim; implementation lives in `gomocup.judge.engine_selector`."""

import os
import sys

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if os.path.isdir(_SRC_DIR) and _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from gomocup.judge.engine_selector import *  # noqa: F401,F403,E402

"""Make the in-tree ``cocotbext.axi5`` package importable when the tests are run
without first installing the package (e.g. ``pytest`` from a fresh checkout)."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

#!/usr/bin/env python3
"""Run the simulator-independent AXI5 unit tests without pytest.

    python3 run_tests.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_atomic
import test_tag
import test_poison

if __name__ == "__main__":
    test_atomic._run_all()
    test_tag._run_all()
    test_poison._run_all()
    print("\nALL PURE-PYTHON AXI5 CORE TESTS PASSED")

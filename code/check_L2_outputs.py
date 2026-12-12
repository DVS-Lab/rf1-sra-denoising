#!/usr/bin/env python3
"""Use the common frozen-plan and lock policy for check_L2_outputs."""
import sys

from workflow import main

if __name__ == "__main__":
    sys.exit(main(['check', '--stage', 'l2'] + sys.argv[1:]))

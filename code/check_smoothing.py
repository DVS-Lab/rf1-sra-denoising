#!/usr/bin/env python3
"""Use the common frozen-plan and lock policy for check_smoothing."""
import sys

from workflow import main

if __name__ == "__main__":
    sys.exit(main(['check', '--stage', 'smoothing'] + sys.argv[1:]))

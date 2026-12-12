#!/usr/bin/env python3
"""Use the common frozen-plan and lock policy for build_L1_manifest."""
import sys

from workflow import main

if __name__ == "__main__":
    sys.exit(main(['preflight'] + sys.argv[1:]))

#!/usr/bin/python3 -I
"""Polkit entry point restricted to previously authorized VPN profiles."""
import sys

sys.path.insert(0, "/usr/lib/omarchy-sstp-manager")
from privileged import main

if __name__ == "__main__":
    try:
        main(quick=True)
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)

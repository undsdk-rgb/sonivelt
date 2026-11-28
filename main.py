"""Sonivelt Windows Audio Receiver root entry point.

Allows running `python main.py [args]`.
"""

import sys
from sonivelt.main import main

if __name__ == "__main__":
    sys.exit(main())

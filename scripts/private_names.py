#!/usr/bin/env python3
"""The toolkit's search for private names and details, on this repository: python3 scripts/private_names.py [FILE or FOLDER ...].

The search itself is src/tidewater_toolkit/private_names.py; every tool runs it as python -m tidewater_toolkit.private_names."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))   # so that it also runs without the toolkit installed
from tidewater_toolkit import private_names  # noqa: E402
from tidewater_toolkit.private_names import *  # noqa: E402,F403 (Ledger's and Catalog's package scripts read it from here)

private_names.ROOT = HERE

if __name__ == "__main__":
    sys.exit(private_names.main(sys.argv[1:]))

"""Compatibility alias for tidewater_toolkit.precheck."""

import sys

from tidewater_toolkit import precheck

sys.modules[__name__] = precheck

if __name__ == "__main__":
    raise SystemExit(precheck.main())

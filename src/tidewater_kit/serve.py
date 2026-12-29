"""Compatibility alias for tidewater_toolkit.serve."""

import sys

from tidewater_toolkit import serve

sys.modules[__name__] = serve

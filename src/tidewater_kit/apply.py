"""Compatibility alias for tidewater_toolkit.apply."""

import sys

from tidewater_toolkit import apply

sys.modules[__name__] = apply

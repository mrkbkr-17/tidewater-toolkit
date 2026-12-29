"""Compatibility alias for tidewater_toolkit.testing."""

import sys

from tidewater_toolkit import testing

sys.modules[__name__] = testing

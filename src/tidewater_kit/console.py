"""Compatibility alias for tidewater_toolkit.console."""

import sys

from tidewater_toolkit import console

sys.modules[__name__] = console

"""Compatibility alias for tidewater_toolkit.cli."""

import sys

from tidewater_toolkit import cli

sys.modules[__name__] = cli

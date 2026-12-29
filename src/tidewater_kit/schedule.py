"""Compatibility alias for tidewater_toolkit.schedule."""

import sys

from tidewater_toolkit import schedule

sys.modules[__name__] = schedule

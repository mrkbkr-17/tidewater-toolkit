"""Compatibility alias for tidewater_toolkit.plan."""

import sys

from tidewater_toolkit import plan

sys.modules[__name__] = plan

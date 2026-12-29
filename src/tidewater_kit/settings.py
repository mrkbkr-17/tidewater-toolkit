"""Compatibility alias for tidewater_toolkit.settings."""

import sys

from tidewater_toolkit import settings

sys.modules[__name__] = settings

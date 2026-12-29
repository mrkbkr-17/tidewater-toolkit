"""Compatibility alias for tidewater_toolkit.pages."""

import sys

from tidewater_toolkit import pages

sys.modules[__name__] = pages

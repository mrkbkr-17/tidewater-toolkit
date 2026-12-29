"""Compatibility alias for tidewater_toolkit.aws."""

import sys

from tidewater_toolkit import aws

sys.modules[__name__] = aws

from importlib import import_module
from importlib.metadata import version
import subprocess
import sys

import tidewater_kit
import tidewater_toolkit


def test_legacy_imports_share_modules():
    assert tidewater_kit.__version__ == tidewater_toolkit.__version__ == version("tidewater-toolkit")
    for name in "apply aws cli console pages plan precheck schedule serve settings testing".split():
        assert import_module(f"tidewater_kit.{name}") is import_module(f"tidewater_toolkit.{name}")


def test_legacy_precheck(tmp_path):
    result = subprocess.run([sys.executable, "-m", "tidewater_kit.precheck", str(tmp_path)],
                            capture_output=True, text=True, check=True)
    assert "Checked" in result.stdout

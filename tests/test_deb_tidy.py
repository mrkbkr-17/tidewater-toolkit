"""tw-deb build --tidy and tw-deb search, on a made-up package folder. Made-up names; offline; nothing is built."""

import base64
import hashlib
import subprocess
import sys

import pytest

from tidewater_toolkit import private_names
from tidewater_toolkit.deb import main, tidy

SITE = "opt/tidewater/lamp/python/lib/python3.13/site-packages"


@pytest.fixture
def package(tmp_path, monkeypatch):
    """The unpacked package of a made-up tool, with a list of made-up names. The package's own Python is not run."""
    names = tmp_path / "list.txt"
    names.write_text("Kite Ledger\n=Zorn\n", encoding="utf-8")
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", str(names))
    monkeypatch.setattr(private_names, "ROOT", tmp_path)
    ran = []
    monkeypatch.setattr(tidy, "_python", lambda site, *args: ran.append(args))
    root = tmp_path / "root"
    files = {"tidewater_toolkit/plan.py": '"""Agreed (Pat, 2026-12-15)."""\nX = 1\n', "tidewater_toolkit/testing.py": "", "tidewater_toolkit/private_names.py": "",
             "tidewater_lamp/__init__.py": "", "other/a.py": "Zorn\n",
             **{f"tidewater_{n}-1.dist-info/METADATA": f"Name: {n}\nHome: github" + ".com/x/y\n\n# README\n" for n in ("lamp", "toolkit")},
             "tidewater_toolkit-1.dist-info/entry_points.txt": "[console_scripts]\ntw-deb = tidewater_toolkit.deb:main\ntw-release = tidewater_toolkit.release:main\n",
             "tidewater_toolkit-1.dist-info/RECORD": "tidewater_toolkit/plan.py,sha256=old,1\ntidewater_toolkit/testing.py,sha256=old,1\n",
             "tidewater_lamp-1.dist-info/RECORD": "tidewater_lamp/__init__.py,sha256=old,1\n"}
    for name, text in files.items():
        path = root / SITE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_the_clean_up_and_then_nothing_is_found(package):
    site = package / SITE
    found = tidy.problems(package)
    assert f"a helper file: {SITE}/tidewater_toolkit/testing.py" in found
    assert f"a repository address: {SITE}/tidewater_lamp-1.dist-info/METADATA" in found
    tidy.clean(package, "Turn lamps on")
    assert tidy.problems(package) == []                 # "=Zorn" in another's library is an everyday word
    assert (site / "tidewater_toolkit/plan.py").read_text(encoding="utf-8") == '"""Agreed (the product owner, 2026-12-15)."""\nX = 1\n'
    assert (site / "tidewater_lamp-1.dist-info/METADATA").read_text(encoding="utf-8") == \
        "Name: lamp\n\nTurn lamps on. This copy is part of an installed package.\n"
    assert "release" not in (site / "tidewater_toolkit-1.dist-info/entry_points.txt").read_text(encoding="utf-8")
    data = (site / "tidewater_toolkit/plan.py").read_bytes()
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    assert (site / "tidewater_toolkit-1.dist-info/RECORD").read_text(encoding="utf-8") == f"tidewater_toolkit/plan.py,sha256={digest},{len(data)}\n"


def test_a_name_is_found_in_our_files_and_in_libraries(package):
    tidy.clean(package, "Turn lamps on")
    (package / SITE / "tidewater_lamp/a.py").write_text("# as Zorn asked\n", encoding="utf-8")
    (package / SITE / "other/b.py").write_text("kite ledger\n", encoding="utf-8")
    (package / SITE / "botocore/data").mkdir(parents=True)
    (package / SITE / "botocore/data/c.json").write_text("kite ledger\n", encoding="utf-8")
    assert tidy.problems(package) == [f"a private name: {SITE}/tidewater_lamp/a.py:1", f"a private name: {SITE}/other/b.py"]


def test_the_licence_texts_of_others_may_name_their_repositories(package):
    tidy.clean(package, "Turn lamps on")
    texts = package / SITE / private_names.OTHERS
    texts.parent.mkdir()
    texts.write_text("Its source is at github" + ".com/made-up/library\n", encoding="utf-8")
    assert tidy.problems(package) == []


def test_code_is_never_changed(package):
    (package / SITE / "tidewater_toolkit/plan.py").write_text('X = "(Pat, 2026-12-15"\n', encoding="utf-8")
    with pytest.raises(tidy.TidyError, match="would change code in plan.py"):
        tidy.clean(package, "Turn lamps on")


def test_without_the_list_no_package_is_called_clean(package, monkeypatch):
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", "")
    with pytest.raises(tidy.TidyError, match="no list of private names"):
        tidy.problems(package)


def test_what_is_not_a_package_is_said_plainly(tmp_path, capfd):
    (tmp_path / "a.deb").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["search", str(tmp_path / "a.deb")])
    assert "a.deb could not be unpacked" in capfd.readouterr().err


def test_a_cleaned_package_still_loads_what_makes_packages():
    code = "import sys; sys.modules['tidewater_toolkit.private_names'] = None; import tidewater_toolkit.deb.tidy"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stderr == ""

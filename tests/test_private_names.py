"""private_names finds private names and details, says kind and place only, and finds none here. Made-up names; offline."""

import marshal
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

from tidewater_toolkit import private_names as names

ROOT = Path(__file__).resolve().parents[1]
# A "~" stands in each, so that this file holds none itself.
BAD = {"a job remark": ["(jo~b two-parts)", "# jo~b costs-thing"], "the work queue": ["In~let", "l~lq"],
       "a private note": ["docs/hand~off/2026-01-02-a.md", "docs/pla~ns/x.md", "docs/secu~rity/x.md"],
       "a script of the test build": ["releases/t~ry/a.txt", "# run fresh~.sh"], "a home folder": ["/ho~me/ada/x", "/srv/pro~jects/x"],
       "a private network address": ["10.1~.2.3", "100.7~0.2.3", "box.ts~.net"], "an account number": ["9876~01234567"],
       "an email address": ["ada@made-up~.dev"], "an account number with dashes": ["9876-~5432-1098"],
       "an id from AWS": ["i-0c5~d9e8f7a6b43210", "vpc-9ab~87c6d", "ssoins-72~23f0a1b2c3d4e5", "d-90~1a2b3c4d", "906~1f2a3b4-0b5c3a52-7f3e-4c1d-8a55-1d2f3a4b5c6d"]}
FINE = ["a job well-known", "/home/pat/x", "version 10.1.2", "127.0.0.1", "arn:aws:iam::111122223333:role/x", "account " + "2" * 12, "pat@example.com",
        "packages@tidewater.tools", "docs/deb-packages.md", "9876" + "01234567ab",
        "vpc-0a1b2c3d4e5f60718", "d-1234567890", "1111-2222-3333", "aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb"]


@pytest.fixture
def listed(tmp_path, monkeypatch):
    """A made-up list of names, and files to look through."""
    outside = tmp_path / "list.txt"
    outside.write_text("Kite  Ledger\nzzyzx\n=Zorn\n=\n\n", encoding="utf-8")
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", str(outside))
    folder = tmp_path / "files"
    folder.mkdir()
    return folder


def test_nothing_a_public_copy_would_hold_has_a_private_name_or_detail(monkeypatch):
    monkeypatch.delenv("TIDEWATER_PRIVATE_NAMES", raising=False)       # on a machine without the list the kinds decide alone
    files = names.public()
    held = {p.relative_to(ROOT).as_posix() for p in files}
    tools = {p.relative_to(ROOT).as_posix() for p in ROOT.glob("tools/*/README.md")}      # none in a public copy without tools
    assert {"README.md", "tests/test_private_names.py", *tools} <= held
    assert not [f for f in held if f.startswith(("docs/handoff", "docs/plans", "docs/secu" "rity")) or f in ("docs/status.md", "CLAUDE.md")]
    assert names.places(files) == []


def test_each_kind_is_found_and_examples_are_not(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", "")
    bad = [(kind, one.replace("~", "")) for kind, some in BAD.items() for one in some]
    file = tmp_path / "a.py"
    file.write_text("\n".join([*FINE, *(text for _, text in bad)]), encoding="utf-8")
    assert names.places([file], tmp_path) == [(kind, f"a.py:{n}") for n, (kind, _) in enumerate(bad, len(FINE) + 1)]
    assert names.main([str(tmp_path)]) == 1
    said = capsys.readouterr().out
    assert "names were not looked for" in said and not [text for _, text in bad if text in said.replace(str(tmp_path), "")]


def test_other_peoples_licence_texts_are_passed_over_and_a_copy_elsewhere_is_not(tmp_path, monkeypatch):
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", "")
    for folder, found in (("tidewater_toolkit/deb", []), ("other", ["an email address"])):
        file = tmp_path / folder / "python-library-licences.txt"
        file.parent.mkdir(parents=True)
        file.write_text("Copyright Ada, ada@made-up~.dev".replace("~", ""), encoding="utf-8")
        assert [kind for kind, _ in names.places([file], tmp_path)] == found


def test_a_job_remark_over_two_lines_is_found_where_it_starts(tmp_path, monkeypatch):
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", "")
    bad = ['"""Words (made in one, jo~b\ncosts-thing; moved)."""', "x = 1  # as asked (jo~b\n    # two-parts)", "// from jo~b  \r\n * s3-thing"]
    fine = ["a job\nwell-known", "(a job\n\ncosts-thing", "job\ncosts-thing", "one job\ncosts nothing", "a good job"]
    for n, text in enumerate([*bad, *fine]):
        (tmp_path / f"a{n}.py").write_bytes(f"fine\n{text.replace('~', '')}".encode())
    assert names.places(sorted(tmp_path.iterdir()), tmp_path) == [(names.REMARK, f"a{n}.py:2") for n in range(len(bad))]
    compiled = tmp_path / "b.pyc"                                       # a compiled file keeps the words at its top
    compiled.write_bytes(bytes(16) + marshal.dumps(compile(bad[0].replace("~", ""), "b.py", "exec")))
    assert names.places([compiled], tmp_path) == [(names.REMARK, "b.pyc")]


def test_names_are_found_in_any_form_and_an_everyday_word_only_as_written(listed, capsys):
    for n, text in enumerate(["from Zzyzx's page", "the kite-ledger's word", "import kite_ledger", "# Zorn, 2026", "zorn, ZORN, Zornish"]):
        (listed / f"a{n}.py").write_text(f"fine\n{text}\n", encoding="utf-8")
    (listed / "zzyzx.toml").write_text("fine\n", encoding="utf-8")
    assert names.places(sorted(listed.iterdir()), listed) == [
        *((names.NAME, f"a{n}.py:2") for n in range(4)), (names.NAME, "zzyzx.toml: the file's name")]
    assert names.main([str(listed / "a1.py")]) == 1
    assert "kite" not in capsys.readouterr().out.lower()


def test_a_name_of_more_words_is_found_whatever_stands_between_them(listed, monkeypatch):
    (listed.parent / "list.txt").write_text("Kite Ledger\nlamp post keeper\nlamp_gateway\n=Zorn Vale\n", encoding="utf-8")
    bad = ["as the kite\nledger does", "# as the Kite\r\n# Ledger does", "// kite\n// ledger", " * kite\n * ledger", "<!-- kite\n     ledger -->",
           'X = ("the kite "\n     "ledger")', "X = ('kite' +\n     f'ledger')", 'X = "kite" rb"ledger"', '"kite" "ledger"', '["kite",\n\n "ledger"]',
           r'"kite\nledger"', r'"kite\\r\\n" "ledger"', "<b>kite</b> ledger", "kite<br/>ledger", '<b>kite</b><a\n href="x">ledger</a>', "kite&nbsp;ledger",
           "a kite <ledger>", r"kite \nledger", "a KiteLedger", "kiteledger.example", "KITE_LEDGER = 1", "import lamp_gateway",
           "lamp post keeper", "# a lamp\n# post\n# keeper", "LampPostKeeper", "mykiteledger", "a lamp lamp post keeper", "# Zorn\n# Vale's", "Zorn Vale"]
    fine = ["kites\nledger", "the kite and\nthe ledger", "ledger\nkite", "a lamp\npost", "a lamp post\nkeepers", "zorn\nvale",
            "ZornVale", f"kite{names.WALL}ledger", f"kite\n{names.WALL}\nledger", "kite", "a lamp gateway"]
    file = listed / "a.txt"
    for text in [*bad, *fine]:
        file.write_text(f"fine\n{text}\nfine\n", encoding="utf-8", newline="")
        assert names.places([file], listed) == ([(names.NAME, "a.txt:2")] if text in bad else []), text   # the line where it starts
    file.write_text("<p\n class='x'>one</p>\nkite\nledger, kite ledger\n", encoding="utf-8")
    assert names.places([file], listed) == [(names.NAME, "a.txt:3"), (names.NAME, "a.txt:4")]   # a tag over two lines moves no number


def test_a_name_of_four_letters_or_more_is_found_inside_a_longer_word(listed):
    page = listed / "a.py"
    for text in ("--runkiteledger2", "myKiteLedgers", "zzyzxes", "x9ZZYZX9"):
        page.write_text(f"fine\n{text}\n", encoding="utf-8")
        assert names.places([page], listed) == [(names.NAME, "a.py:2")], text
    for text in ("kites", "Zornish", "ledgers"):                      # half a name, and a "=" name in a longer word
        page.write_text(text, encoding="utf-8")
        assert names.places([page], listed) == [], text
    (listed / "myzzyzxes.py").write_text("fine\n", encoding="utf-8")
    assert names.places([listed / "myzzyzxes.py"], listed) == [(names.NAME, "myzzyzxes.py: the file's name")]


def test_a_three_letter_name_counts_only_alone_or_set_apart_by_capitals(listed):
    (listed.parent / "list.txt").write_text("Ana\n", encoding="utf-8")
    page = listed / "a.py"
    for text in ("ana's", "ANA", "myAnaLamp", "anaLamp", "ana_lamp"):
        page.write_text(text, encoding="utf-8")
        assert names.places([page], listed) == [(names.NAME, "a.py:1")], text
    for text in ("banana", "analog", "Banana", "BANANAS", "Analog", "x9ana"):
        page.write_text(text, encoding="utf-8")
        assert names.places([page], listed) == [], text


def test_this_computer_and_the_owner_are_found_inside_a_longer_word_too(listed, monkeypatch):
    monkeypatch.setattr(names.socket, "gethostname", lambda: "lampbox.example")
    (listed / "a.py").write_text("fine\nmylampbox2\n", encoding="utf-8")
    assert names.places([listed / "a.py"], listed) == [(names.OWNER, "a.py:2")]


def test_a_name_is_not_put_together_from_two_pieces_of_a_compiled_file(listed):
    file, plain = listed / "a.pyc", compile("X = 1", "a.py", "exec")
    for texts, found in ((("the Kite\n    Ledger.",), True), (("a kite", "ledger"), False)):
        file.write_bytes(bytes(16) + marshal.dumps(plain.replace(co_consts=texts)))
        assert names.places([file], listed) == ([(names.NAME, "a.pyc")] if found else []), texts
    file.write_bytes(bytes(16) + b"\xffkite\0\xffledger")              # another Python's: read as raw bytes
    assert names.places([file], listed) == []


def test_what_is_left_on_purpose_does_not_hide_one_more(listed, monkeypatch):
    monkeypatch.setitem(names.LEFT, ("files/a.py", names.NAME), 1)
    (listed / "a.py").write_text("Zorn\n", encoding="utf-8")
    assert names.places([listed / "a.py"], listed) == []
    (listed / "a.py").write_text("Zorn\nZorn\n", encoding="utf-8")
    assert len(names.places([listed / "a.py"], listed)) == 2


def test_a_package_is_searched_and_never_passes_without_the_list(listed, monkeypatch, capsys):
    package = listed / "tidewater_made_up-1-py3-none-any.whl"
    with zipfile.ZipFile(package, "w") as wheel:
        wheel.writestr("tidewater_made_up/a.py", "x = 1\n")
        wheel.writestr("other/b.py", "# Zorn's, but not ours\n")
    assert names.main([str(package)]) == 0 and "clean (1 files)" in capsys.readouterr().out
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", "")
    assert names.main([str(package)]) == 1
    capsys.readouterr()
    monkeypatch.setenv("TIDEWATER_PRIVATE_NAMES", str(listed.parent / "list.txt"))
    with zipfile.ZipFile(package, "a") as wheel:
        wheel.writestr("tidewater_made_up/b.py", "fine\n# as Zorn asked\n")
    assert names.main([str(package)]) == 1 and "tidewater_made_up/b.py:2" in capsys.readouterr().out


def test_the_owners_line_passes_whole_and_only_where_it_belongs(listed):
    line = names.OWNER_LINE.search((ROOT / "LICENSE").read_text(encoding="utf-8"))[0]     # never written here: a test is searched too
    owner = re.fullmatch(r"Copyright [0-9]{4} (.+) \(.+\)", line)[1]
    (listed.parent / "list.txt").write_text(owner + "\n", encoding="utf-8")

    def found(name, text):
        (listed / name).write_text(text, encoding="utf-8")
        return [where for kind, where in names.places([listed / name], listed) if kind == names.NAME]

    for name in names.OWNER_FILES:
        assert found(name, f"Made up\n{line}\n") == found(name, f"Copyright:\n {line}\n") == [], name
        for wrong in (owner, f"{line} too", f"The {line}", f"Copyright: {line}", line.replace("Copyright ", "")):
            assert found(name, f"{line}\n{wrong}\n") == [f"{name}:2"], name
    assert found("README.md", f"{line}\n") == ["README.md:1"]


def test_the_script_holds_no_checksums_of_names():
    assert not re.search(r"[0-9a-fA-F]{32,}", (ROOT / "src/tidewater_toolkit/private_names.py").read_text(encoding="utf-8"))


def test_the_version_git_add_took_is_looked_at_too(listed, monkeypatch, capsys):
    (listed / "a.md").write_text("fine\nas Zorn asked\n", encoding="utf-8")
    (listed / "CLAUDE.md").write_text("Zorn\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(listed)], check=True)
    subprocess.run(["git", "add", "."], cwd=listed, check=True)
    (listed / "a.md").write_text("fine\n", encoding="utf-8")
    (listed / "CLAUDE.md").write_text("fine\n", encoding="utf-8")
    monkeypatch.setattr(names, "public", lambda: [listed / "a.md"])
    monkeypatch.setattr(names, "staged_places", lambda look=names.staged_places: look(listed))
    assert names.main([]) == 1
    said = capsys.readouterr().out
    assert "a private name: a.md:2, in the version marked for saving (git add)" in said and "CLAUDE" not in said and "Zorn" not in said


def test_a_repository_says_what_is_its_own(listed, monkeypatch):
    monkeypatch.setattr(names, "ROOT", listed)
    (listed / "pyproject.toml").write_text('[tool.tidewater.private-names]\nnotes = ["docs/wording/"]\nnot-a-name = ["Zorn saved."]\njobs = ["lamp"]\n', encoding="utf-8")
    (listed / "a.md").write_text("Zorn saved.\nas jo" + "b lamp-one\nZorn\n", encoding="utf-8")
    assert names.places([listed / "a.md"]) == [(names.REMARK, "a.md:2"), (names.NAME, "a.md:3")]
    assert "docs/wording/" in names.notes()


def test_a_file_may_hold_the_repositorys_address_and_nothing_else_private(listed, monkeypatch):
    monkeypatch.setattr(names, "ROOT", listed)
    monkeypatch.setattr(names.socket, "gethostname", lambda: "lampbox.example")
    (listed / "pyproject.toml").write_text('[tool.tidewater.private-names]\naddresses = ["made.lock"]\n', encoding="utf-8")
    for name in ("made.lock", "other.lock"):
        (listed / name).write_text("lampbox\nZorn\n", encoding="utf-8")
    assert names.places([listed / "made.lock", listed / "other.lock"]) == [
        (names.NAME, "made.lock:2"), (names.OWNER, "other.lock:1"), (names.NAME, "other.lock:2")]


def test_a_misspelled_setting_is_refused(listed, monkeypatch):
    monkeypatch.setattr(names, "ROOT", listed)
    (listed / "pyproject.toml").write_text("[tool.tidewater.private-names]\nnote = []\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="may hold notes, not-a-name, jobs"):
        names.places([])

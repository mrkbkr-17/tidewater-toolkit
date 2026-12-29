"""scripts/check.sh runs every step, also after one failed, names the steps that failed and exits with the failure.

Until 2026-12-23 the script stopped at the first failure ("set -e"), so a full check with one failing test never reached
the private-details-and-secrets step. Here the real script runs in a made-up project folder where `uv` is a stand-in
that writes down what it was asked and fails when told to: no test, no build, no network, nothing of this project runs.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STAND_IN = """#!/bin/sh
# A made-up uv: writes down what it was asked; fails when FAIL_WHEN (parts split by ;) names a part of it.
echo "uv $*" >> "$CALLS"
asked="uv $*"
IFS=";"
for word in $FAIL_WHEN; do
  case "$asked" in *"$word"*) echo "made-up failure: $word" >&2; exit "${FAIL_CODE:-1}" ;; esac
done
exit 0
"""
NO_FOLDER = "#!/bin/sh\necho 'made-up failure: no folder' >&2\nexit 1\n"
TESTS = "uv run --group dev pytest -q"
CATALOG, COSTS = (f"uv run --directory tools/{tool} --group dev pytest -q" for tool in ("catalog", "costs"))   # made-up folders here
COMPILES = "uv run python -m compileall -q src"
BUILDS = "uv build -q --wheel --out-dir "
SECRETS = "uv run python -m tidewater_toolkit.precheck ."
NAMES = "uv run python scripts/private_names.py"
FULL = [TESTS, CATALOG, COSTS, NAMES, SECRETS]
QUICK = [COMPILES, BUILDS, NAMES, SECRETS]
PASSED = "Quick check passed. No tests were run: the full scripts/check.sh runs before a release.\n"


@pytest.fixture
def check(tmp_path):
    """Runs a copy of the real script in a made-up project; answers (exit code, the commands it ran, what it said)."""
    project, bin_, temp = tmp_path / "project", tmp_path / "bin", tmp_path / "temp"
    (project / "scripts").mkdir(parents=True)
    for tool in ("catalog", "costs"):
        (project / "tools" / tool).mkdir(parents=True)
        (project / "tools" / tool / "pyproject.toml").touch()
    bin_.mkdir()
    temp.mkdir()
    shutil.copy(ROOT / "scripts" / "check.sh", project / "scripts" / "check.sh")
    (bin_ / "uv").write_text(STAND_IN)
    (bin_ / "uv").chmod(0o755)
    calls = tmp_path / "calls.txt"

    def run(*args, fail="", code=1, folder=True):
        calls.write_text("")
        if not folder:
            (bin_ / "mktemp").write_text(NO_FOLDER)
            (bin_ / "mktemp").chmod(0o755)
        env = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "CALLS": str(calls), "FAIL_WHEN": fail,
               "FAIL_CODE": str(code), "TMPDIR": str(temp)}
        done = subprocess.run(["bash", str(project / "scripts" / "check.sh"), *args], env=env, cwd=tmp_path,
                              capture_output=True, text=True, timeout=60)
        assert list(temp.iterdir()) == []                  # the folder the package was built into is gone again
        run.out = done.stdout
        return done.returncode, calls.read_text().splitlines(), done.stderr

    run.project = project
    return run


def same(ran, expected):
    return len(ran) == len(expected) and all(r.startswith(e) for r, e in zip(ran, expected))


def test_all_well_runs_every_step_in_order_and_exits_0(check):
    for args, steps, out in (((), FULL, ""), (("--quick",), QUICK, PASSED)):
        code, ran, said = check(*args)
        assert code == 0 and same(ran, steps) and said == "" and check.out == out
    assert ran[0] == COMPILES and ran[2:] == [NAMES, SECRETS] and ran[1] != BUILDS       # the build got a folder to build into


def test_without_any_tool_only_the_other_steps_run(check):
    """A public copy may leave tools/ out."""
    shutil.rmtree(check.project / "tools")
    code, ran, said = check()
    assert code == 0 and ran == [TESTS, NAMES, SECRETS] and said == ""


def test_a_failing_test_still_runs_the_secrets_step_and_the_check_fails(check):
    code, ran, said = check(fail=TESTS)
    assert code == 1
    assert ran == FULL and ran[-1] == SECRETS             # the step after the failure ran
    assert "FAILED: the offline tests (exit 1)" in said and "1 of 5 steps FAILED" in said
    assert "private details and secrets (exit" not in said


@pytest.mark.parametrize("args, steps, fail, name", [
    ((), FULL, TESTS, "the offline tests"),
    ((), FULL, COSTS, "the offline tests of tools/costs"),
    ((), FULL, CATALOG, "the offline tests of tools/catalog"),
    ((), FULL, "precheck", "private details and secrets"),
    ((), FULL, "private_names", "private names"),
    (("--quick",), QUICK, "compileall", "the code compiles"),
    (("--quick",), QUICK, "build", "the package builds"),
    (("--quick",), QUICK, "precheck", "private details and secrets"),
])
def test_any_one_failing_step_fails_the_check_with_its_code_and_the_others_still_run(check, args, steps, fail, name):
    code, ran, said = check(*args, fail=fail, code=3)
    assert code == 3 and same(ran, steps)
    assert f"check.sh:   {name} (exit 3)" in said and f"1 of {len(steps)} steps FAILED" in said
    assert "passed" not in check.out


def test_several_failing_steps_are_all_named(check):
    code, ran, said = check(fail="pytest;precheck")
    assert code == 1 and same(ran, FULL)
    assert said.rstrip().splitlines()[-5:] == [
        "check.sh: 4 of 5 steps FAILED (every step ran):", "check.sh:   the offline tests (exit 1)",
        "check.sh:   the offline tests of tools/catalog (exit 1)", "check.sh:   the offline tests of tools/costs (exit 1)",
        "check.sh:   private details and secrets (exit 1)"]
    code, ran, said = check("--quick", fail="compileall;build;precheck", code=4)
    assert code == 4 and same(ran, QUICK)
    assert said.rstrip().splitlines()[-4:] == [
        "check.sh: 3 of 4 steps FAILED (every step ran):", "check.sh:   the code compiles (exit 4)",
        "check.sh:   the package builds (exit 4)", "check.sh:   private details and secrets (exit 4)"]


def test_no_folder_to_build_into_fails_the_build_step_and_the_secrets_step_still_runs(check):
    code, ran, said = check("--quick", folder=False)
    assert code == 1 and ran == [COMPILES, NAMES, SECRETS]
    assert "check.sh:   the package builds (exit 1)" in said and "1 of 4 steps FAILED" in said


def test_a_wrong_word_runs_nothing_and_exits_2(check):
    for args in (("--fast",), ("--quick", "more"), ("",), ("--quick", "--quick")):
        code, ran, said = check(*args)
        assert code == 2 and ran == [] and "usage: scripts/check.sh [--quick]" in said and check.out == ""


def test_every_command_of_the_script_goes_through_step():
    """A command on a line of its own would not be counted, and its failure would be lost: none may be added that way."""
    lines = (ROOT / "scripts" / "check.sh").read_text().splitlines()
    assert "set -uo pipefail" in lines and not any(line.startswith("set -e") for line in lines)
    runs = [line.strip() for line in lines if not line.lstrip().startswith("#")
            and any(word in line.split() for word in ("uv", "python3", "pytest", "python"))]
    build = 'uv build -q --wheel --out-dir "$out"'
    assert len(runs) == 6 and build in runs and all(line.startswith('step "') for line in runs if line != build)
    at = lines.index("  " + build)                         # the build is the last line of the one function a step runs
    assert lines[at - 2].startswith("build_wheel() {") and lines[at + 1] == "}"
    assert [line.strip() for line in lines if "build_wheel" in line.split()] == ['step "the package builds" build_wheel']

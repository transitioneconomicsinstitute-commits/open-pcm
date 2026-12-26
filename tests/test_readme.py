"""Run the README's quick-start commands for real, in a temp folder with a temp HOME."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

README = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")


def _readme_commands():
    """Every `open-pcm ...` command shown in the README's code blocks and inline code."""
    found = set()
    for block in re.findall(r"```\n(.*?)```", README, re.S):
        for line in block.splitlines():
            line = line.split("#")[0].strip()
            if line.startswith("open-pcm "):
                found.add(line)
    found.update(re.findall(r"`(open-pcm [^`]+)`", README))
    return found


def _cli(env, cwd, *args):
    return subprocess.run(
        [sys.executable, "-m", "open_pcm", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=600)


@pytest.fixture
def env(tmp_path):
    e = dict(os.environ, HOME=str(tmp_path / "home"), USERPROFILE=str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return e


def test_readme_documents_the_commands_tested():
    cmds = _readme_commands()
    for needed in ("open-pcm demo out", "open-pcm new my_case",
                   "open-pcm check my_case", "open-pcm run my_case out",
                   "open-pcm compare out_a out_b",
                   "open-pcm compare out_a out_b --csv diff.csv",
                   "open-pcm check my_case --json", "open-pcm version",
                   "open-pcm doctor"):
        assert needed in cmds, needed


def test_readme_quick_start(tmp_path, env):
    r = _cli(env, tmp_path, "version")
    assert r.returncode == 0 and "open-pcm" in r.stdout

    r = _cli(env, tmp_path, "doctor")
    assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout

    r = _cli(env, tmp_path, "demo", "out")
    assert r.returncode == 0, r.stderr
    assert list((tmp_path / "out").glob("report_*.html"))
    assert list((tmp_path / "out").glob("summary_*.json"))

    assert _cli(env, tmp_path, "new", "my_case").returncode == 0
    assert _cli(env, tmp_path, "check", "my_case").returncode == 0
    r = _cli(env, tmp_path, "check", "my_case", "--json")
    assert r.returncode == 0 and isinstance(json.loads(r.stdout), list)

    r = _cli(env, tmp_path, "run", "my_case", "out2", "--hours", "0", "23")
    assert r.returncode == 0, r.stderr
    assert list((tmp_path / "out2").glob("summary_*.json"))

    r = _cli(env, tmp_path, "export-results", "out")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "out" / "results.xlsx").exists()

    r = _cli(env, tmp_path, "compare", "out", "out2", "--csv", "diff.csv")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "diff.csv").exists()

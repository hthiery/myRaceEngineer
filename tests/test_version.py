"""Version aus dem letzten Git-Tag."""

import subprocess

import pytest

from myraceengineer.version import UNKNOWN, from_describe, from_git, from_package, short


@pytest.mark.parametrize("text, expected", [
    ("0.1.0-0-ga7e002b", "0.1.0"), ("v1.2.3-0-ga7e002b\n", "1.2.3"),
    ("0.1.0-3-ga7e002b", "0.1.1-dev.3+a7e002b"), ("0.1.0-0-ga7e002b-dirty", "0.1.1-dev.0+a7e002b.dirty"),
    ("unsinn", None)])
def test_describe(text, expected):
    assert from_describe(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("0.1.0", "0.1.0"), ("0.1.1.dev3+ga7e002b", "0.1.1-dev.3+a7e002b"),
    ("0.1.1.dev0+ga7e002b.d20261223", "0.1.1-dev.0+a7e002b.dirty"), ("0.1.1.dev3", "0.1.1-dev.3")])
def test_package(text, expected):
    assert from_package(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("0.3.0", "0.3.0"), ("0.3.1-dev.3+a7e002b", "0.3.1-dev"), ("0.3.1-dev.0+a7e002b.dirty", "0.3.1-dev"),
    ("0.3.1-dev.3", "0.3.1-dev"), (UNKNOWN, UNKNOWN)])
def test_short(text, expected):
    assert short(text) == expected


def test_git(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                        "-c", "tag.gpgsign=false", *args], cwd=tmp_path, check=True, capture_output=True)

    assert from_git(tmp_path) is None
    (tmp_path / "pyproject.toml").write_text("a")
    git("init")
    git("add", ".")
    git("commit", "-m", "1")
    assert from_git(tmp_path) is None  # noch kein Tag
    git("tag", "0.2.0")
    git("tag", "andere-marke")
    assert from_git(tmp_path) == "0.2.0"
    git("commit", "--allow-empty", "-m", "2")
    assert from_git(tmp_path).startswith("0.2.1-dev.1+")
    (tmp_path / "pyproject.toml").write_text("b")
    assert from_git(tmp_path).endswith(".dirty")

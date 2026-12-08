"""The version check of CI and of the Release workflow."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from tests.scripts import load_script

check_version = load_script("check_version")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _set_version(repo: Path, version: str, *, change: bool = False) -> None:
    """Commit the manifest with ``version``, and a changed module if asked."""
    integration = repo / check_version.INTEGRATION
    integration.mkdir(parents=True, exist_ok=True)
    (integration / "manifest.json").write_text(json.dumps({"version": version}))
    if change:
        module = integration / "module.py"
        module.write_text(module.read_text() + "# changed\n" if module.exists() else "")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"chore: {version}")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with release 0.6.1 tagged."""
    _git(tmp_path, "init", "-q")
    _set_version(tmp_path, "0.6.1", change=True)
    _git(tmp_path, "tag", "0.6.1")
    monkeypatch.setattr(check_version, "ROOT", tmp_path)
    return tmp_path


def _run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr("sys.argv", ["check_version.py", *args])
    code: int = check_version.main()
    return code


@pytest.mark.parametrize(
    ("version", "code"), [("0.6.2", 0), ("0.6.1", 1), ("0.6.0", 1)]
)
def test_release(
    repo: Path, monkeypatch: pytest.MonkeyPatch, version: str, code: int
) -> None:
    """Before a release, the version has to be above the latest one."""
    _set_version(repo, version)

    assert _run(monkeypatch, "--release") == code


@pytest.mark.parametrize(
    ("version", "change", "code"),
    [
        ("0.6.1", False, 0),  # nothing changed since the release
        ("0.6.1", True, 1),  # changed, but not raised
        ("0.7.0", True, 0),
        ("0.6.0", False, 1),  # never below the release
    ],
)
def test_pull_request(
    repo: Path, monkeypatch: pytest.MonkeyPatch, version: str, change: bool, code: int
) -> None:
    _set_version(repo, version, change=change)

    assert _run(monkeypatch) == code


@pytest.mark.parametrize(("tag", "code"), [("0.6.1", 0), ("0.6.2", 1)])
def test_pushed_tag(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tag: str, code: int
) -> None:
    assert _run(monkeypatch, "--tag", tag) == code

"""The commit message check of CI and pre-commit."""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from tests.scripts import load_script

check_commits = load_script("check_commits")


@pytest.mark.parametrize(
    "subject",
    [
        "fix: keep the session through a fault",
        "feat(config-flow)!: drop an option",
        "ci: bump the actions group with 3 updates",
        "docs: name `pv_mode` in the example",
    ],
)
def test_accepted(subject: str) -> None:
    assert check_commits._problem(subject) is None


@pytest.mark.parametrize(
    "subject",
    [
        "Fix: the type in capitals",
        "fix: Summary in capitals",
        "fix: a full stop.",
        "fix:no space",
        "chore bump",
        "feature: not a type",
        "fix(Config): a scope in capitals",
        "fix: ",
    ],
)
def test_refused(subject: str) -> None:
    assert check_commits._problem(subject) is not None


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("fix: a good subject\n\nA body.\n", 0),
        ("Fix: a bad subject\n", 1),
        ("Merge branch 'main' into feature\n", 0),
        ("fixup! fix: a good subject\n", 0),
        ("", 1),
    ],
)
def test_message_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str, code: int
) -> None:
    """The commit-msg hook: merges and fixups pass, anything else is checked."""
    path = tmp_path / "COMMIT_EDITMSG"
    path.write_text(message)
    monkeypatch.setattr("sys.argv", ["check_commits.py", "--message", str(path)])

    assert check_commits.main() == code


def _commit(
    repo: Path, subject: str, author: str = "Timo F <timo@example.com>"
) -> None:
    git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com"]
    subprocess.run(
        [*git, "commit", "-q", "--allow-empty", "-m", subject, "--author", author],
        cwd=repo,
        check=True,
    )


def test_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pull request's commits: Dependabot's are not checked, a person's are."""
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    _commit(tmp_path, "chore: the base")
    _commit(tmp_path, "fix: a good subject")
    _commit(tmp_path, "ci: Bump the actions", "dependabot[bot] <bot@example.com>")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["check_commits.py", "HEAD~2", "HEAD"])
    assert check_commits.main() == 0

    _commit(tmp_path, "Fixed things.")
    monkeypatch.setattr("sys.argv", ["check_commits.py", "HEAD~3", "HEAD"])
    assert check_commits.main() == 1
    assert "'Fixed things.'" in capsys.readouterr().out

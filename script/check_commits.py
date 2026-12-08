"""Check that commit subjects follow Conventional Commits, as AGENTS.md asks.

``type(scope): summary`` with one of the types below, an optional ``!`` for a
breaking change, and a summary that does not start with a capital letter or
end with a full stop. Merge commits and Dependabot's are not checked.

Usage:
    python script/check_commits.py BASE HEAD   # the commits in BASE..HEAD
    python script/check_commits.py --message FILE   # a message, as a git hook
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys

TYPES = ("feat", "fix", "refactor", "perf", "test", "docs", "build", "ci", "chore")
SUBJECT = re.compile(
    rf"^(?:{'|'.join(TYPES)})(?:\([a-z0-9-]+\))?!?: (?![A-Z\s]).*(?<![.\s])$"
)
SKIPPED_AUTHORS = ("dependabot[bot]",)


def _problem(subject: str) -> str | None:
    """What is wrong with a subject, or None."""
    if SUBJECT.match(subject):
        return None
    return f"not type(scope): summary, lower case, no full stop: {subject!r}"


def _commits(base: str, head: str) -> list[tuple[str, str, str]]:
    """Hash, author and subject of every commit in base..head but merges."""
    log = subprocess.run(
        ["git", "log", "--no-merges", "--format=%h%x00%an%x00%s", f"{base}..{head}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [
        (sha, author, subject)
        for sha, author, subject in (line.split("\0") for line in log.splitlines())
    ]


def main() -> int:
    """Print every subject that does not follow the convention; the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("range", nargs="*", metavar="BASE HEAD")
    parser.add_argument("--message", type=Path, help="a commit message file")
    args = parser.parse_args()

    if args.message is not None:
        lines = args.message.read_text().splitlines()
        subject = lines[0] if lines else ""
        if subject.startswith(("Merge ", "fixup! ", "squash! ")):
            return 0
        problem = _problem(subject)
        if problem:
            print(problem)
        return 1 if problem else 0

    if len(args.range) != 2:
        parser.error("give BASE and HEAD, or --message FILE")
    problems = [
        f"{sha}: {problem}"
        for sha, author, subject in _commits(*args.range)
        if author not in SKIPPED_AUTHORS and (problem := _problem(subject))
    ]
    for problem in problems:
        print(problem)
    if not problems:
        print("Commit messages follow Conventional Commits")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

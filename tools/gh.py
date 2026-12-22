"""Read from GitHub through the GitHub CLI (gh).

Nothing here writes to GitHub. Every call is a GET.
"""
from __future__ import annotations

import json
import subprocess


class GitHubError(RuntimeError):
    """GitHub, or the GitHub CLI, did not answer."""


def api(path: str) -> object:
    """One GET request. `path` is a REST path such as repos/OWNER/NAME/pulls/3."""
    try:
        done = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False)
    except OSError as exc:
        raise GitHubError(f"the GitHub CLI (gh) could not be started: {exc}") from exc
    if done.returncode != 0:
        raise GitHubError(f"gh api {path} failed: {done.stderr.strip()[:300]}")
    try:
        return json.loads(done.stdout)
    except ValueError as exc:
        raise GitHubError(f"gh api {path} did not return JSON") from exc


def pages(path: str, key: str | None = None) -> list:
    """Every page of a list. `key` names the list inside an answer that is a mapping."""
    separator = "&" if "?" in path else "?"
    items: list = []
    page = 1
    while True:
        data = api(f"{path}{separator}per_page=100&page={page}")
        chunk = data[key] if key else data
        if not isinstance(chunk, list):
            raise GitHubError(f"gh api {path} did not return a list")
        items.extend(chunk)
        if len(chunk) < 100:
            return items
        page += 1


class Repo:
    """What the ledger and the Scope check read from one repository."""

    def __init__(self, name: str):
        self.name = name
        self._cache: dict[str, object] = {}

    def _get(self, path: str) -> object:
        if path not in self._cache:
            self._cache[path] = api(f"repos/{self.name}/{path}")
        return self._cache[path]

    def _list(self, path: str, key: str | None = None) -> list:
        if path not in self._cache:
            self._cache[path] = pages(f"repos/{self.name}/{path}", key)
        return self._cache[path]  # type: ignore[return-value]

    def issue(self, number: int) -> dict:
        return self._get(f"issues/{number}")  # type: ignore[return-value]

    def pull(self, number: int) -> dict:
        return self._get(f"pulls/{number}")  # type: ignore[return-value]

    def pull_again(self, number: int) -> dict:
        """One pull request, read afresh. GitHub works out whether a branch can merge only after it is first asked."""
        self._cache.pop(f"pulls/{number}", None)
        return self.pull(number)

    def pull_commits(self, number: int) -> list[str]:
        return [c["sha"] for c in self._list(f"pulls/{number}/commits")]

    def pull_commit_names(self, number: int) -> list[str]:
        """The author's name on each commit of a pull request, oldest first."""
        names = [((c.get("commit") or {}).get("author") or {}).get("name") for c in self._list(f"pulls/{number}/commits")]
        return [name for name in names if name]

    def pull_files(self, number: int) -> list[dict]:
        return self._list(f"pulls/{number}/files")

    def check_runs(self, sha: str) -> list[dict]:
        return self._list(f"commits/{sha}/check-runs", key="check_runs")

    def workflow_runs(self, sha: str) -> list[dict]:
        """Every workflow run that GitHub Actions started for one commit. `sha` is the whole commit ID."""
        return self._list(f"actions/runs?head_sha={sha}", key="workflow_runs")

    def issue_comments(self, number: int) -> list[dict]:
        """The comments on one issue or pull request, oldest first."""
        return self._list(f"issues/{number}/comments")

    def comments(self) -> list[dict]:
        """Every comment on every issue and pull request, oldest first."""
        return self._list("issues/comments?sort=created&direction=asc")

    def closed_pulls(self) -> list[dict]:
        return self._list("pulls?state=closed&sort=created&direction=asc")

    def open_issues(self) -> list[dict]:
        """Every open issue, oldest first. GitHub lists open pull requests among them."""
        return self._list("issues?state=open&sort=created&direction=asc")

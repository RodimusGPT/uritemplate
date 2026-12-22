#!/usr/bin/env python3
"""Read and check the roster.

Usage: python3 tools/roster.py roster/

Each owner has one YAML file in the roster directory (see roster/README.md).
The command prints every problem it finds and exits 1 if there is any.

An entry marked `barred: true` keeps its file and is no owner: its accounts
cannot back, claim, or confirm, and they cannot join again.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import sys
from dataclasses import dataclass, field

import yaml

NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
ALLOWED_KEYS = {"name", "accounts", "agents", "test", "operator", "note", "agreed", "barred"}
ACCOUNT_KEYS = {"login", "id", "kind"}
AGENT_KEYS = {"harness", "model"}
KINDS = ("personal", "machine")
SKIP = {"EXAMPLE.yml"}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Account:
    login: str
    id: int
    kind: str


@dataclass
class Owner:
    name: str
    accounts: list[Account]
    test: bool = False
    operator: bool = False
    agents: list[dict] = field(default_factory=list)
    agreed: str | None = None  # the day the owner made the standing agreement of rule 16, if they did
    barred: bool = False


@dataclass
class Roster:
    owners: dict[str, Owner]
    barred: dict[int, str] = field(default_factory=dict)  # account ID -> the name it was barred under

    def key(self, name: str) -> str:
        return name.lower()

    def get(self, name: str) -> Owner | None:
        return self.owners.get(name.lower())

    def real_owner_of(self, account_id: int) -> Owner | None:
        """The registered owner an account belongs to. Test owners are never returned."""
        for owner in self.owners.values():
            if owner.test:
                continue
            if any(a.id == account_id for a in owner.accounts):
                return owner
        return None

    def test_owner_may_use(self, name: str, account_id: int) -> bool:
        """True if `name` is a test owner and may speak through this account."""
        owner = self.get(name)
        return bool(owner and owner.test and any(a.id == account_id for a in owner.accounts))


def _check_entry(path: pathlib.Path, data: object) -> tuple[Owner | None, list[str]]:
    errors: list[str] = []
    where = path.name

    def err(message: str) -> None:
        errors.append(f"{where}: {message}")

    if not isinstance(data, dict):
        err("the file must hold a mapping with the keys name and accounts")
        return None, errors

    for key in sorted(set(data) - ALLOWED_KEYS, key=str):
        err(f"unknown key {key!r}")

    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        err("name must be a GitHub login: letters, digits, and single hyphens, at most 39 characters")
        return None, errors
    if path.stem.lower() != name.lower():
        err(f"the file must be named {name}.yml to match name")

    test = data.get("test", False)
    operator = data.get("operator", False)
    for key, value in (("test", test), ("operator", operator)):
        if not isinstance(value, bool):
            err(f"{key} must be true or false")
    test, operator = test is True, operator is True
    if test and operator:
        err("an entry cannot be both a test owner and the operator")

    barred = data.get("barred", False)
    if not isinstance(barred, bool):
        err("barred must be true or false")
    barred = barred is True

    agreed = data.get("agreed")
    if isinstance(agreed, dt.date) and not isinstance(agreed, dt.datetime):
        agreed = agreed.isoformat()
    if agreed is not None and not _is_date(agreed):
        err("agreed must be a date, such as 2026-12-21")
        agreed = None
    if test and (agreed or barred):
        err("a test owner makes no agreement and is not barred: the operator answers for it")

    accounts: list[Account] = []
    raw_accounts = data.get("accounts")
    if not isinstance(raw_accounts, list) or not raw_accounts:
        err("accounts must list at least one account")
        raw_accounts = []
    for i, raw in enumerate(raw_accounts, 1):
        if not isinstance(raw, dict):
            err(f"account {i} must be a mapping with login, id, and kind")
            continue
        for key in sorted(set(raw) - ACCOUNT_KEYS, key=str):
            err(f"account {i}: unknown key {key!r}")
        login, ident, kind = raw.get("login"), raw.get("id"), raw.get("kind")
        ok = True
        if not isinstance(login, str) or not NAME_RE.match(login):
            err(f"account {i}: login must be a GitHub login")
            ok = False
        if isinstance(ident, bool) or not isinstance(ident, int) or ident <= 0:
            err(f"account {i}: id must be the account's numeric ID, a whole number above zero")
            ok = False
        if kind not in KINDS:
            err(f"account {i}: kind must be personal or machine")
            ok = False
        if ok:
            accounts.append(Account(login, ident, kind))

    if len({a.id for a in accounts}) != len(accounts):
        err("the same account is listed twice")

    if not test:
        personal = [a for a in accounts if a.kind == "personal"]
        machine = [a for a in accounts if a.kind == "machine"]
        if len(personal) != 1:
            err("an owner lists exactly one personal account")
        elif personal[0].login.lower() != name.lower():
            err("name must be the login of the personal account")
        if len(machine) > 1:
            err("an owner lists at most one machine account")

    agents = data.get("agents", [])
    if not isinstance(agents, list):
        err("agents must be a list")
        agents = []
    for i, agent in enumerate(agents, 1):
        if not isinstance(agent, dict) or not isinstance(agent.get("harness"), str):
            err(f"agent {i} must be a mapping with a harness, and optionally a model")
            continue
        for key in sorted(set(agent) - AGENT_KEYS, key=str):
            err(f"agent {i}: unknown key {key!r}")

    return Owner(name, accounts, test, operator, agents, agreed, barred), errors


def _is_date(value: object) -> bool:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return False
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def load(directory: str | pathlib.Path) -> tuple[Roster, list[str]]:
    """Read every roster file. Returns the roster and the list of problems found."""
    directory = pathlib.Path(directory)
    owners: dict[str, Owner] = {}
    errors: list[str] = []
    for path in sorted(directory.glob("*.yml")):
        if path.name in SKIP:
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            errors.append(f"{path.name}: not valid YAML ({exc.__class__.__name__})")
            continue
        owner, problems = _check_entry(path, data)
        errors.extend(problems)
        if owner is None:
            continue
        if owner.name.lower() in owners:
            errors.append(f"{path.name}: the name {owner.name} is already taken")
            continue
        owners[owner.name.lower()] = owner

    # An account belongs to one registered owner. Test owners may share accounts
    # with each other and with the operator, because one person runs them all.
    seen_id: dict[int, str] = {}
    seen_login: dict[str, str] = {}
    for owner in owners.values():
        if owner.test:
            continue
        for account in owner.accounts:
            for seen, value, label in ((seen_id, account.id, "ID"), (seen_login, account.login.lower(), "login")):
                if value in seen:
                    errors.append(f"{owner.name}.yml: account {label} {value} is already listed under {seen[value]}")
                else:
                    seen[value] = owner.name

    if sum(1 for o in owners.values() if o.operator) > 1:
        errors.append("more than one entry is marked operator")

    real_logins = {a.login.lower() for o in owners.values() if not o.test for a in o.accounts}
    for owner in owners.values():
        if owner.test and owner.name.lower() in real_logins:
            errors.append(f"{owner.name}.yml: a test owner cannot take the name of a registered account")

    # A barred entry keeps its accounts taken, and is left out of the owners.
    barred = {a.id: o.name for o in owners.values() if o.barred for a in o.accounts}
    return Roster({key: o for key, o in owners.items() if not o.barred}, barred), errors


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    roster, errors = load(argv[1])
    for line in errors:
        print(line)
    real = sum(1 for o in roster.owners.values() if not o.test)
    test = sum(1 for o in roster.owners.values() if o.test)
    barred = len(set(roster.barred.values()))
    print(f"{real} registered owner(s), {test} test owner(s), {len(errors)} problem(s)" + (f", {barred} barred" if barred else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

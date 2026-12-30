"""Every payee has a name (docs/phases/phase-10.md §7.55 3, D660). Pure: no I/O, nothing
stored. Outside rules/health/ and rules/plan/, so services.health.rule_version() does not change
with it.

- **Where a name lives**: per joined payee group of D652 (rules.recurring.series
  `payee_group_list`), stored under the group's key (`payee_name.key`). A stored key names the
  group it is a member of (one of its texts' payee keys, or its key), so a group whose key
  changes with a new text keeps its name; a key no group holds any more names nothing.
- **Which name counts**: the newest person row of the group, else the newest AI row (a
  person's name always beats a newer AI suggestion); none, and the screens show the series
  label or the payee as before.
- **Asking again** (D670, 14 Dec 2026): `unnamed(ai_too=True)` adds the groups whose name in
  force is the AI's, so a changed name prompt can name them again; a person's name never.
- **One name, one row**: two rows whose names (else labels) are equal with case ignored are
  shown as one (`same_name`); figures are never changed by a name.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from hausbuch.schemas.health import NameSource

from .series import PayeeGroup, payee_key


@dataclass(frozen=True)
class NameRow:
    """One stored answer (payee_name): its key, name, source and when it was set."""

    key: str
    name: str
    source: NameSource
    set_at: datetime


@dataclass(frozen=True)
class Named:
    """The name that counts for a payee group, with its source and the group's key."""

    name: str
    source: NameSource
    group_key: str


class Names:
    """The names in force, by any payee key of a group (see the module)."""

    def __init__(self, groups: Sequence[PayeeGroup], rows: Iterable[NameRow]) -> None:
        self._group_of: dict[str, PayeeGroup] = {}
        for group in groups:
            for key in group.members | {group.key}:
                self._group_of.setdefault(key, group)
        best: dict[str, NameRow] = {}
        for row in rows:
            group = self._group_of.get(row.key)
            if group is None:
                continue
            held = best.get(group.key)
            if held is None or _rank(row) > _rank(held):
                best[group.key] = row
        self._named: Mapping[str, Named] = {
            k: Named(name=r.name, source=r.source, group_key=k) for k, r in best.items()
        }

    def __bool__(self) -> bool:
        """True when at least one payee group has a name in force."""
        return bool(self._named)

    def group(self, key: str | None) -> PayeeGroup | None:
        """The group a payee key (a series' key, a text's) is a member of."""
        return None if key is None else self._group_of.get(key)

    def of_key(self, key: str | None) -> Named | None:
        """The name in force for the group a payee key belongs to, None without one."""
        group = self.group(key)
        return None if group is None else self._named.get(group.key)

    def of_text(self, payee: str | None, purpose: str | None) -> Named | None:
        """The name in force for a payment's text (its payee and purpose)."""
        return self.of_key(payee_key(payee, purpose))

    def unnamed(self, *, ai_too: bool = False) -> list[PayeeGroup]:
        """The groups without a name in force, in the groups' order; with `ai_too` also those
        whose name in force is the AI's (to ask again, D670), never one a person set or
        confirmed."""
        seen: set[str] = set()
        out = []
        for group in self._group_of.values():
            if group.key in seen:
                continue
            seen.add(group.key)
            named = self._named.get(group.key)
            if named is None or (ai_too and named.source is NameSource.AI):
                out.append(group)
        return out


def _rank(row: NameRow) -> tuple[int, datetime]:
    return (1 if row.source is NameSource.PERSON else 0, row.set_at)


def same_name(name: str) -> str:
    """What two rows are compared on to be shown as one: the name with case ignored and its
    outer spaces dropped."""
    return name.strip().casefold()


__all__ = ["NameRow", "Named", "Names", "same_name"]

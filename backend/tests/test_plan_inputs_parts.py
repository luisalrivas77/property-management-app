"""Phase 10 §7.23 (a) (D350), without a database: the kept parts' store bounds a kind of part,
keeps one entry per workspace, data version and UTC day, in which the parts of several days
and the shared reads (no day of their own) live side by side, and never serves another
version's."""

from datetime import date
from uuid import uuid4

import pytest

from hausbuch.services import plan_inputs
from hausbuch.services.plan_inputs import MAX_PARTS, STORE, Stamp

WS = uuid4()
UTC_DAY = date(2027, 4, 10)


@pytest.fixture(autouse=True)
def _empty():
    plan_inputs.clear()
    yield
    plan_inputs.clear()


def _stamp(version: int = 7, today: date | None = date(2027, 4, 10)) -> Stamp:
    return Stamp(WS, version, today, UTC_DAY)


def test_a_kind_of_part_keeps_at_most_max_parts_the_least_recently_kept_dropped_first():
    stamp = _stamp()
    for n in range(MAX_PARTS + 8):
        STORE.put(stamp, ("net_worth_on", n), n)
    STORE.put(stamp, ("other",), "kept")
    kept = [n for n in range(MAX_PARTS + 8) if STORE.get(stamp, ("net_worth_on", n))[0]]
    assert kept == list(range(8, MAX_PARTS + 8))
    assert STORE.get(stamp, ("other",)) == (True, "kept")
    STORE.put(stamp, ("net_worth_on", 9), "again")  # kept anew: now the newest
    STORE.put(stamp, ("net_worth_on", 100), 100)
    assert STORE.get(stamp, ("net_worth_on", 9)) == (True, "again")
    assert not STORE.get(stamp, ("net_worth_on", 8))[0]  # the oldest went
    assert STORE.get(stamp, ("net_worth_on", 10))[0]


def test_the_reads_of_two_days_and_the_shared_reads_live_in_one_entry():
    """A part kept for a day is that day's; a shared read's has no day; a part of one day
    never replaces another day's or the shared reads' (one entry per version and UTC day)."""
    first, second, shared = _stamp(), _stamp(today=date(2027, 4, 11)), _stamp(today=None)
    STORE.put(first, ("months", ("2027-03",)), "plan, 10 April")
    STORE.put(shared, ("idle_cards",), "cards")
    STORE.put(second, ("months", ("2027-03",)), "plan, 11 April")
    assert len(STORE) == 1
    assert STORE.get(first, ("months", ("2027-03",))) == (True, "plan, 10 April")
    assert STORE.get(second, ("months", ("2027-03",))) == (True, "plan, 11 April")
    assert STORE.get(shared, ("idle_cards",)) == (True, "cards")
    assert not STORE.get(shared, ("months", ("2027-03",)))[0]  # a day's part is that day's
    assert not STORE.get(first, ("idle_cards",))[0]


def test_another_utc_day_starts_afresh():
    STORE.put(_stamp(today=None), ("idle_cards",), "cards")
    later = Stamp(WS, 7, None, date(2027, 4, 11))
    assert not STORE.get(later, ("idle_cards",))[0]
    STORE.put(later, ("idle_cards",), "next day")
    assert not STORE.get(_stamp(today=None), ("idle_cards",))[0]


def test_a_shared_reads_stamp_never_reads_another_version():
    STORE.put(_stamp(version=7), ("idle_cards",), "old")
    assert not STORE.get(_stamp(version=8, today=None), ("idle_cards",))[0]
    STORE.put(_stamp(version=8, today=None), ("idle_cards",), "new")
    # §7.23 (f): a part carries its own version, so a newer one no longer drops the entry; a
    # stamp of version 7 (a transaction begun before the commit) still reads only 7's part
    assert STORE.get(_stamp(version=7), ("idle_cards",)) == (True, "old")
    assert STORE.get(_stamp(version=7, today=None), ("idle_cards",)) == (False, None)
    assert STORE.get(_stamp(version=8, today=None), ("idle_cards",)) == (True, "new")
    assert STORE.get(_stamp(version=8), ("idle_cards",)) == (False, None)


@pytest.mark.parametrize(
    "seed",
    [
        lambda i: i.once("three", lambda: (1, 2, 3)),
        lambda i: i.once("two", lambda: ("x", "y")),
        lambda i: i.computed("household_goal", "arg", lambda: _Answer(1, 2, 3)),
    ],
    ids=["once 3-tuple", "once 2-tuple", "computed"],
)
def test_a_part_taking_another_parts_value_skips_the_calls_other_values(monkeypatch, seed):
    """§7.23 (f) read_tables.USES: a part that takes another part's value looks among the
    call's parts only; a value kept by `once` or `computed` in the same call is not a part
    (a 3-tuple or a model made the lookup raise)."""
    monkeypatch.setattr(STORE, "enabled", False)  # no stamp: no SQL, the USES lookup still runs
    monkeypatch.setattr(plan_inputs, "RECORD", False)
    inputs = plan_inputs.PlanInputs(None, None)
    seed(inputs)
    inputs.part(("run", "2027-03-31"), lambda c: None)
    got = inputs.part(("reserve_balances", ("run", "2027-03-31")), lambda c: ["rows"])
    assert got == ["rows"]


class _Answer:
    def __init__(self, *values: int) -> None:
        self.values = values

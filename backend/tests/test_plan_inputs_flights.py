"""Phase 10 §7.22 (a) 2, D348: `PlanInputs`' parts and computed answers, read once at a time per
key (services.plan_inputs `_shared`, `FLIGHTS`). Threads stand in for the API's worker
threads; `look` and `make` stand in for the store and the read."""

import threading
import time

import pytest

from hausbuch.services import plan_inputs as PI


class Kept:
    """A key's kept value: `make` keeps it unless told not to."""

    def __init__(self) -> None:
        self.value = None
        self.makes = 0
        self.lock = threading.Lock()

    def look(self):
        return (self.value is not None, self.value)

    def maker(self, value, *, keep=True, release=None, fail=False):
        def make():
            with self.lock:
                self.makes += 1
            if release is not None:
                assert release.wait(10)
            if fail:
                raise RuntimeError("the read failed")
            if keep:
                self.value = value
            return value

        return make


def _run(results, name, fn):
    def target():
        try:
            results[name] = fn()
        except RuntimeError as exc:
            results[name] = exc

    thread = threading.Thread(target=target)
    thread.start()
    return thread


@pytest.fixture(autouse=True)
def _empty():
    yield
    assert len(PI.FLIGHTS) == 0  # every flight ended


def test_a_second_call_waits_for_the_first_and_takes_what_it_kept():
    kept, release, results = Kept(), threading.Event(), {}
    first = _run(
        results, "first", lambda: PI._shared("k", kept.look, kept.maker(1, release=release))
    )
    time.sleep(0.1)
    second = _run(results, "second", lambda: PI._shared("k", kept.look, kept.maker(2)))
    time.sleep(0.2)
    release.set()
    first.join(5)
    second.join(5)
    assert results == {"first": 1, "second": 1}
    assert kept.makes == 1


@pytest.mark.parametrize("fail", [True, False])
def test_when_the_first_keeps_nothing_the_waiter_reads_its_own(fail):
    """The first raises, or its version moved so it kept nothing: the waiter reads its own."""
    kept, release, results = Kept(), threading.Event(), {}
    make = kept.maker(1, release=release, fail=fail, keep=False)
    first = _run(results, "first", lambda: PI._shared("k", kept.look, make))
    time.sleep(0.1)
    second = _run(results, "second", lambda: PI._shared("k", kept.look, kept.maker(2)))
    time.sleep(0.2)
    assert "second" not in results  # it waits
    release.set()
    first.join(5)
    second.join(5)
    assert results["second"] == 2
    assert isinstance(results["first"], RuntimeError) if fail else results["first"] == 1
    assert kept.makes == 2


def test_a_call_leading_one_key_never_waits_for_another():
    """Thread B leads `k2` and is held; thread A leads `k1` and needs `k2`: A reads `k2` itself
    and ends while B still holds, so no wait can close a circle."""
    one, two, hold, results = Kept(), Kept(), threading.Event(), {}
    b = _run(results, "b", lambda: PI._shared("k2", two.look, two.maker("b", release=hold)))
    time.sleep(0.1)

    def a():
        return PI._shared("k1", one.look, lambda: PI._shared("k2", two.look, two.maker("a")))

    thread_a = _run(results, "a", a)
    thread_a.join(5)
    assert results["a"] == "a" and "b" not in results
    hold.set()
    b.join(5)
    assert two.makes == 2


def test_a_waiter_gives_up_after_the_wait(monkeypatch):
    monkeypatch.setattr(PI, "WAIT_SECONDS", 0.2)
    kept, release, results = Kept(), threading.Event(), {}
    make = kept.maker(1, release=release, keep=False)
    first = _run(results, "first", lambda: PI._shared("k", kept.look, make))
    time.sleep(0.1)
    second = _run(results, "second", lambda: PI._shared("k", kept.look, kept.maker(2)))
    second.join(5)
    assert results["second"] == 2 and "first" not in results
    release.set()
    first.join(5)


def test_without_a_flight_nothing_waits_or_leads():
    kept, release, results = Kept(), threading.Event(), {}
    first = _run(
        results, "first", lambda: PI._shared(None, kept.look, kept.maker(1, release=release))
    )
    time.sleep(0.1)
    assert len(PI.FLIGHTS) == 0
    assert PI._shared(None, kept.look, kept.maker(2)) == 2
    release.set()
    first.join(5)
    assert kept.makes == 2

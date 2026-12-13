"""The committed reference data of route 3 (phase 10 §7.11 (c) 3, „Route 3 as decided for the
build“ points 7, 8): rules/goal/history.yaml loads, its rates are contiguous, each coin has a
history, and it sits outside the folders rule_version() hashes. No real figure is asserted
beyond the shape: the values are the published files' and change only by regenerating."""

from decimal import Decimal

from hausbuch.rules.goal import series
from hausbuch.rules.goal.history import EUR_PEGGED, FUNDS, USD_PEGGED
from hausbuch.services.health import rule_version

# moved by §7.11 (h)'s `walk(draw_invested=...)` on 26 Nov 2026 (was 5f75a985...) and by
# §7.11 (j)'s `Walk.invested` on 27 Nov 2026 (D312, was 95bb50be...); the committed reference
# data still does not move it
# Moved 3 Dec 2026 by rules/health/figures' reserve skipping an idle card's „Stand prüfen“
# (a to-do only, no stored figure; was 749708fe...).
# Moved 3 Dec 2026 by §7.15 (b) (D321: `MonthBasis.planned_spending`, a saved fixed budget's
# total read from its first month; without a saved budget every walk is as before, so no
# stored figure moves; was 4d93304a...).
# Moved 4 Dec 2026 by §7.14 Ziel's panels 12 and 15 (`Walk.parts`, the last walked month's net
# worth in parts; additive output, every figure of the walk unchanged, so no stored figure
# moves; was 2be79766...).
# Moved 5 Dec 2026 by §7.18 (m) (rules/plan: the rate stretches count a saved budget's total
# from its first month, `MonthBasis.planned`; read on request, so no stored figure moves;
# rules/goal is not hashed; was 391f44a7...).
# Moved 5 Dec 2026 by §7.17 (f), Q-O202 (rules/plan: an expense paid from the investments
# leaves the funds and crypto, not the month's free cash; no stored row could hold it before,
# the API refused it, so no stored figure moves; was 6c6921f3...).
# Moved 5 Dec 2026 by §7.18 (f) 1, D334 (rules/health/one_offs.py: one-off decided per payment
# by code, the one-off codes no longer counting, the size rule on months of history only). No
# stored month is rewritten (D242, Q-O206): `health-check` lists the months that now read
# differently (was 518363fc...).
# Moved again 5 Dec 2026 by §7.18 (n) 2, 3 (rules/health/one_offs.py after Luis's test: the
# categories that recur by nature, RECURRING_CODES, never one-off by the AI or the size, and the
# AI's one-off only from AI_ONE_OFF_MIN = 150 €). No stored month is rewritten (D242, Q-O206)
# (was 1589c2b3...).
# Moved a third time 5 Dec 2026 by §7.18 (n) 2 (Luis's follow-up: travel, hh_travel,
# hh_flights and hh_lodging, joins RECURRING_CODES). No stored month is rewritten (D242,
# Q-O206) (was 8eb68018...).
# Moved a fourth time 5 Dec 2026 by §7.18 (n) 2 (Q-O209 (a), Luis: the car's workshop,
# hh_car_service, joins RECURRING_CODES). No stored month is rewritten (D242, Q-O206)
# (was 6257ac18...). 33a320db after renumbering Q-O207/208 to 209/210 in a comment (5 Dec 2026).
# Moved 5 Dec 2026 by §7.19 (c), D339 („Notfallmodus“, Luis's answer to Q-O208): a walk month
# whose income does not cover the budget and the plans pauses the plans, then the wants
# (rules/plan/projection.py EMERGENCY_ORDER); a walk without such a month is unchanged. No stored
# figure moves: the walk is computed on read (was 33a320db...). 5 Dec 2026, D343 (Luis: „Go
# with A“): the reserve paths run the same rule through projection.month_money; computed on
# read too (was fd7c0172...).
# Moved 5 Dec 2026 by §7.23 (c), (e) (D352, D354): rules.matching.payee is cached (pure) and
# the walk's stretch is computed from running sums, the same fractions; no answer changes,
# the perf digest is identical (was 030ee3cb...).
# Moved 6 Dec 2026 by §7.25 (D363–D366): the money above the reserve target invested over
# months, the planned events' set-aside row and the target's rises in the walk, the paths'
# set-asides and rules/plan/benefits.yaml; computed on read, no stored figure moves
# (was 5722231c...).
# Moved 7 Dec 2026 by §7.31 (b) (D410): `projection.walk_at`, one month of a walk for the goal's
# searches, and the walk's per-month conversions done once; exact fractions, so every walk is
# the same (the perf digest and 140 live walks replayed are identical); computed on read, no
# stored figure moves (was 6e2af54a...).
# Moved 13 Dec 2026 by §7.55 (D658): rules/plan/spending's change of the retired
# hh_subscriptions still covers the codes it stood for, and it is offered no more (was 3315d248...,
# then baa8ee38...).
# Moved again 13 Dec 2026 by the review of 6b (decision A): a pair D658 newly put in one group
# is refused on save only, and the memberships left hh_subscriptions' codes. Computed on read;
# what moves: a stored change of Streaming, „Software & KI“ or Freizeit's fallback covers its
# new group, a stored hh_subscriptions change no longer the memberships, and a saved budget
# without a Freizeit line counts the memberships there (no live row: every stored spending
# change is on hh_housing, and the saved budget holds a Freizeit line, 13 Dec 2026).
WALK_RULE_VERSION = "72a6f774aa64cc887b733142ac25780d0730b35288db418b1eaecaa55df9675c"


def test_rates_are_contiguous_from_1990():
    fx = series.fx()
    assert sorted(fx) == list(range(1990, max(fx) + 1))
    assert all(rate > 0 for rate in fx.values())
    rates = series.committed()["fx"]
    assert min(int(y) for y in rates["ecb_usd_per_eur"]["values"]) == 1999
    assert sorted(int(y) for y in rates["bbk_dem_per_usd"]["values"]) == list(range(1990, 1999))


def test_every_coin_has_a_history_and_bitcoin_starts_2014():
    coins = series.coin_series()
    for sym, s in coins.items():
        assert len(s.returns) >= 1, sym
        assert s.key == sym
        assert s.attribution and s.licence and s.url
    assert min(coins["BTC"].returns) == 2014
    for absent in ("SOL", "AVAX", "POL", "MATIC"):
        assert absent not in coins


def test_stablecoins_follow_their_currency():
    coins = series.coin_series()
    for sym in EUR_PEGGED:
        assert set(coins[sym].returns.values()) == {0}
    for sym in USD_PEGGED:
        assert coins[sym].returns == coins["USDT"].returns
        assert min(coins[sym].returns) == 1991


def test_the_funds_series_is_built_from_the_download_only():
    assert series.history(None).funds is None
    rows = {1991: (Decimal("10.00"), Decimal("5.00")), 1992: (Decimal("-3.50"), Decimal("4.00"))}
    funds = series.history(rows).funds
    assert funds is not None and funds.key == FUNDS
    assert sorted(funds.returns) == [1991, 1992]
    assert "eigene Berechnung" in funds.attribution


def test_the_committed_data_does_not_move_the_rule_version():
    assert rule_version() == WALK_RULE_VERSION


def test_the_house_price_index_is_eurostats_contiguous_q4_series():
    """§7.9 (e) item 2: Eurostat's prc_hpi_q for Germany, every quarter from 2005-Q1 committed
    with its source and licence; the Q4 to Q4 returns run 2006–2025 without a gap. A
    regeneration of history.yaml by scripts/goal_history.py must keep this block."""
    block = series.committed()[series.HOUSE_PRICES]
    assert "prc_hpi_q" in block["url"] and "geo=DE" in block["url"]
    assert block["licence"] == "CC BY 4.0"
    assert block["attribution"] == "Eurostat (prc_hpi_q), Statistisches Bundesamt"
    assert block["repo_allowed"] is True and block["commercial_use"] is True
    quarters = sorted(block["values"])
    assert quarters[0] == "2005-Q1"
    years = sorted({int(q[:4]) for q in quarters})
    assert years == list(range(2005, years[-1] + 1))
    for p in block["provisional"]:
        assert p in block["values"]
    q4 = series.house_price_q4()
    assert sorted(q4) == list(range(2005, max(q4) + 1)) and max(q4) >= 2025
    s = series.house_price_series()
    assert sorted(s.returns) == list(range(2006, max(q4) + 1))
    assert s.read_on is not None and "Eurostat" in s.source
    assert "eigene Berechnung" in s.attribution
    # the fixtures' invented index replaces the values, never the source
    invented = series.house_price_series({2020: Decimal("100"), 2021: Decimal("110")})
    assert invented.returns == {2021: Decimal("0.1")} and invented.source == s.source

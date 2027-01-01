"""Unit tests for registry.active_tax_year across calendar year rollovers."""

from datetime import date

from hausbuch.rules.tax import registry


def test_active_tax_year_stays_on_latest_supported_year_after_rollover():
    common = sorted(set(registry.available_years()) & set(registry.anlage_n_years()))
    latest = common[-1]
    assert registry.active_tax_year(date(2026, 6, 1)) == 2026
    assert registry.active_tax_year(date(2027, 1, 1)) == latest
    assert registry.active_tax_year(date(2035, 1, 1)) == latest


def test_active_tax_year_falls_back_to_latest_when_before_all_files():
    common = sorted(set(registry.available_years()) & set(registry.anlage_n_years()))
    assert registry.active_tax_year(date(2020, 1, 1)) == common[-1]


def test_active_tax_year_respects_intersection_of_rulesets_and_anlage_n(monkeypatch):
    monkeypatch.setattr(registry, "available_years", lambda: (2025, 2026, 2027))
    monkeypatch.setattr(registry, "anlage_n_years", lambda: (2026, 2028))
    assert registry.active_tax_year(date(2027, 1, 1)) == 2026
    assert registry.active_tax_year(date(2029, 1, 1)) == 2026
    assert registry.active_tax_year(date(2020, 1, 1)) == 2026
    assert registry.tariff_years()  # tariff fallback covers active_tax_year

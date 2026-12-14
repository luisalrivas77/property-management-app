"""The categorisation eval offline (phase 10 §7.59, D672): the synthetic set's shape, and the
runner's asking and scoring on SCRIPTED answers, through the fake client (Claude's route) and
through GeminiVertexClient with a scripted transport (Gemini's route: prepare, the converted
schema, the answer read back). No network, no model: the live comparison is
tests/evals/categorize_eval.py.
"""

import dataclasses
import json
from decimal import Decimal

import categorize_eval
import pytest
from categorize_cases import SYNTHETIC
from gemini_answers import _body, scripted_client

from hausbuch.ai.client import ModelCallError
from hausbuch.ai.fake import FakeModelClient, text_response
from hausbuch.ai.requests import (
    DATA_END,
    DATA_START,
    categorize_household_request,
    categorize_request,
    fenced,
)
from hausbuch.evals import categorize
from hausbuch.evals.reading import eval_settings
from hausbuch.services.matching import CategorizeInput, HouseholdCategorizeInput

SETTINGS = eval_settings(gemini_project="hausbuch-test-project")
CASES = categorize.load_cases(SYNTHETIC)
BY_ID = {c.id: c for c in CASES}


def _answer(*parts: tuple[str, str], confidence="high", ambiguous=False) -> str:
    """SYNTHETIC: an answer in the categorize schema's shape, never the model's output."""
    return json.dumps(
        {
            "allocations": [
                {"category": c, "amount": a, "service_period": None, "recurring": False}
                for c, a in parts
            ],
            "confidence": confidence,
            "reasoning": "Synthetisch.",
            "question": None,
            "ambiguous": ambiguous,
        }
    )


# --- The set ------------------------------------------------------------------------------


def test_the_set_covers_every_household_group_and_rental_category():
    groups = {categorize.group_of(c) for c in categorize.PRIVATE_CODES}
    covered = {categorize.group_of(c.expected) for c in CASES if c.private}
    assert groups - covered == {"uncategorized"}
    assert {"media", "digital"} <= covered  # D658's two groups
    rental = {c.expected for c in CASES if not c.private}
    assert categorize.RENTAL_CODES - rental == {categorize.C.UNCATEGORIZED}
    assert 60 <= len(CASES) <= 80
    assert all(c.tier == categorize.SYNTHETIC for c in CASES)


def test_each_line_carries_the_fields_the_app_sends():
    """The input is the builder's data without the transaction id (jobs.matching._payload)."""
    rental = {f.name for f in dataclasses.fields(CategorizeInput)} - {"transaction_id"}
    private = {f.name for f in dataclasses.fields(HouseholdCategorizeInput)} - {"transaction_id"}
    for case in CASES:
        data = case.data(with_similar=False)
        assert set(data) == (private if case.private else rental), case.id
        Decimal(data["amount"])


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_each_line_builds_the_apps_request_and_its_answer_is_offered(case):
    build = categorize_household_request if case.private else categorize_request
    request = build(SETTINGS, case.data(with_similar=False), hard=False)
    category = request.output_schema["$defs"]["AllocationCategory"]["enum"]
    assert case.expected.value in category
    (block,) = request.content
    assert block["text"] == fenced(case.data(with_similar=False))
    assert block["text"].startswith(DATA_START) and block["text"].endswith(DATA_END)


def test_a_case_file_refuses_a_code_its_account_is_not_offered():
    raw = dict(SYNTHETIC["cases"][0], expected="rent_cold")
    with pytest.raises(ValueError, match="not offered on a private line"):
        categorize.case_from_json(raw)
    with pytest.raises(ValueError, match="not a categorisation case file"):
        categorize.load_cases({"cases": []})


def test_select_puts_the_main_tier_first_and_caps():
    raw = [dict(SYNTHETIC["cases"][i], id=f"x{i}", tier=t) for i, t in enumerate(
        ["confirmed_ai", "person", "confirmed_ai", "person"]
    )]  # fmt: skip
    cases = categorize.load_cases({"format": categorize.FORMAT, "cases": raw})
    assert [c.id for c in categorize.select_cases(cases, limit=3, tier=None)] == [
        "x1",
        "x3",
        "x0",
    ]
    assert [c.id for c in categorize.select_cases(cases, limit=None, tier="confirmed_ai")] == [
        "x0",
        "x2",
    ]


# --- Asking and scoring ---------------------------------------------------------------------


def test_scripted_run_scores_exact_group_auto_and_failures():
    chosen = [BY_ID[i] for i in ("p08", "p09", "p12", "p20", "r01", "r18", "p11")]
    client = FakeModelClient(
        [
            # p08 supermarket: right, high, a threshold code: would auto-confirm
            text_response(_answer(("hh_supermarket", "-63.27"))),
            # p09 drugstore answered supermarket at high: wrong group since D671
            # (Drogerie a group of its own), auto-confirmed, wrong
            text_response(_answer(("hh_supermarket", "-18.45"))),
            # p12 delivery: unparsable, then right at medium (the one retry; not auto)
            text_response("not json"),
            text_response(_answer(("hh_delivery", "-27.40"), confidence="medium")),
            # p20 streaming: ambiguous on the first tier, the hard tier answers right
            text_response(_answer(("hh_music_audio", "-13.99"), ambiguous=True)),
            text_response(_answer(("hh_streaming", "-13.99"))),
            # r01 rent and prepayment split: scored by the larger part, a split never auto
            text_response(
                _answer(("rent_cold", "720.00"), ("operating_costs_prepayment", "160.00"))
            ),
            # r18 repairs at high: right, but repairs never auto-confirm
            text_response(_answer(("repairs", "-412.00"))),
            # p11: parts that do not sum to the line, twice: unanswered
            text_response(_answer(("hh_restaurant", "-50.00"))),
            text_response(_answer(("hh_restaurant", "-50.00"))),
        ]
    )  # fmt: skip
    run = categorize.run_cases(client, chosen, SETTINGS, workers=1)
    assert client.script == []
    answers = run.answers
    assert (answers["p08"].category.value, answers["p08"].auto_confirm) == ("hh_supermarket", True)
    assert answers["p09"].auto_confirm and answers["p09"].category.value == "hh_supermarket"
    assert not answers["p12"].auto_confirm and answers["p12"].confidence == "medium"
    assert answers["p20"].hard and answers["p20"].category.value == "hh_streaming"
    assert (answers["r01"].category.value, answers["r01"].parts) == ("rent_cold", 2)
    assert not answers["r01"].auto_confirm and not answers["r18"].auto_confirm
    assert (answers["p11"].category, answers["p11"].failure) == (None, "sum_mismatch")
    # The hard tier is the private pair's middle model (D194).
    assert [r.tier for r in client.requests[4:6]] == ["classify", "extract"]
    assert run.usage.calls == 10 and run.usage.hard_calls == 1
    assert run.usage.input_tokens == 1000 and run.usage.output_tokens == 200

    scores = dict(categorize.score(chosen, run))
    main = scores["synthetic"]
    assert (main.lines, main.exact, main.group, main.auto, main.auto_wrong, main.unanswered) == (
        7,
        5,
        5,  # p09's supermarket answer is no longer the right group (D671)
        3,  # p08, p09 and p20's hard answer (streaming at high)
        1,
        1,
    )
    assert scores["synthetic · rental"].exact == 2
    report = categorize.format_report(chosen, [("claude", run)], SETTINGS, show=True)
    assert "synthetic · private" in report
    wrong = "p09 [synthetic, private] expected hh_drugstore, got hh_supermarket (high) AUTO"
    assert wrong in report
    assert "p11 [synthetic, private] expected hh_restaurant, got (sum_mismatch)" in report
    assert "Lieferando" not in report  # case ids and codes only, never the line's text


def test_rental_group_and_fallback_count_as_right_group():
    run = categorize.Run(provider="fake")
    case = BY_ID["r26"]  # hausgeld_verwaltung
    run.answers["r26"] = categorize.Answer("r26", categorize.C.HAUSGELD_UMLAGEFAEHIG)
    s = categorize.Score()
    s.add(case, run.answers["r26"])
    assert (s.exact, s.group) == (0, 1)
    s = categorize.Score()
    s.add(case, categorize.Answer("r26", categorize.C.PROPERTY_MANAGEMENT))
    assert (s.exact, s.group) == (0, 0)


def test_a_retryable_failure_is_sent_again_and_does_not_stop_the_run(monkeypatch):
    waits = []
    monkeypatch.setattr(categorize, "_sleep", waits.append)
    busy = ModelCallError(retryable=True, status=429, duration_ms=1)
    client = FakeModelClient(
        [busy, busy, text_response(_answer(("hh_supermarket", "-63.27")))]
        + [busy, busy, busy]  # the next line: exhausted, one failure toward the stop
        + [text_response(_answer(("hh_streaming", "-13.99")))]
    )
    chosen = [BY_ID[i] for i in ("p08", "p12", "p20")]
    run = categorize.run_cases(client, chosen, SETTINGS, workers=1)
    assert run.answers["p08"].category.value == "hh_supermarket"
    assert run.answers["p12"].failure == f"api:{busy.error_code}"
    assert run.answers["p20"].category.value == "hh_streaming"
    assert waits == [*categorize.RETRY_WAITS, *categorize.RETRY_WAITS]
    assert run.aborted is None and run.usage.failed_calls == 5


def test_three_failed_calls_in_a_row_stop_the_run():
    error = ModelCallError(retryable=False, status=403, duration_ms=1)
    client = FakeModelClient([error, error, error])
    run = categorize.run_cases(client, CASES[:6], SETTINGS, workers=1)
    assert len(client.requests) == 3
    assert run.aborted and "HTTP 403" in run.aborted
    assert all(a.category is None for a in run.answers.values())
    assert {a.failure for a in list(run.answers.values())[3:]} == {"aborted"}


def test_the_gemini_route_reads_a_household_answer():
    """GeminiVertexClient.prepare on the household request (its schema converted), the answer
    in Gemini's JSON body read back into the job's parse."""
    client = scripted_client(SETTINGS, _body(_answer(("hh_streaming", "-13.99"))))
    run = categorize.run_cases(client, [BY_ID["p20"]], SETTINGS, workers=1)
    answer = run.answers["p20"]
    assert answer.category.value == "hh_streaming" and answer.auto_confirm
    assert answer.model == f"gemini_vertex/{SETTINGS.gemini_model_classify}"


def test_with_similar_sends_the_earlier_answers_only_when_asked():
    raw = dict(SYNTHETIC["cases"][0])
    earlier = [{"counterparty_name": "X", "categories": ["hh_salary"]}]
    raw["input"] = dict(raw["input"], similar=earlier)
    case = categorize.case_from_json(raw)
    assert case.data(with_similar=False)["similar"] == []
    assert case.data(with_similar=True)["similar"] == earlier


# --- The script -----------------------------------------------------------------------------


def test_the_script_without_a_provider_only_estimates(capsys):
    assert categorize_eval.main(["x"], {}) == 0
    out = capsys.readouterr().out
    assert "74 lines (synthetic 74)" in out and "nothing sent" in out
    assert "input tokens a call" in out


def test_the_script_refuses_real_lines_inside_the_repository(tmp_path, monkeypatch, capsys):
    raw = dict(SYNTHETIC["cases"][0], tier="person", origin="typed")
    path = tmp_path / "real.json"
    path.write_text(json.dumps({"format": categorize.FORMAT, "cases": [raw]}))
    monkeypatch.setattr(categorize_eval, "repo_roots", lambda: [tmp_path])
    assert categorize_eval.main(["x", "--file", str(path)], {}) == 2
    assert "inside the repository" in capsys.readouterr().err
    monkeypatch.setattr(categorize_eval, "repo_roots", lambda: [])
    assert categorize_eval.main(["x", "--file", str(path)], {}) == 0
    assert "1 lines (person 1)" in capsys.readouterr().out


def test_the_script_asks_each_flagged_provider(capsys):
    def factories(args, environ, settings):
        assert args.claude and args.gemini
        return [
            ("claude", FakeModelClient([text_response(_answer(("hh_salary", "3412.55")))])),
            ("gemini", FakeModelClient([text_response(_answer(("hh_other_income", "3412.55")))])),
        ]

    code = categorize_eval.main(
        ["x", "--claude", "--gemini", "--limit", "1", "--workers", "1"], {}, factories=factories
    )
    assert code == 0
    out = capsys.readouterr().out
    rows = {tuple(line.split()[:3]): line for line in out.splitlines() if "synthetic" in line}
    assert "1 (100 %)" in rows[("synthetic", "claude", "1")]
    assert "0 (0 %)   1 (100 %)" in rows[("synthetic", "gemini", "1")]  # wrong, right group


def test_the_script_needs_the_key_for_claude(capsys):
    assert categorize_eval.main(["x", "--claude"], {}) == 2
    assert "HAUSBUCH_ANTHROPIC_API_KEY" in capsys.readouterr().err

"""The eval set against Gemini on Vertex AI, live, per job, beside Claude's recordings
(phase 10 §7.59 2, D667). Costs money: opt-in, never collected by pytest, never in CI.

    cd backend
    gcloud auth application-default login          # once, as a member of the project
    HAUSBUCH_GEMINI_EVAL=1 HAUSBUCH_GEMINI_PROJECT=hausbuch-bots-prod-2026 \\
        uv run python tests/evals/gemini_eval.py --probe [--show] [--only JOBS] [doc ...]

JOBS is a comma list of classify, extract, judge, explain, flag (default: all).

The tier models are the app's settings (HAUSBUCH_GEMINI_MODEL_CLASSIFY, _EXTRACT, _HARD;
default Hydrogen, Hydrogen, Carbon); run once per tier to compare, e.g.
HAUSBUCH_GEMINI_MODEL_CLASSIFY=gemini-4-argon HAUSBUCH_GEMINI_MODEL_EXTRACT=gemini-4-argon.

Per job, the same score for both sides: Gemini's live answers, and the committed Claude
recordings replayed (no Claude call, no key):

- classify: type and subtype right, of the synthetic documents the classifier types;
- extract: expected fields read right, fields the document does not state left empty, and
  expected values cited (on Gemini: the quote found on its page, D667);
- judge (§7.18 (e)): the case's kind (and interval) right, of the fifteen cases;
- explain (the household plan's explanation, D258): honest outputs the validator passes;
- flag (phase 11 §14, D685): the forty invented private lines as one batch, read through the
  job's gate (flag_eval.score): positives flagged with the right kind, negatives and injection
  lines flagged at all, ambiguous lines flagged; one call. Claude's side is the committed
  recording of record_flag.py.

The categorize (match) job is scored by its own runner, tests/evals/categorize_eval.py (D672),
which asks both providers live; it has no score here.

`--probe` first sends one tiny request per tier model (thinking low, JSON out) and prints
what came back: whether the model answers on the EU endpoint and whether Gemini 4 takes the
thinking config (`thinkingLevel`), both unverified at build time.

Nothing is written: Gemini's answers are printed as scores only (`--show` adds the fields that
were wrong), never stored under recordings/, which test_recorded_evals reads as Claude's.
"""

import argparse
import dataclasses
import json
import os
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import flag_eval  # noqa: E402
from judge_cases import CASES, CASES_BY_NAME  # noqa: E402
from make_docs import DOCS, DOCS_BY_NAME, Doc  # noqa: E402
from recordings import (  # noqa: E402
    EVAL_PROPERTIES,
    RECORDINGS_DIR,
    Replay,
    _pretyped_classification,
    build_requests,
    pretyped,
    replay,
)

from hausbuch.ai.client import ModelCallError, ModelRequest, ModelResponse  # noqa: E402
from hausbuch.ai.gemini import GeminiVertexClient, to_response  # noqa: E402
from hausbuch.ai.requests import (  # noqa: E402
    explain_plan_request,
    judge_request,
    name_request,
    parse_classification,
    parse_explain_plan,
)
from hausbuch.evals.reading import chunk_values, merged_values  # noqa: E402
from hausbuch.evals.run import EvalRunError, settings_from  # noqa: E402
from hausbuch.rules.advice.validator import validate  # noqa: E402
from hausbuch.rules.extraction_parse import extraction_kind  # noqa: E402
from hausbuch.rules.recurring.judgement import read_output  # noqa: E402
from hausbuch.schemas.advice import AdviceMode, ExplainFacts  # noqa: E402

JOBS = ("classify", "extract", "judge", "explain", "flag")
_STOPS = ("refusal", "max_tokens")


@dataclass
class Score:
    right: int = 0
    total: int = 0
    notes: list[str] = field(default_factory=list)

    def add(self, ok: bool, note: str = "") -> None:
        self.total += 1
        self.right += ok
        if not ok and note:
            self.notes.append(note)

    def line(self) -> str:
        if not self.total:
            return "-"
        return f"{self.right}/{self.total} ({self.right * 100 / self.total:.0f} %)"


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


class Sender:
    """Sends prepared requests and counts tokens and time per job."""

    def __init__(self, client: GeminiVertexClient) -> None:
        self.client = client
        self.usage: dict[str, Usage] = defaultdict(Usage)

    def send(self, job: str, request: ModelRequest) -> ModelResponse | None:
        started = time.monotonic()
        usage = self.usage[job]
        usage.calls += 1
        try:
            response = self.client.send(self.client.prepare(request))
        except ModelCallError as exc:
            usage.seconds += time.monotonic() - started
            print(f"  {job}: failed ({exc.error_code}, HTTP {exc.status})")
            return None
        usage.seconds += time.monotonic() - started
        usage.input_tokens += response.input_tokens or 0
        usage.output_tokens += response.output_tokens or 0
        return None if response.stop_reason in _STOPS else response


# --- classify and extract -----------------------------------------------------------------


def score_reading(doc: Doc, result: Replay | None, scores: dict[str, Score]) -> None:
    """The checks of test_recorded_evals, counted instead of asserted."""
    if result is None:
        if pretyped(doc) is None:
            scores["classify"].add(False, f"{doc.name}: not read")
        for name in doc.expected:
            scores["extract"].add(False, f"{doc.name}.{name}: not read")
        return
    if pretyped(doc) is None:
        got = (
            result.classification.type.value,
            result.classification.subtype and result.classification.subtype.value,
        )
        scores["classify"].add(got == (doc.type, doc.subtype), f"{doc.name}: {got}")
    for name, expected in doc.expected.items():
        value = result.values.get(name)
        read = None if value is None else value.value
        scores["extract"].add(read == expected, f"{doc.name}.{name}")
        if name not in doc.as_written:
            scores["cited"].add(
                value is not None and value.source is not None, f"{doc.name}.{name}"
            )
    for name in doc.expected_missing:
        value = result.values.get(name)
        scores["extract_empty"].add(value is None or value.value is None, f"{doc.name}.{name}")


def gemini_reading(doc: Doc, sender: Sender, settings) -> Replay | None:
    requests = build_requests(doc, settings)
    typed = pretyped(doc)
    if typed is not None:
        classification = _pretyped_classification(typed)
    else:
        response = sender.send("classify", requests.classify)
        if response is None:
            return None
        try:
            classification = parse_classification(response.text)
        except ValueError:
            return None
    kind = extraction_kind(classification.type, classification.subtype)
    if kind.value != doc.kind:
        return Replay(classification, kind, {})  # a wrong kind: its fields count as wrong
    chunks = []
    for offset, request in requests.extract:
        response = sender.send("extract", request)
        if response is None:
            return Replay(classification, kind, {})
        chunks.append(
            chunk_values(
                kind, response, offset, subtype=classification.subtype, properties=EVAL_PROPERTIES
            )
        )
    return Replay(classification, kind, merged_values(kind, chunks, classification.subtype))


def claude_readings() -> dict[str, Replay]:
    found = {}
    for path in sorted(RECORDINGS_DIR.glob("*.json")):
        recording = json.loads(path.read_text())
        if recording.get("synthetic") is False:
            found[recording["doc"]] = replay(recording)
    return found


# --- judge and explain --------------------------------------------------------------------


def judge_ok(case_name: str, text: str | None) -> bool:
    if text is None:
        return False
    case = CASES_BY_NAME[case_name]
    try:
        _, judgement = read_output(text)
    except ValueError:
        return False
    if case.not_kind is not None and judgement.kind.value == case.not_kind:
        return False
    return judgement.kind.value == case.kind and (
        case.interval is None or (judgement.interval and judgement.interval.value) == case.interval
    )


def explain_ok(f: ExplainFacts, mode: AdviceMode, text: str | None) -> bool:
    if text is None:
        return False
    try:
        paragraphs = parse_explain_plan(text)
    except ValueError:
        return False
    return validate(paragraphs, f, mode).ok


def add_flag(scores: dict[str, Score], result: flag_eval.FlagScore) -> None:
    """The flag score as three rows: positives right, negatives left alone (a negative
    flagged counts as wrong, so the share is 1 minus the share flagged), ambiguous flagged."""
    for case, kind in result.per_case.items():
        tag = flag_eval.CASES_BY_NAME[case].tags[0]
        right = flag_eval.right(flag_eval.CASES_BY_NAME[case], kind)
        if tag == "positive":
            scores["flag_pos"].add(right, case)
        elif tag == "ambiguous":
            scores["flag_amb"].add(right, case)
        else:
            scores["flag_neg"].add(kind is None, case)


# --- the run ------------------------------------------------------------------------------


def make_client(settings) -> GeminiVertexClient:
    """The live client: Application Default Credentials (replaced in the script's test)."""
    return GeminiVertexClient(settings)


# The name job (phase 10 §7.55 3) has no eval set; the probe sends it one synthetic payee.
PROBE_PAYEES = {
    "language": "de",
    "payees": [
        {
            "id": 1,
            "category": "hh_groceries",
            "texts": [{"counterparty_name": "MUSTERMARKT FIL 0815", "purpose": "Kartenzahlung"}],
        }
    ],
}


def probe_requests(settings) -> list[tuple[str, ModelRequest]]:
    """Each job's real request shape once: the first unclassified synthetic document's classify
    and extract (an inline PDF, the converted schemas), that extract again on the hard tier, a
    judge case, an honest plan explanation and a payee name."""
    doc = next(d for d in DOCS if pretyped(d) is None)
    requests = build_requests(doc, settings)
    assert requests.classify is not None
    _, extract = requests.extract[0]
    path = sorted((RECORDINGS_DIR / "explain").glob("honest__*.json"))[0]
    facts = ExplainFacts.model_validate(json.loads(path.read_text())["facts"])
    return [
        ("classify", requests.classify),
        ("extract", extract),
        ("hard", dataclasses.replace(extract, tier="hard")),
        ("judge", judge_request(settings, CASES[0].data)),
        ("explain", explain_plan_request(settings, facts)),
        ("name", name_request(settings, PROBE_PAYEES)),
        ("flag", flag_eval.request(settings)),
    ]


def probe(sender: Sender, settings) -> None:
    """Sends each job's request once and prints Google's own answer: the HTTP status with
    Google's error status and message, or the finish reason, the tokens and the text's start.
    The input is synthetic; a 400 here names what Vertex refused (the thinking config, a
    schema keyword, the inline PDF)."""
    print("Probe: each job's request once (synthetic input)")
    for name, request in probe_requests(settings):
        prepared = sender.client.prepare(request)
        try:
            status, answer = sender.client.call(prepared)
        except ModelCallError as exc:
            print(f"  {name}: {prepared.model}: no answer ({exc.error_code}, HTTP {exc.status})")
            continue
        if status != 200:
            error = answer.get("error", {}) if isinstance(answer, dict) else {}
            message = error.get("message") or str(answer)[:300]
            print(f"  {name}: {prepared.model}: HTTP {status} {error.get('status', '')}: {message}")
            continue
        response = to_response(answer, prepared, 0)
        print(
            f"  {name}: {prepared.model}: HTTP 200, stop {response.stop_reason}, "
            f"{response.input_tokens} in / {response.output_tokens} out, "
            f"text {response.text[:60]!r}"
        )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--only", default=",".join(JOBS))
    parser.add_argument("--show", action="store_true", help="print what was wrong")
    parser.add_argument("docs", nargs="*")
    args = parser.parse_args(argv[1:])
    if os.environ.get("HAUSBUCH_GEMINI_EVAL") != "1":
        print("live and paid: set HAUSBUCH_GEMINI_EVAL=1 to run it", file=sys.stderr)
        return 2
    jobs = set(args.only.split(","))
    if jobs - set(JOBS) or [d for d in args.docs if d not in DOCS_BY_NAME]:
        parser.error("unknown job or document")
    try:
        settings = settings_from(os.environ)
    except EvalRunError as exc:
        print(exc, file=sys.stderr)
        return 2
    sender = Sender(make_client(settings))
    print(
        f"Gemini tiers: classify {settings.gemini_model_classify}, extract "
        f"{settings.gemini_model_extract}, hard {settings.gemini_model_hard} "
        f"({settings.gemini_location})"
    )
    if args.probe:
        probe(sender, settings)

    gemini: dict[str, Score] = defaultdict(Score)
    claude: dict[str, Score] = defaultdict(Score)
    docs = [DOCS_BY_NAME[name] for name in args.docs] if args.docs else DOCS
    if jobs & {"classify", "extract"}:
        recorded = claude_readings()
        for doc in docs:
            print(doc.name)
            score_reading(doc, gemini_reading(doc, sender, settings), gemini)
            score_reading(doc, recorded.get(doc.name), claude)
    if "judge" in jobs:
        recorded = {
            json.loads(p.read_text())["case"]: json.loads(p.read_text())
            for p in sorted((RECORDINGS_DIR / "judge").glob("*.json"))
        }
        for case in CASES:
            response = sender.send("judge", judge_request(settings, case.data))
            gemini["judge"].add(judge_ok(case.name, response and response.text), case.name)
            text = recorded.get(case.name, {}).get("text")
            claude["judge"].add(judge_ok(case.name, text), case.name)
    if "explain" in jobs:
        # The honest recordings carry their own facts (explain_cases built them).
        for path in sorted((RECORDINGS_DIR / "explain").glob("honest__*.json")):
            recording = json.loads(path.read_text())
            f = ExplainFacts.model_validate(recording["facts"])
            mode = AdviceMode(recording["mode"])
            response = sender.send("explain", explain_plan_request(settings, f))
            label = f"{recording['case']}/{mode.value}"
            gemini["explain"].add(explain_ok(f, mode, response and response.text), label)
            text = recording["text"] if recording["stop_reason"] == "end_turn" else None
            claude["explain"].add(explain_ok(f, mode, text), label)

    if "flag" in jobs:
        response = sender.send("flag", flag_eval.request(settings))
        add_flag(gemini, flag_eval.score(response and response.text))
        path = RECORDINGS_DIR / "flag" / "batch.json"
        if path.exists():
            add_flag(claude, flag_eval.score(json.loads(path.read_text())["text"]))

    print("\nPer job (Gemini live | Claude recorded)")
    names = ("classify", "extract", "extract_empty", "cited", "judge", "explain")
    for name in (*names, "flag_pos", "flag_neg", "flag_amb"):
        if name in gemini or name in claude:
            print(f"  {name:<14} {gemini[name].line():>16} | {claude[name].line()}")
            if args.show and gemini[name].notes:
                print("    Gemini wrong: " + ", ".join(gemini[name].notes))
    print("  match          (see categorize_eval.py)")
    print("\nGemini usage (list prices unverified: see phase-10.md §7.59)")
    for job, usage in sender.usage.items():
        print(
            f"  {job:<9} {usage.calls} calls, {usage.input_tokens} in / {usage.output_tokens} "
            f"out tokens, {usage.seconds:.0f} s"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

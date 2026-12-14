"""The categorisation eval, live, one flag per provider (phase 10 §7.59, D672). Costs money:
opt-in, never collected by pytest, never in CI.

    cd backend
    # Claude (the hausbuch-evals key), Gemini (gcloud auth application-default login once)
    uv run --env-file ~/.hausbuch-evals.env python tests/evals/categorize_eval.py --claude
    HAUSBUCH_GEMINI_PROJECT=hausbuch-bots-prod-2026 \\
        uv run python tests/evals/categorize_eval.py --gemini
    # the real lines, exported with `hausbuch evals categorize-export`
    uv run python tests/evals/categorize_eval.py --claude --gemini \\
        --file ~/hausbuch-samples/categorize/real.json

Without a provider flag nothing is sent: it prints the cases a run would ask and an estimate of
its tokens. Both providers are asked live (no recorded answers are compared); the models are
the app's settings (HAUSBUCH_AI_MODEL_CLASSIFY, _EXTRACT, _HARD; HAUSBUCH_GEMINI_MODEL_*), so
run once per model to compare models. The synthetic set (categorize_cases.py, 74 lines) is the
default; --file takes an export, which must live outside the repository. --limit (default 150)
caps the lines, the main tier first; --tier asks one tier only. --with-similar adds the payee's
earlier confirmed answers the export kept (off: they may carry the answer scored against).

Per tier and account it prints exact category, right group, would auto-confirm, auto-confirmed
but wrong (the dangerous case) and unanswered, then the models and tokens per provider. --show
adds each wrong answer by case id and the two categories, never the line's text. Nothing is
written.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from categorize_cases import SYNTHETIC  # noqa: E402

from hausbuch.ai.client import ModelClient  # noqa: E402
from hausbuch.evals import categorize  # noqa: E402
from hausbuch.evals.run import (  # noqa: E402
    EvalRunError,
    make_client,
    make_gemini_client,
    repo_roots,
    settings_from,
)


def load(path: Path | None) -> list[categorize.Case]:
    if path is None:
        return categorize.load_cases(SYNTHETIC)
    resolved = path.expanduser().resolve()
    cases = categorize.load_file(resolved)
    inside = any(resolved == r or r in resolved.parents for r in repo_roots())
    if inside and any(c.tier != categorize.SYNTHETIC for c in cases):
        raise EvalRunError(
            "this file holds real lines and sits inside the repository; keep it outside "
            "(~/hausbuch-samples/categorize/)"
        )
    return cases


def clients(args, environ, settings) -> list[tuple[str, ModelClient]]:
    found = []
    if args.claude:
        key = (environ.get("HAUSBUCH_ANTHROPIC_API_KEY") or "").strip()
        if not key:
            raise EvalRunError("HAUSBUCH_ANTHROPIC_API_KEY is not set (use the hausbuch-evals key)")
        found.append(("claude", make_client(key, settings)))
    if args.gemini:
        found.append(("gemini", make_gemini_client(settings)))
    return found


def main(argv: list[str], environ=os.environ, *, factories=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--claude", action="store_true", help="ask Claude (live, paid)")
    parser.add_argument("--gemini", action="store_true", help="ask Gemini on Vertex AI (live)")
    parser.add_argument("--file", type=Path, help="a case file (default: the synthetic set)")
    parser.add_argument("--limit", type=int, default=categorize.DEFAULT_LIMIT)
    parser.add_argument("--tier", choices=categorize.TIERS)
    parser.add_argument("--with-similar", action="store_true")
    parser.add_argument("--workers", type=int, default=categorize.DEFAULT_WORKERS)
    parser.add_argument("--show", action="store_true", help="list the wrong answers")
    args = parser.parse_args(argv[1:])
    try:
        settings = settings_from(environ)
        cases = categorize.select_cases(load(args.file), limit=args.limit, tier=args.tier)
        chosen = (factories or clients)(args, environ, settings)
    except (EvalRunError, ValueError, OSError) as exc:
        print(f"categorize_eval: {exc}", file=sys.stderr)
        return 2
    tiers = ", ".join(
        f"{t} {sum(c.tier == t for c in cases)}"
        for t in categorize.TIERS
        if any(c.tier == t for c in cases)
    )
    print(f"{len(cases)} lines ({tiers})")
    if not cases:
        return 2
    if not chosen:
        print("No provider flag (--claude, --gemini): nothing sent. A run would ask:")
        print(categorize.estimate(cases, settings, with_similar=args.with_similar), end="")
        return 0
    runs = []
    for label, client in chosen:
        print(f"{label}: asking {len(cases)} lines …", file=sys.stderr)
        runs.append(
            (
                label,
                categorize.run_cases(
                    client,
                    cases,
                    settings,
                    with_similar=args.with_similar,
                    workers=args.workers,
                ),
            )
        )
    print(categorize.format_report(cases, runs, settings, show=args.show), end="")
    return 1 if any(run.aborted for _, run in runs) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

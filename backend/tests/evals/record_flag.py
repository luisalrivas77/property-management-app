"""Record the deduction flag's answer for the invented private lines of flag_cases.py (phase 11
§14, D685; needs a key, ONE Haiku call: the forty lines go as one batch, as the job sends them).

Run once per prompt, catalogue or model change, with the `hausbuch-evals` key in an env file
that is never printed or sourced:

    cd backend
    uv run --env-file ~/.hausbuch-evals.env python tests/evals/record_flag.py

The request is built exactly as the job builds it (ai/requests.flag_request with
rules/tax/deductions/flag.flag_data; flag_eval.request). The output is written raw to
tests/evals/recordings/flag/batch.json with the request's hash and the token usage; no pass
or fail is stored, since test_recorded_flag.py reads it on every push. The key is read from
the environment by the SDK client only; it is never written or printed. Gemini is scored live
by gemini_eval.py (`--only flag`), never recorded here.
"""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import anthropic  # noqa: E402
from flag_eval import describe, request, score  # noqa: E402
from recordings import FORMAT, RECORDINGS_DIR, eval_settings  # noqa: E402

from hausbuch.ai.client import cached  # noqa: E402
from hausbuch.settings import DEFAULT_AI_INFERENCE_GEO  # noqa: E402

FLAG_DIR = RECORDINGS_DIR / "flag"


def main(argv: list[str]) -> int:
    if not os.environ.get("HAUSBUCH_ANTHROPIC_API_KEY"):
        print(
            "HAUSBUCH_ANTHROPIC_API_KEY is not set (use the hausbuch-evals env file)",
            file=sys.stderr,
        )
        return 2
    if argv[1:]:
        print("usage: record_flag.py", file=sys.stderr)
        return 2
    geo = os.environ.get("HAUSBUCH_AI_INFERENCE_GEO", DEFAULT_AI_INFERENCE_GEO)
    settings = eval_settings(ai_inference_geo=geo)
    client = anthropic.Anthropic(
        api_key=os.environ["HAUSBUCH_ANTHROPIC_API_KEY"],
        max_retries=2,
        timeout=float(settings.ai_timeout_s),
    )
    FLAG_DIR.mkdir(parents=True, exist_ok=True)
    built = request(settings)
    message = client.messages.create(**cached(built.body()))
    text = "".join(b.text for b in message.content if b.type == "text")
    usage = message.usage
    print(
        f"batch: {message.model}, stop {message.stop_reason}, {usage.input_tokens} in "
        f"(+{usage.cache_read_input_tokens or 0} cache read, "
        f"+{usage.cache_creation_input_tokens or 0} cache write) / {usage.output_tokens} out"
    )
    recording = {
        "format": FORMAT,
        "case": "batch",
        "synthetic": False,
        "recorded_on": datetime.now(UTC).date().isoformat(),
        "sdk_version": anthropic.__version__,
        "model": message.model,
        "stop_reason": message.stop_reason,
        "text": text,
        "prompt_version": built.prompt_version,
        "request_sha256": built.sha256().hex(),
        "usage": {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_input_tokens": usage.cache_read_input_tokens,
            "cache_creation_input_tokens": usage.cache_creation_input_tokens,
        },
    }
    path = FLAG_DIR / "batch.json"
    path.write_text(json.dumps(recording, ensure_ascii=False, indent=1) + "\n")
    print(f"  -> {path.name}")
    result = score(text if message.stop_reason == "end_turn" else None)
    for line in result.lines() + describe(result):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

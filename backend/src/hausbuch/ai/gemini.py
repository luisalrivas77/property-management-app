"""Gemini on Vertex AI in the EU: the second ModelClient (phase 10 §7.59 2, D667).

One REST call per request: `POST https://aiplatform.eu.rep.googleapis.com/v1/projects/
{project}/locations/eu/publishers/google/models/{model}:generateContent`, the EU multi-region
endpoint (checked 13 Dec 2026: the Gemini 4 models answered there; the single regions
europe-west1/3/4 answered 404). No stored key: the token comes from Application Default
Credentials, on the VM its own service account through the metadata server, refreshed under a
lock because one client serves every job thread. The project is HAUSBUCH_GEMINI_PROJECT or the
credentials' own.

The request builders (ai.requests) write Claude's shape; `prepare` turns it into Gemini's:

- the model of the request's tier (HAUSBUCH_GEMINI_MODEL_CLASSIFY / _EXTRACT / _HARD), qualified
  as `gemini_vertex/<model>` in ai_call.model; inference_geo `eu`;
- the system prompt as `systemInstruction`, the user turn's blocks as parts (a PDF or an image
  inline as base64, its `citations` flag dropped), the output schema as `responseSchema`
  (flattened: `$ref` inlined, a nullable `anyOf` turned into `nullable`, the keys Vertex does not
  take dropped; `response_schema`);
- room to think: thinking counts against `maxOutputTokens` on Gemini (13 Dec 2026, Hydrogen spent
  20 tokens on thinking and stopped at MAX_TOKENS with no text), and only the tokens used are
  billed, so every request gets at least MIN_OUTPUT_TOKENS; low effort (and Claude's thinking
  off) asks the model to think little (`thinking_config`);
- the extract request (D667: no citations on Gemini) asks each field as JSON with its page and
  the exact quote (prompts/extract_quoted.md after extract.md). The answer is rebuilt into the
  shape of a cited Claude answer, `field: value` lines, each value citing its quote only when
  code found that quote on that page of the PDF's text layer (rules.quote_check); a value whose
  quote is not found carries no source and comes out low-confidence, to review (D15). So the
  parsing, the scrubs and the stored raw text are the ones Claude's answer goes through; the
  JSON itself is never kept.

Errors become ModelCallError like Claude's (see `call_error`); the error body is read for a few
fields and never kept or logged.

Unverified on 13 Dec 2026 (no call was made from the build): the field names of the thinking
config for Gemini 4 (`thinking_config`), the shape of the answer when the project's spend cap
pauses Vertex AI (`limit_reached`), and the size limit of an inline PDF. `tests/evals/
gemini_eval.py --probe` sends every job's request once and prints Google's own answer, which
settles the first (and whether Vertex takes each converted schema).
"""

import base64
import hashlib
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from hausbuch.rules.quote_check import quote_lines
from hausbuch.schemas.ai import AiJob, CitedTextBlock, PageCitation
from hausbuch.settings import Settings

from .client import GEMINI_VERTEX, ModelCallError, ModelRequest, ModelResponse, tier_model
from .requests import load_prompt

INFERENCE_GEO = "eu"  # every location the settings allow is in the EU (D667)
MODEL_PREFIX = f"{GEMINI_VERTEX}/"
CLOUD_PLATFORM = "https://www.googleapis.com/auth/cloud-platform"
# Thinking counts against maxOutputTokens; only the tokens used are billed.
MIN_OUTPUT_TOKENS = 8192
PDF = "application/pdf"

# Claude's stop reasons, the ones the jobs compare (§5.3): STOP is a normal end, MAX_TOKENS
# a cut-off answer (the extract is sent again with more room), anything else (SAFETY,
# RECITATION, BLOCKLIST, PROHIBITED_CONTENT, SPII, OTHER, a reason added later) a refusal.
END_TURN, MAX_TOKENS, REFUSAL = "end_turn", "max_tokens", "refusal"
_FINISH = {"STOP": END_TURN, "MAX_TOKENS": MAX_TOKENS}


# --- The request ----------------------------------------------------------------------------


def prepare(request: ModelRequest, settings: Settings) -> ModelRequest:
    """`request` as Gemini is sent it (see the module docstring); idempotent."""
    if request.provider == GEMINI_VERTEX:
        return request
    changes: dict[str, Any] = {
        "provider": GEMINI_VERTEX,
        "model": tier_model(GEMINI_VERTEX, settings, request.tier),
        "inference_geo": INFERENCE_GEO,
    }
    if request.job is AiJob.EXTRACT:
        system = f"{request.system.rstrip()}\n\n{load_prompt('extract_quoted').text}"
        changes |= {
            "system": system,
            "prompt_version": hashlib.sha256(system.encode("utf-8")).hexdigest()[:16],
            "output_schema": quoted_schema(request.fields),
        }
    return replace(request, **changes)


def quoted_schema(fields: Sequence[str]) -> dict[str, Any]:
    """The extract answer on Gemini (D667): per field its value, page and quote."""
    field: dict[str, Any] = {"type": "string"}
    if fields:
        field["enum"] = list(fields)
    entry = {
        "type": "object",
        "properties": {
            "field": field,
            "value": {"type": "string"},
            "page": {"type": "integer"},
            "quote": {"type": "string"},
        },
        "required": ["field", "value", "page", "quote"],
    }
    return {
        "type": "object",
        "properties": {"fields": {"type": "array", "items": entry}},
        "required": ["fields"],
    }


def request_body(request: ModelRequest) -> dict[str, Any]:
    """The generateContent body, with `model` (the qualified model) beside it for the request
    hash; the client sends it without `model`, which is in the URL."""
    config: dict[str, Any] = {"maxOutputTokens": max(request.max_tokens, MIN_OUTPUT_TOKENS)}
    thinking = thinking_config(request)
    if thinking is not None:
        config["thinkingConfig"] = thinking
    if request.output_schema is not None:
        config["responseMimeType"] = "application/json"
        config["responseSchema"] = response_schema(request.output_schema)
    body: dict[str, Any] = {
        "model": request.model,
        "contents": [{"role": "user", "parts": [_part(block) for block in request.content]}],
        "generationConfig": config,
    }
    if request.system:
        body["systemInstruction"] = {"parts": [{"text": request.system}]}
    return body


def thinking_config(request: ModelRequest) -> dict[str, Any] | None:
    """Think little where Claude's request has thinking off or low effort; otherwise the
    model's own default. Unverified for Gemini 4 (`thinkingLevel` is Gemini 3's field)."""
    if request.effort == "low" or (request.thinking or {}).get("type") == "disabled":
        return {"thinkingLevel": "low"}
    return None


def _part(block: Mapping[str, Any]) -> dict[str, Any]:
    kind = block.get("type")
    if kind == "text":
        return {"text": block["text"]}
    if kind in ("document", "image"):
        source = block["source"]
        if source.get("type") != "base64":
            raise ValueError(f"unsupported {kind} source")
        return {"inlineData": {"mimeType": source["media_type"], "data": source["data"]}}
    raise ValueError(f"unsupported content block: {kind}")


# Kept by response_schema (Vertex AI's Schema object); everything else is dropped.
_KEPT = ("description", "enum", "required", "minItems", "maxItems", "minimum", "maximum")
_TYPES = {
    "string": "STRING",
    "integer": "INTEGER",
    "number": "NUMBER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
}


def response_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """A JSON schema (as the Pydantic models and anthropic.transform_schema write it) in the
    form Vertex AI's responseSchema takes: `$ref` into `$defs` inlined, `anyOf` of one schema
    and null as that schema `nullable`, a type list with null likewise, `const` as a one-value
    enum, the property order kept (`propertyOrdering`), and `title`, `additionalProperties`,
    `default`, `pattern` and `format` dropped (their meaning stays in the description that
    transform_schema writes). Raises ValueError on a reference it cannot resolve or a cycle."""
    return _convert(schema, schema.get("$defs") or {}, ())


def _convert(node: Mapping[str, Any], defs: Mapping[str, Any], seen: tuple[str, ...]) -> dict:
    ref = node.get("$ref")
    if ref is not None:
        name = ref.removeprefix("#/$defs/")
        if name == ref or name not in defs:
            raise ValueError(f"unresolvable reference {ref}")
        if name in seen:
            raise ValueError(f"recursive reference {ref}")
        merged = {**defs[name], **{k: v for k, v in node.items() if k != "$ref"}}
        return _convert(merged, defs, (*seen, name))
    variants = node.get("anyOf")
    if variants is not None:
        others = [v for v in variants if v.get("type") != "null"]
        nullable = len(others) < len(variants)
        rest = {k: v for k, v in node.items() if k != "anyOf"}
        if len(others) == 1:
            out = _convert({**others[0], **rest}, defs, seen)
        else:
            out = {"anyOf": [_convert(v, defs, seen) for v in others]}
            if "description" in rest:
                out["description"] = rest["description"]
        if nullable:
            out["nullable"] = True
        return out
    out: dict[str, Any] = {}
    kind = node.get("type")
    if isinstance(kind, list):
        types = [t for t in kind if t != "null"]
        if len(types) != 1:
            raise ValueError(f"unsupported type list {kind}")
        if len(types) < len(kind):
            out["nullable"] = True
        kind = types[0]
    if "const" in node:
        out["enum"] = [node["const"]]
        kind = kind or "string"
    if kind is None and "enum" in node:
        kind = "string"
    if kind is not None:
        if kind not in _TYPES:
            raise ValueError(f"unsupported type {kind}")
        out["type"] = _TYPES[kind]
    for key in _KEPT:
        if key in node:
            out[key] = node[key]
    if "properties" in node:
        properties = node["properties"]
        out["properties"] = {
            name: _convert(child, defs, seen) for name, child in properties.items()
        }
        out["propertyOrdering"] = list(properties)
    if "items" in node:
        out["items"] = _convert(node["items"], defs, seen)
    return out


# --- The response ---------------------------------------------------------------------------


def to_response(body: Mapping[str, Any], request: ModelRequest, duration_ms: int) -> ModelResponse:
    """A generateContent answer as ModelResponse. Thought parts carry no values and are left
    out; no candidate (the prompt was blocked) is a refusal. Usage as Claude counts it:
    input without the cached part, output with the thinking (both are billed as output)."""
    candidates = body.get("candidates") or []
    candidate = candidates[0] if candidates else {}
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(
        part["text"]
        for part in parts
        if isinstance(part.get("text"), str) and not part.get("thought")
    )
    stop = _FINISH.get(candidate.get("finishReason"), REFUSAL) if candidate else REFUSAL
    usage = body.get("usageMetadata") or {}
    prompt = _count(usage, "promptTokenCount")
    cached = _count(usage, "cachedContentTokenCount")
    output = _count(usage, "candidatesTokenCount")
    thoughts = _count(usage, "thoughtsTokenCount")
    version = body.get("modelVersion")
    model = f"{MODEL_PREFIX}{version}" if isinstance(version, str) and version else request.model
    if request.job is AiJob.EXTRACT:
        # Only the rebuilt lines are ever kept: a cut-off or refused extract's partial JSON
        # (its quotes may hold identifiers the line scrubs never read) gives no text at all.
        blocks = (
            quoted_blocks(text, request.fields, document_pages(request)) if stop == END_TURN else []
        )
    else:
        blocks = [CitedTextBlock(text=text)] if text else []
    return ModelResponse(
        model=model,
        blocks=blocks,
        stop_reason=stop,
        input_tokens=None if prompt is None else prompt - (cached or 0),
        output_tokens=None
        if output is None and thoughts is None
        else (output or 0) + (thoughts or 0),
        cache_read_tokens=cached or 0,
        inference_geo=INFERENCE_GEO,
        duration_ms=duration_ms,
        request_id=body.get("responseId") if isinstance(body.get("responseId"), str) else None,
    )


def well_shaped(answer: Any) -> bool:
    """Whether a 200 answer has the shape to_response reads (an object; candidates a list of
    objects, each one's content an object with a list of object parts and a text finish
    reason; usageMetadata an object). Any other is a broken answer, sent again (retryable)."""

    def optional(value: Any, kind: type) -> bool:
        return value is None or isinstance(value, kind)

    if not isinstance(answer, dict) or not optional(answer.get("usageMetadata"), dict):
        return False
    candidates = answer.get("candidates")
    if not optional(candidates, list):
        return False
    for candidate in candidates or []:
        if not isinstance(candidate, dict) or not optional(candidate.get("finishReason"), str):
            return False
        content = candidate.get("content")
        if not optional(content, dict):
            return False
        parts = (content or {}).get("parts")
        if not optional(parts, list) or not all(isinstance(p, dict) for p in parts or []):
            return False
    return True


def _count(usage: Mapping[str, Any], key: str) -> int | None:
    value = usage.get(key)
    return value if isinstance(value, int) and value >= 0 else None


def document_pages(request: ModelRequest) -> list[str]:
    """The text layer per page of the request's PDF (the chunk sent, so page 1 is the
    chunk's first); empty for an image or a PDF without text, whose quotes can never be
    found (as Claude cites no image and no PDF without a text layer)."""
    from hausbuch.services.bank.card_pdf import pdf_pages  # the reader the job uses

    for block in request.content:
        source = block.get("source") if block.get("type") == "document" else None
        if source and source.get("media_type") == PDF and source.get("type") == "base64":
            try:
                data = base64.standard_b64decode(source["data"])
            except ValueError:
                return []
            return pdf_pages(data) or []
    return []


def quoted_blocks(text: str, fields: Sequence[str], pages: Sequence[str]) -> list[CitedTextBlock]:
    """The JSON answer of the extract request as the blocks of a cited Claude answer (as
    ai.fake.cited_response builds them): per entry an uncited `field: ` block and its value,
    citing only a quote found on the page it names, and then as the page's own whole lines
    that hold it (rules.quote_check.quote_lines). A value's line breaks
    become spaces (one line per field). An answer that is no JSON of the schema's shape gives
    no blocks, so the job finds no field and sends it again (ai.unparsable); its text is then
    not stored either."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    entries = data.get("fields") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    blocks: list[CitedTextBlock] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key, value = entry.get("field"), entry.get("value")
        if not isinstance(key, str) or not key or (fields and key not in fields):
            continue
        value = " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""
        prefix = ("\n" if blocks else "") + f"{key}: "
        quote, page = entry.get("quote"), entry.get("page")
        found = (
            quote_lines(quote, page, pages)
            if isinstance(quote, str) and isinstance(page, int) and not isinstance(page, bool)
            else None
        )
        if value and found:
            # the page's own lines, never the model's string (rules.quote_check)
            citation = PageCitation(
                cited_text=found, start_page_number=page, end_page_number=page + 1
            )
            blocks.append(CitedTextBlock(text=prefix))
            blocks.append(CitedTextBlock(text=value, citations=[citation]))
        else:
            blocks.append(CitedTextBlock(text=prefix + value))
    return blocks


# --- Errors ---------------------------------------------------------------------------------

# 13 Dec 2026: minutes after the API was enabled some calls answered 403 with this text; the
# billing account becomes eligible shortly after, so it is a provider not (yet) reachable,
# never refused access.
BILLING_PROPAGATION = "eligible paid billing account"
# Best effort, unverified: what a paused or exhausted budget says. The spend cap's own answer
# was not seen; a disabled billing account and a daily quota are Google's documented forms.
_LIMIT_REASONS = frozenset({"BILLING_DISABLED"})
_LIMIT_WORDS = ("spend cap", "spending cap", "spending limit", "budget", "billing is disabled")
_DAILY_QUOTA = ("per day", "per_day", "perday")


def call_error(status: int, body: Any, duration_ms: int) -> ModelCallError:
    """An error answer as ModelCallError (the jobs' retry table and the AI health read it):

    - 429: retryable (per-minute quota, shared capacity), `limit` when the body says a spend
      cap, a disabled billing account or a daily quota;
    - 403 saying the billing account is not eligible yet: retryable (not reachable yet), never
      refused access; 403 with a disabled billing account: the limit; any other 401 or 403:
      refused access;
    - 408 and every 5xx: retryable; any other 4xx (a 400 for a request Gemini rejects, a 404
      for a model the region does not serve): terminal.
    """
    error = _error_of(body)
    message = error.get("message") if isinstance(error.get("message"), str) else ""
    limit = limit_reached(status, error)
    if status == 403 and BILLING_PROPAGATION in message.lower():
        retryable = True
    else:
        retryable = status in (408, 429) or status >= 500
    return ModelCallError(retryable=retryable, status=status, duration_ms=duration_ms, limit=limit)


def limit_reached(status: int, error: Mapping[str, Any]) -> bool:
    """Whether the error says the money or the quota ran out (best effort, see call_error)."""
    if status not in (403, 429):
        return False
    message = error.get("message") if isinstance(error.get("message"), str) else ""
    folded = message.lower()
    if BILLING_PROPAGATION in folded:
        return False
    reasons = {
        detail.get("reason") for detail in error.get("details") or [] if isinstance(detail, dict)
    }
    if reasons & _LIMIT_REASONS or any(word in folded for word in _LIMIT_WORDS):
        return True
    return status == 429 and "quota" in folded and any(day in folded for day in _DAILY_QUOTA)


def _error_of(body: Any) -> Mapping[str, Any]:
    if isinstance(body, list) and body:  # some Google front ends wrap the error in a list
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, dict) else {}


# --- The client -----------------------------------------------------------------------------

# (url, json body, headers, timeout in seconds) -> (HTTP status, decoded JSON body or None).
# Raises TimeoutError or ConnectionError when no answer came.
Transport = Callable[[str, dict[str, Any], dict[str, str], float], tuple[int, Any]]
# () -> (access token, the credentials' project or None, their quota project or None).
TokenSource = Callable[[], tuple[str, str | None, str | None]]


class CredentialsError(Exception):
    """No token: `retryable` when the token server could not be reached."""

    def __init__(self, *, retryable: bool) -> None:
        super().__init__("no Google credentials")
        self.retryable = retryable


class GeminiVertexClient:
    """ModelClient on Vertex AI's generateContent (see the module docstring)."""

    provider = GEMINI_VERTEX

    def __init__(
        self,
        settings: Settings,
        *,
        transport: Transport | None = None,
        tokens: TokenSource | None = None,
    ) -> None:
        self._settings = settings
        self._timeout_s = float(settings.ai_timeout_s)
        self._transport = transport or _requests_transport()
        self._tokens = tokens or AdcTokens()

    def __repr__(self) -> str:
        return "GeminiVertexClient()"

    def prepare(self, request: ModelRequest) -> ModelRequest:
        return prepare(request, self._settings)

    def url(self, project: str, model: str) -> str:
        location = self._settings.gemini_location
        host = (
            "aiplatform.eu.rep.googleapis.com"
            if location == "eu"
            else f"{location}-aiplatform.googleapis.com"
        )
        name = model.removeprefix(MODEL_PREFIX)
        return (
            f"https://{host}/v1/projects/{project}/locations/{location}"
            f"/publishers/google/models/{name}:generateContent"
        )

    def send(self, request: ModelRequest) -> ModelResponse:
        request = self.prepare(request)
        started = time.monotonic()
        status, answer = self.call(request)
        duration_ms = _elapsed_ms(started)
        if status != 200:
            raise call_error(status, answer, duration_ms)
        if not well_shaped(answer):
            raise ModelCallError(retryable=True, status=status, duration_ms=duration_ms)
        return to_response(answer, request, duration_ms)

    def call(self, request: ModelRequest) -> tuple[int, Any]:
        """One generateContent call of a prepared request: (HTTP status, the decoded body).
        `send` maps it; the eval's --probe prints Google's own error from it. Raises
        ModelCallError when there is no token, no project, or no answer."""
        started = time.monotonic()
        try:
            token, adc_project, quota_project = self._tokens()
        except CredentialsError as exc:
            # No credentials, or the token was refused: the access (401); the token server
            # not reached: retryable, no status.
            raise ModelCallError(
                retryable=exc.retryable,
                status=None if exc.retryable else 401,
                duration_ms=_elapsed_ms(started),
            ) from None
        project = self._settings.gemini_project or adc_project
        if not project:
            raise ModelCallError(retryable=False, status=None, duration_ms=_elapsed_ms(started))
        body = request.body()
        body.pop("model")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if quota_project:  # a person's own credentials bill a quota project (local evals)
            headers["x-goog-user-project"] = quota_project
        timeout = request.timeout_s or self._timeout_s
        try:
            return self._transport(self.url(project, request.model), body, headers, timeout)
        except (TimeoutError, ConnectionError):
            raise ModelCallError(
                retryable=True, status=None, duration_ms=_elapsed_ms(started)
            ) from None


class AdcTokens:
    """Application Default Credentials (the VM's service account through the metadata
    server; locally `gcloud auth application-default login`), loaded on first use and
    refreshed under a lock when expired."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._credentials: Any = None
        self._project: str | None = None

    def __call__(self) -> tuple[str, str | None, str | None]:
        import google.auth
        import google.auth.exceptions
        from google.auth.transport.requests import Request

        with self._lock:
            try:
                if self._credentials is None:
                    self._credentials, self._project = google.auth.default(scopes=[CLOUD_PLATFORM])
                if not self._credentials.valid:
                    self._credentials.refresh(Request())
            except google.auth.exceptions.TransportError:
                raise CredentialsError(retryable=True) from None
            except google.auth.exceptions.RefreshError as exc:
                raise CredentialsError(retryable=bool(getattr(exc, "retryable", False))) from None
            except google.auth.exceptions.GoogleAuthError:
                raise CredentialsError(retryable=False) from None
            quota = getattr(self._credentials, "quota_project_id", None)
            return self._credentials.token, self._project, quota


def _requests_transport() -> Transport:
    """One `requests.post` per call: no shared session, since one client serves every job
    thread (a call takes seconds, so a new connection per call costs nothing that matters)."""
    import requests

    def post(
        url: str, body: dict[str, Any], headers: dict[str, str], timeout: float
    ) -> tuple[int, Any]:
        try:
            response = requests.post(url, json=body, headers=headers, timeout=timeout)
        except requests.Timeout:
            raise TimeoutError from None
        except requests.RequestException:
            raise ConnectionError from None
        try:
            answer = response.json()
        except ValueError:
            answer = None
        return response.status_code, answer

    return post


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.monotonic() - started) * 1000))

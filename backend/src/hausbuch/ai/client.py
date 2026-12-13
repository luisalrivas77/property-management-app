"""The model client: one request in, one response out (phase-2.md §5, §11.2).

ModelClient is the seam a second provider implements (phase 10 §7.59 1, D666): Claude through
the official `anthropic` SDK (AnthropicModelClient, here) and Gemini on Vertex AI in the EU
(ai.gemini.GeminiVertexClient, D667). Everything above the client (prompts, gating, parsing,
provenance) is shared. The request builders (ai.requests) write a request in the Messages API's
shape with a tier (classify, extract, hard); the client's `prepare` turns it into the request
its provider is sent (for Claude: unchanged), before it is sent and recorded, so ai_call holds
the provider's model and the hash of the body that was really sent.

A request is the Messages API body itself (ModelRequest.body()), so its SHA-256 is what
ai_call.input_sha256 stores; it is sent with its system prompt marked for prompt caching
(`cached`, D194), which changes the price, not the input. The API key travels in a header,
never in the body: the hash, the ai_call row and every log line are free of it by
construction. Errors are mapped to ModelCallError carrying only the status, a retryable flag
and the request id; the SDK's own exception (whose message quotes the response body) is
never chained, logged or stored.
"""

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import anthropic

from hausbuch.schemas.ai import AiJob, AiProvider, CitedTextBlock, PageCitation
from hausbuch.settings import Settings

# Error codes this layer produces (the job adds the gate and parse codes). Stable API
# contract, like rules.errors codes; the frontend maps them to German text.
API_ERROR = "ai.api_error"  # a 4xx the API will answer the same way again (not 429)
UNAVAILABLE = "ai.unavailable"  # 429 / 5xx / 529 / network, and the retries ran out

# The providers a workspace can use, one at a time (phase 10 §7.59 1, D666): one ModelClient
# implementation each and one entry in ai.per_workspace's factory table.
ANTHROPIC = AiProvider.ANTHROPIC.value
GEMINI_VERTEX = AiProvider.GEMINI_VERTEX.value  # Vertex AI, EU endpoint (§7.59 2, D667)

# Which of the configured models a request is for: the small one (classify, judge, explain,
# a household line's first try), the middle one (extract, a rental line's first try, a
# household line's retry) or the hard one (an ambiguous rental line's retry, D17). Each
# provider maps it to its own model.
Tier = Literal["classify", "extract", "hard"]


def tier_model(provider: str, settings: Settings, tier: Tier) -> str:
    """The model `provider` answers `tier` with, as ai_call.model and an event's actor name it:
    Claude's id as configured (HAUSBUCH_AI_MODEL_*); Gemini's qualified by the provider
    (`gemini_vertex/gemini-4-hydrogen`, HAUSBUCH_GEMINI_MODEL_*), so a decision says which
    provider made it (D666). Any other provider (a test's fake client) counts as Claude."""
    if provider == GEMINI_VERTEX:
        model = {
            "classify": settings.gemini_model_classify,
            "extract": settings.gemini_model_extract,
            "hard": settings.gemini_model_hard,
        }[tier]
        return f"{GEMINI_VERTEX}/{model}"
    return {
        "classify": settings.ai_model_classify,
        "extract": settings.ai_model_extract,
        "hard": settings.ai_model_hard,
    }[tier]


@dataclass(frozen=True)
class ModelRequest:
    """One Messages API request, plus what provenance needs to know about it."""

    job: AiJob
    model: str
    prompt_version: str
    system: str
    content: list[dict[str, Any]]  # the user turn's content blocks (document first)
    max_tokens: int
    inference_geo: str | None = None
    thinking: dict[str, Any] | None = None
    effort: str | None = None
    output_schema: dict[str, Any] | None = None  # JSON schema for structured output
    # A longer wait than the client's for this one request (the extract retry after a
    # max_tokens stop). Transport only: not in body(), so it never changes input_sha256.
    timeout_s: float | None = None
    # Phase 10 §7.59 (D666, D667). None of these is in Claude's body(), so no Claude request
    # hash (and no recorded eval) changes: the tier the model was picked for, the extract
    # request's field keys (the Gemini route asks them as JSON with a page and a quote,
    # D667), and the provider whose shape body() writes (set by the client's prepare).
    tier: Tier = "classify"
    fields: tuple[str, ...] = ()
    provider: str = ANTHROPIC

    def body(self) -> dict[str, Any]:
        """The request body as the provider takes it: for Claude the keyword arguments of
        messages.create; for Gemini the generateContent body with the model beside it
        (ai.gemini.request_body). Never holds a key or a token."""
        if self.provider == GEMINI_VERTEX:
            from .gemini import request_body  # ai.gemini imports this module

            return request_body(self)
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self.system,
            "messages": [{"role": "user", "content": self.content}],
        }
        output_config: dict[str, Any] = {}
        if self.effort is not None:
            output_config["effort"] = self.effort
        if self.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": self.output_schema}
        if output_config:
            body["output_config"] = output_config
        if self.thinking is not None:
            body["thinking"] = self.thinking
        if self.inference_geo is not None:
            body["inference_geo"] = self.inference_geo
        return body

    def sha256(self) -> bytes:
        """SHA-256 of the canonical JSON of body() (sorted keys, compact): ai_call.input_sha256.
        Equal requests hash equal, so replays and evals can compare them."""
        canonical = json.dumps(
            self.body(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(canonical.encode("utf-8")).digest()


@dataclass(frozen=True)
class ModelResponse:
    """What the job needs from a response: the text blocks with their page citations, why it
    stopped, and the usage numbers ai_call records."""

    model: str
    blocks: list[CitedTextBlock]
    stop_reason: str | None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    inference_geo: str | None = None
    duration_ms: int = 0
    request_id: str | None = field(default=None, compare=False)

    @property
    def text(self) -> str:
        return "".join(block.text for block in self.blocks)


class ModelCallError(Exception):
    """The request did not produce a response. The message is fixed text: never the SDK's
    exception message, which quotes the response body."""

    def __init__(
        self,
        *,
        retryable: bool,
        status: int | None,
        request_id: str | None = None,
        duration_ms: int = 0,
        limit: bool = False,
    ) -> None:
        kind = "retryable" if retryable else "terminal"
        super().__init__(f"model call failed ({kind}, status {status})")
        self.retryable = retryable
        self.status = status
        self.request_id = request_id
        self.duration_ms = duration_ms
        # The workspace's spend limit is reached (spend_limit_reached); read from the
        # answer's error body, which is never kept.
        self.limit = limit

    @property
    def error_code(self) -> str:
        return UNAVAILABLE if self.retryable else API_ERROR


class ModelClient(Protocol):
    """Sends one request. Implementations do not retry: the job's retry table (§5.1) is the
    only retry policy, so attempts and their provenance rows stay countable. `provider` names
    the provider the client calls (ANTHROPIC, GEMINI_VERTEX; D666); a failure is a
    ModelCallError whatever the provider, so the jobs and the AI health (D668) read every
    provider the same way. `prepare` turns a request as the builders write it into the one
    this provider is sent; the jobs send and record the prepared request."""

    provider: str

    def prepare(self, request: ModelRequest) -> ModelRequest: ...

    def send(self, request: ModelRequest) -> ModelResponse: ...


class AnthropicModelClient:
    """ModelClient on the first-party Claude API through the official SDK."""

    provider = ANTHROPIC

    def __init__(self, api_key: str, *, timeout_s: float) -> None:
        if not api_key:
            raise ValueError("an API key is required")
        # max_retries=0: the SDK would otherwise retry 408/409/429/5xx itself, stacking a
        # second, invisible retry policy under §5.1's.
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout_s, max_retries=0)

    def __repr__(self) -> str:  # never show the client (it holds the key)
        return "AnthropicModelClient()"

    def prepare(self, request: ModelRequest) -> ModelRequest:
        """The builders write Claude's shape: sent as it is."""
        return request

    def send(self, request: ModelRequest) -> ModelResponse:
        started = time.monotonic()
        try:
            extra: dict[str, Any] = {}
            if request.timeout_s is not None:
                extra["timeout"] = request.timeout_s
            message = self._client.messages.create(**cached(request.body()), **extra)
        except (anthropic.RateLimitError, anthropic.InternalServerError) as exc:
            # 429, and every 5xx including 529 overloaded.
            raise ModelCallError(
                retryable=True,
                status=exc.status_code,
                request_id=exc.request_id,
                duration_ms=_elapsed_ms(started),
                limit=spend_limit_reached(exc.status_code, exc.body),
            ) from None
        except anthropic.APIStatusError as exc:
            # Any other 4xx: the same request gets the same answer, so never retried.
            raise ModelCallError(
                retryable=False,
                status=exc.status_code,
                request_id=exc.request_id,
                duration_ms=_elapsed_ms(started),
                limit=spend_limit_reached(exc.status_code, exc.body),
            ) from None
        except anthropic.APIConnectionError:  # includes APITimeoutError
            raise ModelCallError(
                retryable=True, status=None, duration_ms=_elapsed_ms(started)
            ) from None
        return message_to_response(message, _elapsed_ms(started))


SPEND_LIMIT_MESSAGE = "You have reached your specified workspace API usage limits"
SPEND_LIMIT_CODE = "enforced_spend_limit_reached"


def spend_limit_reached(status: int | None, body: object) -> bool:
    """Whether an error answer says the workspace's spend limit is reached: a 400
    invalid_request_error whose message starts with SPEND_LIMIT_MESSAGE, or a 429 whose
    error.details.error_code is SPEND_LIMIT_CODE (platform.claude.com/docs/en/api/rate-limits,
    read 19 Nov 2026). Only these two fields are read; the body is never kept or logged."""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return False
    if status == 400:
        message = error.get("message")
        return error.get("type") == "invalid_request_error" and (
            isinstance(message, str) and message.startswith(SPEND_LIMIT_MESSAGE)
        )
    if status == 429:
        details = error.get("details")
        return isinstance(details, dict) and details.get("error_code") == SPEND_LIMIT_CODE
    return False


def cached(body: dict[str, Any]) -> dict[str, Any]:
    """The body as sent: the system prompt as one text block marked for prompt caching (D194).
    The prompt is the same for every call of a job, so a run of many lines reads it from the
    cache at a tenth of the input price instead of paying for it each time; a prompt shorter
    than the model's minimum is simply not cached. The marker is a transport detail, not
    input: ai_call.input_sha256 stays the hash of body(), so recorded evals and replays keep
    matching."""
    system = body.get("system")
    if not isinstance(system, str) or not system:
        return body
    return {
        **body,
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
    }


def message_to_response(message: Any, duration_ms: int) -> ModelResponse:
    blocks: list[CitedTextBlock] = []
    for block in message.content:
        if block.type != "text":
            continue  # thinking blocks carry no values
        citations = [
            PageCitation(
                cited_text=c.cited_text,
                document_index=c.document_index,
                document_title=c.document_title,
                start_page_number=c.start_page_number,
                end_page_number=c.end_page_number,
            )
            for c in (block.citations or [])
            if c.type == "page_location"
        ]
        blocks.append(CitedTextBlock(text=block.text, citations=citations))
    usage = message.usage
    return ModelResponse(
        model=message.model,
        blocks=blocks,
        stop_reason=message.stop_reason,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens,
        inference_geo=usage.inference_geo,
        duration_ms=duration_ms,
        request_id=getattr(message, "_request_id", None),
    )


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.monotonic() - started) * 1000))

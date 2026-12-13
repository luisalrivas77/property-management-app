"""A workspace on Gemini (phase 10 §7.59 1–2, D666, D667), end to end through the document_read
job: the worker resolves the workspace's provider, the Gemini client (with a scripted transport,
no network) is sent the prepared requests, and each ai_call row names the provider-qualified
model, the EU and the hash of the body Gemini was sent; the extracted values whose quote is on
their page are cited, one whose quote is not goes to review. SYNTHETIC answers."""

import dataclasses
import hashlib
import io
import json

import pytest
from db.test_jobs_document_read import _calls, _run, recorder, setup  # noqa: F401  (fixtures)
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import update

from hausbuch.ai.gemini import GeminiVertexClient
from hausbuch.ai.per_workspace import WorkspaceModelClients
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import workspace as workspace_table

pytestmark = pytest.mark.db

LINES = ["Notar Dr. Beispiel, Musterstr. 1", "Rechnung Notar", "Gesamtbetrag 1.234,56 EUR"]


def _invoice_pdf() -> bytes:
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4)
    for y, line in zip((800, 780, 760), LINES, strict=True):
        pdf.drawString(60, y, line)
    pdf.showPage()
    pdf.save()
    return out.getvalue()


def _answer(payload) -> dict:
    return {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": json.dumps(payload)}]},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {"promptTokenCount": 2000, "candidatesTokenCount": 50},
        "modelVersion": "gemini-4-hydrogen",
        "responseId": "synthetic",
    }


CLASSIFY = {
    "type": "invoice",
    "subtype": None,
    "contains_tenant_data": False,
    "language": "de",
    "confidence": "high",
}
EXTRACT = {
    "fields": [
        {"field": "title", "value": "Rechnung Notar", "page": 1, "quote": "Rechnung Notar"},
        {"field": "sender", "value": "Notar Dr. Beispiel", "page": 1,
         "quote": "Notar Dr. Beispiel, Musterstr. 1"},
        # the figure is right but the quote is not on the page: to review
        {"field": "amount_total", "value": "1.234,56 EUR", "page": 1,
         "quote": "Summe 1.234,56 EUR"},
        {"field": "due_on", "value": "unbekannt", "page": 0, "quote": ""},
    ]
}  # fmt: skip


class _Gemini:
    """Builds the Gemini client with a transport answering the classify and extract bodies."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.answers = [_answer(CLASSIFY), _answer(EXTRACT)]
        self.built = 0

    def __call__(self, settings):
        self.built += 1

        def transport(url, body, headers, timeout):
            assert "/locations/eu/" in url and url.startswith("https://aiplatform.eu.rep.")
            self.sent.append(body)
            return 200, self.answers.pop(0)

        return GeminiVertexClient(settings, transport=transport, tokens=lambda: ("t", "proj-1"))


def _no_claude(key):
    raise AssertionError("a Gemini workspace never builds Claude's client")


def test_a_gemini_workspace_reads_through_gemini_and_records_it(
    setup,  # noqa: F811
    recorder,  # noqa: F811
    app_engine,
):
    deps, ws, doc, proposal = setup(_invoice_pdf(), None, anthropic_api_key=None)
    with workspace_transaction(app_engine, ws) as conn:
        conn.execute(
            update(workspace_table)
            .where(workspace_table.c.id == ws)
            .values(ai_provider="gemini_vertex")
        )
    gemini = _Gemini()
    deps = dataclasses.replace(
        deps,
        model_client=None,
        model_clients=WorkspaceModelClients(deps.settings, _no_claude, gemini_factory=gemini),
    )
    _run(deps, ws, doc, proposal)

    assert len(gemini.sent) == 2 and gemini.built == 1
    classify_row, extract_row = sorted(_calls(app_engine, ws, doc), key=lambda r: r.job)
    for row in (classify_row, extract_row):
        assert row.model == "gemini_vertex/gemini-4-hydrogen"
        assert row.inference_geo == "eu"
        assert row.error_code is None
    # the hash is of the body Gemini was sent plus its model (ModelRequest.sha256), not Claude's
    sent = {**gemini.sent[1], "model": "gemini_vertex/gemini-4-hydrogen"}
    canonical = json.dumps(sent, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert bytes(extract_row.input_sha256) == hashlib.sha256(canonical.encode()).digest()
    assert extract_row.raw_text.splitlines()[0] == "title: Rechnung Notar"
    assert "quote" not in extract_row.raw_text

    [(ctx, _, result)] = recorder.results
    assert ctx.actor.actor_id == "gemini_vertex/gemini-4-hydrogen"
    values = result["values"]
    assert values["sender"].confidence == "high" and values["sender"].source.page == 1
    assert values["amount_total"].source is None and values["amount_total"].confidence == "low"

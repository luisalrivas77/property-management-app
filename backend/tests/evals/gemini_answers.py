"""Scripted Gemini answers for the synthetic eval documents (phase 10 §7.59 2, D667).

SYNTHETIC, built from each document's own text like recordings.synthetic_recording: never
output of the model. A GeminiVertexClient with a transport that answers one scripted body and a
token source that needs no credentials.
"""

import json

from make_docs import Doc
from recordings import _find

from hausbuch.ai.gemini import GeminiVertexClient
from hausbuch.settings import Settings


def _body(text: str) -> dict:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 0, "candidatesTokenCount": 0},
        "modelVersion": "gemini-synthetic",
        "responseId": "synthetic",
    }


def classify_answer(doc: Doc) -> dict:
    return _body(
        json.dumps(
            {
                "type": doc.type,
                "subtype": doc.subtype,
                "contains_tenant_data": doc.contains_tenant_data,
                "language": "de",
                "confidence": "high",
            }
        )
    )


def extract_answer(
    doc: Doc, as_written: dict[str, str], *, whole_pages: bool = False, page_shift: int = 0
) -> dict:
    """Each field as written, with the page and line that state it as the quote (the whole
    page with `whole_pages`; another page with `page_shift`); a value the document does not
    print gets page 0 and no quote."""
    entries = []
    for key, written in as_written.items():
        found = _find(doc, written)
        if found is None:
            entries.append({"field": key, "value": written, "page": 0, "quote": ""})
            continue
        page, line = found
        quote = "\n".join(doc.pages[page - 1]) if whole_pages else line
        entries.append({"field": key, "value": written, "page": page + page_shift, "quote": quote})
    return _body(json.dumps({"fields": entries}, ensure_ascii=False))


def scripted_client(settings: Settings, answer: dict) -> GeminiVertexClient:
    def transport(url, body, headers, timeout):
        return 200, answer

    return GeminiVertexClient(
        settings, transport=transport, tokens=lambda: ("synthetic-token", "synthetic", None)
    )

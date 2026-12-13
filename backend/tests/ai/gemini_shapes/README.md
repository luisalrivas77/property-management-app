# Gemini answer shapes (phase 10 §7.59 2, D667)

The JSON answers `test_gemini.py` maps, one per file. None is a recording of the live API: the
build made no call (Luis makes them). They are written in the shapes Vertex AI documents for
`generateContent` and its errors (`candidates[].content.parts[]`, `finishReason`,
`usageMetadata`, `modelVersion`, `responseId`; `error.code/message/status/details`), and
`max_tokens.json` follows what Luis saw on 13 Dec 2026 from Gemini 4 Hydrogen: 20 output tokens
spent on thinking, no text, `finishReason` MAX_TOKENS and a `continuationToken` (its place in
the answer was not noted; the client ignores it either way). `error_403_billing.json` carries
the text Luis saw minutes after enabling the API. Replace a file with a real answer when one is
at hand; the tests read only the fields named above.

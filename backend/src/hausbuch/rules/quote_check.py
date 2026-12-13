"""Whether a quote the model gave for a value occurs on the page it named (phase 10 §7.59 2,
D667).

Gemini has no citations: on that route the extract answer gives each value with its page and
the exact passage it was read from, and this check stands in for the API's citation. A value
whose quote is found on its page keeps the quote as its source, and the usual checks then run
on it (rules.extraction_parse: cited, value_in_quote, validates); one whose quote is not found
carries no source and so comes out low-confidence, the review path of D15.

The page text is the PDF's own text layer (pypdf, the one the job already reads), which differs
from what a model reads off the page image in spacing and line breaks only. So both sides are
compared without whitespace, after Unicode compatibility folding (NFKC), with soft hyphens
removed, every dash written as `-`, and case folded; a word hyphenated across a line break
(`Kauf-` / `vertrag`) also matches its joined form. Nothing else is forgiven: a quote with a
different digit or word fails. An empty quote, a page number outside the document and a page
without text all fail. Pure: no I/O.
"""

import re
import unicodedata
from collections.abc import Sequence

_SOFT_HYPHEN = "­"
# Hyphen, non-breaking hyphen, figure dash, en dash, em dash, minus sign.
_DASHES = re.compile("[‐‑‒–—−]")
_WHITESPACE = re.compile(r"\s+")
# A hyphen at a line's end, the word going on in the next line.
_LINE_BREAK_HYPHEN = re.compile(r"-[ \t]*\r?\n\s*")


def normalized(text: str) -> str:
    """`text` as the comparison sees it (see the module docstring)."""
    folded = unicodedata.normalize("NFKC", text).replace(_SOFT_HYPHEN, "")
    folded = _DASHES.sub("-", folded)
    return _WHITESPACE.sub("", folded).casefold()


def quote_on_page(quote: str, page: int, pages: Sequence[str]) -> bool:
    """Whether `quote` occurs on page `page` (1-based) of `pages`, the document's text per
    page."""
    needle = normalized(quote)
    if not needle or not 1 <= page <= len(pages):
        return False
    text = _DASHES.sub("-", unicodedata.normalize("NFKC", pages[page - 1]))
    if needle in normalized(text):
        return True
    return needle in normalized(_LINE_BREAK_HYPHEN.sub("", text))

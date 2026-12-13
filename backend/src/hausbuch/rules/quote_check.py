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
(`Kauf-` / `vertrag`) also matches its joined form. NFKC never makes a digit of what is no
decimal digit (a superscript `²`, a circled `①`, a fraction `½` stay as printed), so a
footnote mark read as a digit (`Kaltmiete² 850,00` as `2850,00`) is not found. Nothing else is
forgiven: a quote with a different digit or word fails. An empty quote, a page number outside
the document and a page without text all fail.

A quote found is kept as the page's own text: the whole lines its match covers, with the
document's line breaks (`quote_lines`), never the model's string, so every reader of a
citation's quote (rules.extraction_parse's value-in-quote check, the Wirtschaftsplan's
`printed_passable` reading a line's „nicht umlagefähig“) sees the document's text, as with
Claude's citations. Pure: no I/O.
"""

import re
import unicodedata
from collections.abc import Sequence

_SOFT_HYPHEN = "\u00ad"
# Hyphen, non-breaking hyphen, figure dash, en dash, em dash, minus sign (written as `-`).
_DASHES = re.compile("[\u2010\u2011\u2012\u2013\u2014\u2212]")
_WHITESPACE = re.compile(r"\s+")
# A hyphen (any dash) at a line's end, the word going on in the next line.
_LINE_BREAK_HYPHEN = re.compile("[-\u2010\u2011\u2012\u2013\u2014\u2212][ \t]*\r?\n\\s*")


def _clusters(text: str) -> list[tuple[int, str]]:
    """(start, characters) per base character with the combining marks after it, so a
    decomposed umlaut folds as one."""
    out: list[tuple[int, str]] = []
    for i, char in enumerate(text):
        if out and unicodedata.combining(char):
            out[-1] = (out[-1][0], out[-1][1] + char)
        else:
            out.append((i, char))
    return out


def _fold(cluster: str) -> str:
    folded = unicodedata.normalize("NFKC", cluster)
    if folded != cluster and any(c.isdigit() for c in folded) and not cluster[0].isdecimal():
        folded = cluster  # „²“, „①“, „½“: never a digit (full-width digits do fold)
    folded = _DASHES.sub("-", folded.replace(_SOFT_HYPHEN, ""))
    return _WHITESPACE.sub("", folded).casefold()


def _mapped(text: str, skipped: Sequence[tuple[int, int]] = ()) -> tuple[str, list[int]]:
    """`text` folded (see the module docstring) and, per folded character, the index in
    `text` it came from; characters inside a `skipped` span are left out."""
    out: list[str] = []
    index: list[int] = []
    for start, cluster in _clusters(text):
        if any(a <= start < b for a, b in skipped):
            continue
        for char in _fold(cluster):
            out.append(char)
            index.append(start)
    return "".join(out), index


def normalized(text: str) -> str:
    """`text` as the comparison sees it (see the module docstring)."""
    return _mapped(text)[0]


def quote_lines(quote: str, page: int, pages: Sequence[str]) -> str | None:
    """The whole lines of page `page` (1-based) of `pages`, the document's text per page,
    that hold `quote`, as the page prints them (line breaks kept, each line's end trimmed);
    None when the quote is not on that page."""
    needle = normalized(quote)
    if not needle or not 1 <= page <= len(pages):
        return None
    text = pages[page - 1]
    joined = [m.span() for m in _LINE_BREAK_HYPHEN.finditer(text)]
    for skipped in ([], joined) if joined else ([],):
        haystack, index = _mapped(text, skipped)
        at = haystack.find(needle)
        if at < 0:
            continue
        first = text.rfind("\n", 0, index[at]) + 1
        last = text.find("\n", index[at + len(needle) - 1])
        lines = text[first : len(text) if last < 0 else last].splitlines()
        return "\n".join(line.rstrip() for line in lines)
    return None


def quote_on_page(quote: str, page: int, pages: Sequence[str]) -> bool:
    """Whether `quote` occurs on page `page` (1-based) of `pages`."""
    return quote_lines(quote, page, pages) is not None

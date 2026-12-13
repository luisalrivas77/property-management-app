How to answer: this replaces the line format above. Answer with one JSON object in the given
schema, with exactly one entry in `fields` per listed field, in the listed order:

- `field`: the field key.
- `value`: the value as one line of text, written exactly as the line format above asks
  (the document's own form, `unbekannt` when the document does not state it, `; ` between
  the values of a list). Always a string, never a number.
- `page`: the page of the attached document the value is printed on, counted from 1 for the
  first page of the attachment; 0 when the value is `unbekannt`.
- `quote`: the passage the value comes from, copied character for character from that page
  (the label and the value next to it, at most two lines); an empty string when the value is
  `unbekannt`. Never shorten, reword or correct the quote: it is checked against the page.

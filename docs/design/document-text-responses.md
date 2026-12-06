# Converted document response windows

Converted documents remain whole in the server cache. MCP tools expose a
window of that text so response size does not grow with document length.

`convert_pdf_to_markdown`, `fetch_and_convert`, `fetch_pdf_by_url`,
`fetch_patent_pdf`, `get_standard`, and `get_patent` (its `description`
section) share the `_text_window.page_text()` contract. The default page is 20,000 characters. Integer page sizes are
clamped to that ceiling, while `max_chars=null` explicitly requests the
complete remaining text for clients that can accept it.

The original content field stays stable: `markdown` for PDF and patent tools,
`full_text` for standards, and `description` for `get_patent`. Every response containing one of those fields
also carries:

- `text_offset`: the page's starting character;
- `text_returned_chars`: characters in this page;
- `text_total_chars`: characters in the complete cached document;
- `text_truncated`: whether the response omits any document text;
- `next_offset`: the next page's starting character, present only when more
  text follows.

Paging repeats the tool call with `text_offset=next_offset`. Each tool reads
the already converted Markdown, so another page does not repeat conversion.
Error and metadata-only responses contain no text pagination fields.

## Finding a string (#859)

The same six tools take `find`, a word or phrase to look for in the paged
field. It adds no fetching of its own: each tool fetches or converts exactly
as it would without `find`, and the search runs over the text that call
returns. A `find` that is empty once normalised (empty, whitespace, soft
hyphens) is a caller error, raised as an INFO `ToolError` before anything is
fetched or converted (`_text_window.require_find`).

Matching (`_text_find.find_in_text`) runs two passes over the text from
`text_offset` on:

1. Verbatim occurrences of `find`, reported with `exact: true`.
2. Occurrences after normalising both sides, reported with `exact: false`
   where they do not overlap a verbatim one, so no span is counted twice.
   Normalising removes a soft hyphen together with any whitespace after it,
   and removes a hyphen or dash that has a letter directly before it and a
   letter after it once whitespace is skipped, together with that
   whitespace (#868). A hyphen or dash with a letter or digit directly
   before it and whitespace then a digit after it keeps the dash and loses
   the whitespace. It collapses whitespace runs (no-break spaces and line
   breaks included) to one space, maps curly quotes and primes to straight
   quotes, maps every other Unicode hyphen, en or em dash and minus sign to
   `-`, and folds case.

Normalising keeps, for each character it produces, the offset of the
original character it came from, so every match is reported in offsets of the
original text, usable as `text_offset`. Matches are listed in document order;
the exact-first rule decides which pass a span belongs to, not the order of
the list. Document order is what lets an agent step through every match by
passing the previous match's `end` as `text_offset`.

The response adds:

- `find_total`: every match from `text_offset` on;
- `find_matches`: the first 20, each with `field` (the response field it is
  in), `offset`, `end`, `exact` and `context` (up to 100 characters of
  original text on each side).

With a match, the page starts up to 200 characters before the first one,
never before `text_offset`, and never more than half a page before it, so a
small `max_chars` still shows the match. `text_offset` in the response
reports where the page starts; `max_chars` applies as usual. With no match,
`find_total` is 0, `find_matches` is empty and the page is the ordinary one
from `text_offset`: "not found in this text" is an answer. A response without
the paged field (an error, a metadata-only record) carries no find fields.

`get_patent` returns `claims` whole and pages only `description`. With
`find`, the description is searched from `text_offset` and paged as above,
and `claims`, when requested, is searched whole on every call
(`_text_window.find_in_whole_field`). Claims matches follow the description
matches in `find_matches`, inside the same cap of 20, and `find_total` counts
both. Description first keeps stepping useful: claims matches repeat on every
call, while description matches move on with `text_offset`.

The hyphen rule follows what docling writes. It joins each paragraph into one
line, so a hyphen that ended a line inside it is left followed by a space
(`risk- based`, `https://www.us- cert.gov`), and a soft hyphen usually comes
followed by whitespace. Neither form shows whether the hyphen belonged to a
compound (`risk-based`) or broke a word (`communi- cation`), so the rule
removes it between letters on both sides of the match: `risk- based`,
`risk-based` and `riskbased` all normalise to `riskbased`, and
`communi- cation` to `communication`. A "letter" is `[^\W\d_]`. A hyphen or
dash next to a digit or any other non-letter is never removed, only folded
to `-`, so a sign or a range never disappears: `-5` does not match `5`, and
`2010–2020` matches `2010-2020`. Where such a dash follows a letter or digit
and whitespace then a digit follows it, the whitespace goes and the dash
stays: `M- 19-03` normalises to `m-19-03`, `27001- 2022` to `27001-2022`.
A dash with nothing or whitespace before it (`-5`, `of -5`, `x - 5`) is
left as written. What remains unmatched is a dash after a digit with a
space and a letter next (for example `3- year` against `3-year`), which neither rule
covers.

The fixtures under `tests/fixtures/docling/` hold real conversion excerpts
with these artefacts: double-spaced justified text, a sentence split at a
page break, and hyphens left with a space after them.

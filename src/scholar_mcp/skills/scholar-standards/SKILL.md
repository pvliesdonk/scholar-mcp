---
name: scholar-standards
description: Use when identifying, finding or reading technical standards (NIST, IETF, W3C, ETSI, ISO, IEC, IEEE, Common Criteria, CEN/CENELEC); covers resolving a citation to its identifier, which bodies are searched live and which from a catalogue, editions and revisions, partial answers, and full text.
metadata:
  requires-tools: resolve_standard_identifier search_standards get_standard get_sync_status search_library
---

# Standards

Standards set the requirements products are built and assessed against, and
a field's practice often lives there rather than in papers. Search them when
a question turns on what is required, specified or certified.

Three rules first:

- **A partial answer is not a complete one.** Every search_standards answer
  carries `partial`. When it is true, `failed_bodies` names the bodies that
  did not answer; search them again before saying they hold nothing.
- **An upstream error is not "no such standard".** `rate_limited` or
  `upstream_error` means the source never answered: retry later. Only
  `not_found` says the source looked and holds no such standard. From
  resolve_standard_identifier, a null `record` with a `warning` means the
  source never answered; only a null `record` without one means nothing was
  found.
- **Unfinished is not empty.** A cold catalogue or a full-text conversion
  comes back as a job handle; poll it to `completed`.

## Identify the standard

- A citation copied from a paper ("rfc9000", "nist 800-53 rev 5", "ISO
  27001:2013") goes to resolve_standard_identifier first. It returns the
  canonical identifier and body, or every candidate when the citation is
  ambiguous: pick by body and year, or ask the user.
- get_standard takes the canonical or a fuzzy identifier. A NIST SP or
  NISTIR publication is catalogued per revision, so include the revision.
- Editions and revisions differ in content. Name the edition you cite, and
  check whether a newer one has replaced it: search_standards lists the
  current edition first.

## Which bodies are searched how

- NIST, IETF, W3C and ETSI are asked live on every call.
- ISO, IEC, IEEE, Common Criteria and CEN/CENELEC come from the server's
  local catalogue, which may not hold every one of their standards.
  get_standard still fetches an ISO, IEC or IEEE standard by its identifier
  when the catalogue lacks it. The CEN catalogue holds harmonised standards
  only, so a newer or non-harmonised CEN standard answers `not_found`.
- get_sync_status shows when each catalogue was last refreshed and any
  errors from that run. Check it before reading a miss in a catalogue body
  as absence.

## Search

- For the catalogue bodies, every word of the query must occur in the
  identifier or the title, in any order; a dash in a title matches either
  dash. Each word you add narrows the search, so start with the identifier
  or two or three distinctive title words, and narrow with `body`. A zero
  from a long query says little about whether the standard exists: drop
  words before concluding it is not in the catalogue.
- For IETF and W3C, only the first `limit` matches are ranked, so raise
  `limit` when a current edition may be further down.
- Results are records, not texts. Read the standard itself before saying
  what it requires.

## Read a standard

- `fetch_full_text=true` on get_standard converts the full text, which
  takes minutes and comes back as a job. The text comes in pages: while
  the result carries `next_offset`, call again with it as `text_offset`.
- A `full_text_error` says why conversion failed; a `full_text_url`, when
  present, is a download the user can open. Neither a missing `full_text`
  nor a `full_text_error` is worth retrying.
- Many standards are sold, not published. When no text is on offer, list
  the standard as a copy to request rather than reasoning from its title.

## Copies the operator holds

A record that carries `library` is a standard the operator holds. With
`full_text_available` true, `fetch_full_text=true` converts that copy. A
`preview: true` copy is a publisher's preview, not the standard's text.
When get_standard answers `not_found` for a standard you expect the
operator to hold, search_library by its number or title words shows
whether the library lists it.

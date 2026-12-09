---
type: Reference
title: Open Library answers for missing records and rate limits
description: What status Open Library's JSON endpoints answer for a record they do not hold, and what it documents about rate limits, which decide whether a status means "not held" or "no answer".
subject_version: "Open Library API as served 2026-12-06"
valid_for: "Open Library JSON API, 2026-12-06 onward"
generated:
  by: process:researching-references
  at: 2026-12-06T18:30:00+01:00
verified:
  - by: process:researching-references
    at: 2026-12-06T18:45:00+01:00
stale_after: 2027-06-06T00:00:00+00:00
status: draft
sources:
  - id: developers-api
    title: Open Library Developers, APIs page ("Usage Guidelines", "Rate Limits")
    resource: https://openlibrary.org/developers/api
    accessed: 2026-12-06
  - id: missing-probe
    title: "Unkeyed requests for records that do not exist: /isbn/12345.json, /isbn/9799999999990.json, /works/OL999999999W.json, /books/OL999999999M.json, /authors/OL999999999A.json, /works/OL999999999W/editions.json, /subjects/zzqqxxnosuchsubject.json, /search.json?q=zzqqxxnosuchbookqq"
    resource: https://openlibrary.org/works/OL999999999W.json
    accessed: 2026-12-06
---

# Open Library answers for missing records and rate limits

`_openlibrary_client.py` reads a 404 as "Open Library does not hold this"
and a 5xx or 429 as "Open Library did not answer" (#835). That split is only
right if Open Library answers a missing record with a 404, never a 5xx. This
page records what it answers. It covers the JSON endpoints the client calls,
not the cover service or the Books API (`/api/books`).

## A record that does not exist

- `/isbn/{isbn}.json`, `/works/{id}.json`, `/books/{id}.json` and
  `/authors/{id}.json` answer 404 with `{"error": "notfound", "key": ...}`
  for an identifier that names no record. A malformed ISBN (`12345`) answers
  the same way. [observed: missing-probe, one request each, 2026-12-06]
- A well-formed ISBN that no edition carries (`9799999999990`) answers 404
  with an HTML page, not JSON. [observed: missing-probe, 2026-12-06] The
  client checks the status before parsing, so the body does not matter.
  [pins: tests/test_openlibrary_client.py::test_get_by_isbn_not_found]
- `/works/{id}/editions.json` for a missing work answers 404 with
  `{"detail": "Not Found"}`. [observed: missing-probe, 2026-12-06]
- `/subjects/{slug}.json` for an unknown subject answers 200 with a subject
  record, and `/search.json` for a query that matches nothing answers 200
  with `numFound: 0`. Neither answers 404. [observed: missing-probe,
  2026-12-06]
- No missing-record request answered 5xx. So a 5xx is not how Open Library
  says it lacks a record, and reading it as "no answer" loses no
  `not_found`. [observed: missing-probe; eight requests, one sample each, so
  an endpoint that answers 5xx only for some malformed inputs is not ruled
  out] [pins: tests/test_openlibrary_client.py::test_no_answer_raises_unavailable]

## Rate limits

- Open Library allows "1 request per second" for requests that do not
  identify themselves and "3 requests per second" for requests whose
  User-Agent carries the application name and a contact email. It asks
  callers to cache responses and warns that violations "may result in
  aggressive rate limiting or blocking", in its "Rate Limits" and "Usage
  Guidelines" sections. [source: developers-api]
- The page names no status code for a request over the limit. Whether it
  answers 429, 503 or something else is not documented here.
  [source: developers-api] The client treats both 429 and 5xx as no answer,
  so either way the caller gets a retryable error. [unverified: no
  over-limit answer has been observed]
- The server sends `scholar-mcp/0.1`, plus `(mailto:<address>)` when a
  contact email is configured. It waits 0.6 s between Open Library requests
  when the email identifies them and 1.1 s when nothing does
  (`domain.py`), so each pace stays within the limit that applies.
  [source: developers-api] Before #841 it waited 0.6 s either way, above
  the unidentified limit.

## Not covered

- What Open Library answers when it is overloaded or down. Neither case has
  been observed; #815's production failure was a connection reset, with no
  status at all.

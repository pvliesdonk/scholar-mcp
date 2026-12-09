# Book record caching

A book record is cached under two keys: its ISBN-13 and its Open Library work
ID. Both rows live 30 days. This page records what may be written to them,
because a wrong row is served for that whole time.

## Authors come from the work

An edition (`/isbn/…`, `/books/…`) names its work but not its authors'
names. The names take one request for the work and one per author.
`enrich_authors_from_work` (`_book_enrichment.py`) makes those requests, and
is best-effort: a failure leaves the record without authors rather than
failing the call.

## A failed lookup is not an empty answer

`enrich_authors_from_work` returns `False` when Open Library did not answer
the work or an author request (no response, a 5xx or a 429; see
[the Open Library reference](reference/openlibrary-error-statuses.md)). The
caller then returns the record without caching it, so the next call asks
again instead of serving `authors: []` for 30 days (#838). Both single-book
paths follow this: `resolve_book_by_isbn(..., fetch_authors=True)` (a
`get_book` by ISBN, and a paper's book enrichment) and `_resolve_edition` (a
`get_book` by edition ID).

A work that answers and lists no authors is an answer, and is cached.

`get_book` by work ID goes further: an author lookup that fails is reported
as a retryable `upstream_error`, since the work is the record asked for
(#835).

## Paths that fan out

Callers that look up many ISBNs at once (`batch_resolve` with ISBNs, and
patent NPL resolution) pass `fetch_authors=False`. They make one Open Library request
per ISBN, take authors only from a cached work row, and write only the ISBN
row (#403). A record cached that way has no authors when no work row was
cached; that is the cost of not making three requests per ISBN.

A single lookup that later hits such a row (a `get_book` by ISBN, or a
paper's book enrichment) asks the work once, and re-caches the row if the
authors arrive (#838). A work that lists no authors is asked again on each
such lookup, one request each.

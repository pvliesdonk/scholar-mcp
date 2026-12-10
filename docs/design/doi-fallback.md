# OpenAlex fallback for a DOI Semantic Scholar does not hold

Issue: [#486](https://github.com/pvliesdonk/scholar-mcp/issues/486).
Broader direction: OpenAlex as a second index for search and lookup, epic
[#920](https://github.com/pvliesdonk/scholar-mcp/issues/920).

## Problem

`batch_resolve` answered a DOI Semantic Scholar does not hold from OpenAlex,
while `get_paper`, `generate_citations`, `get_references` and
`get_citations` answered `not_found` for the same DOI. *Deep learning*
(LeCun, Bengio and Hinton, Nature 2015, `10.1038/nature14539`) is the case
that showed it: S2 holds only stub records of that title and those authors,
with no DOI and no citations. How S2 behaves is recorded in
`docs/design/reference/semantic-scholar-api.md` ("A DOI S2 holds no record
for").

## Behaviour

The fallback runs only after S2 answered that it does not know the
identifier, and only for an identifier that names a DOI (`DOI:10.…`, a bare
`10.…`, or a `doi.org` URL). It spends no S2 requests. The OpenAlex work is
read through the cache `batch_resolve` already shares.

- `get_paper` returns the OpenAlex work mapped to the S2 record shape
  (`work_to_paper`), with `source: "openalex"` and a null `paperId`, as
  `batch_resolve` does (#478). The record carries the DOI, so the papers
  enrichment (CrossRef metadata, the book-chapter mapping), the access links
  and the personal-library mark apply to it as to an S2 record.
- `generate_citations` cites the OpenAlex record like any other, enriched
  when `enrich` is set. An OpenAlex refusal becomes the entry's reason:
  `rate_limited` or `openalex_unavailable`.
- `get_references` and `get_citations` stay `not_found`, because OpenAlex
  supplies no citation data here. When OpenAlex knows the DOI, the payload
  adds a `hint` naming the paper's title and year and pointing at
  `get_paper` for its metadata. It does not suggest a title search on S2:
  for the case that prompted this, S2 returns only stub records. A refused
  OpenAlex lookup drops the hint and keeps the plain `not_found`.
- `batch_resolve` recognised a DOI the same way (`doi_of`); it used to fall
  back only for a `DOI:`-prefixed identifier. Since #942, `batch_resolve` and
  `generate_citations` route each paper as `get_paper` does
  ([providers](providers.md), slice 5) and no longer use this fallback.

`get_paper` reports an OpenAlex refusal as `rate_limited` or
`openalex_unavailable` with `retryable`, the payload `batch_resolve` uses.

## Not done

- Matching the DOI to an S2 record by title, year and authors (a "title
  bridge") was drafted and parked: for the case that prompted it, every S2
  match is a stub, so the bridge would have returned a worse record than
  OpenAlex's. Revisit it when a DOI turns up whose S2 record is a full one.
- `get_citation_graph` and `find_bridge_papers` kept their plain
  `not_found` here. #922 found they had none: a seed S2 lacks came back as
  a partial walk whose warning called the paper "unknown, not absent". A
  seed with no neighbours whose every expansion answered 404 (both lists,
  under `direction="both"`; an empty list the other way answers for the
  paper) now ends as `not_found` with the hint, through
  `openalex_lookup`, so the hint covers arXiv ids, PMIDs, PMCIDs and
  OpenAlex ids as well as DOIs. A 404 deeper in a walk stays a partial
  failure.

## Code

- `scholar_mcp._doi_fallback`: `doi_of`, and `openalex_lookup`, which
  replaced `openalex_work` and `openalex_paper` (#941, #922).
- Tests: `tests/test_doi_fallback.py`, and the `#486` tests in
  `tests/test_tools_search.py`, `tests/test_tools_citation.py` and
  `tests/test_tools_graph.py`.

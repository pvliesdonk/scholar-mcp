---
type: Reference
title: Semantic Scholar API behaviour used by Scholar MCP
description: Rate limits, errors, pagination, and paper metadata in the Semantic Scholar API.
subject_version: "Academic Graph API v1 and Datasets API v1, observed September 2026"
valid_for: "The published v1 APIs as checked on 2026-09-21"
generated:
  by: process:researching-references
  at: 2026-09-21
stale_after: 2027-03-21
status: draft
sources:
  - id: product
    title: Semantic Scholar Academic Graph API product page
    resource: https://www.semanticscholar.org/product/api
    accessed: 2026-09-21
  - id: tutorial
    title: Semantic Scholar API tutorial
    resource: https://www.semanticscholar.org/product/api/tutorial
    accessed: 2026-09-21
  - id: graph-docs
    title: Academic Graph API documentation
    resource: https://api.semanticscholar.org/api-docs/graph
    accessed: 2026-09-21
  - id: key-observations
    title: Maintainer's direct key and throttle observations on issue 389
    resource: https://github.com/pvliesdonk/scholar-mcp/issues/389#issuecomment-5630995868
    accessed: 2026-09-21
  - id: type-observations
    title: Maintainer's keyed paper-batch observations on issue 389
    resource: https://github.com/pvliesdonk/scholar-mcp/issues/389#issuecomment-5698506793
    accessed: 2026-09-21
  - id: graph-swagger
    title: Academic Graph API OpenAPI (swagger) specification
    resource: https://api.semanticscholar.org/graph/v1/swagger.json
    accessed: 2026-09-25
  - id: recommendations-swagger
    title: Recommendations API OpenAPI (swagger) specification
    resource: https://api.semanticscholar.org/recommendations/v1/swagger.json
    accessed: 2026-09-25
  - id: graph-swagger-journal
    title: Academic Graph API OpenAPI (swagger) specification, paper `journal` and `publicationVenue`
    resource: https://api.semanticscholar.org/graph/v1/swagger.json
    accessed: 2026-11-02
  - id: graph-swagger-match
    title: Academic Graph API OpenAPI (swagger) specification, /paper/search/match
    resource: https://api.semanticscholar.org/graph/v1/swagger.json
    accessed: 2026-11-21
  - id: graph-swagger-types
    title: Academic Graph API OpenAPI (swagger) specification, `publicationTypes` filter values
    resource: https://api.semanticscholar.org/graph/v1/swagger.json
    accessed: 2026-11-23
  - id: graph-swagger-search
    title: Academic Graph API OpenAPI (swagger) specification, /paper/search and /paper/search/bulk parameters
    resource: https://api.semanticscholar.org/graph/v1/swagger.json
    accessed: 2026-12-06
  - id: throttle-observations
    title: Deployed-server and direct-call observations on issue 406
    resource: https://github.com/pvliesdonk/scholar-mcp/issues/406
    accessed: 2026-09-21
  - id: key-status-observations
    title: Deployed-server and direct-call observations on issue 882
    resource: https://github.com/pvliesdonk/scholar-mcp/issues/882
    accessed: 2026-12-07
---

# Semantic Scholar API behaviour used by Scholar MCP

This page records external behaviour relevant to the current client, graph tools,
and the planned shared gate and deferral work in #408 and #409. The observations
are scoped to the dates and keys named below; they do not establish a universal
throttle policy.

## Scope

- Covers: Academic Graph request limits, HTTP refusals, relevance search
  queries and parameters, citation pagination and filters, author papers,
  publication types, and a paper's journal details. Datasets appears only as a key
  acceptance probe.
- Does not cover: the cost or design of a local Datasets store; see #406.
- Depended on by: `src/scholar_mcp/_s2_client.py`, `_rate_limiter.py`,
  `_tools_search.py` (the `search_papers` `query` description),
  `_tools_graph.py`, `_access_links.py` (journal details), and
  `docs/design/service-lifecycle.md`.

## Claims

### Rate limits and refusals

- The introductory keyed limit is **one request per second across all
  endpoints**; an individual key may receive a higher rate after review.
  [source: product] [source: tutorial]
  [pins: tests/test_s2_client.py::test_default_spacing_is_same_with_and_without_key,
  tests/test_s2_client.py::test_graph_429_cools_recommendations_endpoint]
- Most endpoints admit unauthenticated requests. Their published allowance is
  1,000 requests per second **shared among all unauthenticated users**, with
  possible further throttling during heavy use; this is no per-client guarantee.
  [source: product]
- The tutorial classifies HTTP 429 as a rate-limit refusal and HTTP 403 as a
  permission refusal. [source: tutorial]
  [pins: tests/test_s2_rate_limiting.py::test_try_once_raises_rate_limited]
- The maintainer reported that a known-expired key and a fabricated key each
  received 403 `ForbiddenException` on Graph and Datasets calls in a
  2026-09-11 series (eight expired-key requests). The raw responses were not
  retained here, so this is a correction to the issue's earlier claim, not a
  freshly verified rule. [unverified] Recheck with a safely expired key or
  retained request and response records. [source: key-observations]
  The test of 403 logging covers the project's response to that status, not
  the vendor's expired-key behaviour.
- The maintainer reported that a key accepted by Datasets also received 429
  with the message suggesting an API key. If reproduced, that body cannot be
  used to identify anonymous traffic. [unverified] Retain a redacted keyed
  request and its response. [source: key-observations]
- The maintainer reported no `Retry-After` or rate-limit headers on the 429
  responses inspected. Clients should tolerate their absence, but their
  absence in future responses is not established. [unverified] Retain the
  response headers from a keyed 429. [source: key-observations]
- The maintainer reported throttling below the published pace: a new key
  passed 22/41 requests at 1.1–6-second spacing, an old key passed 11/20, and
  the deployed server exhausted its 1+2+4-second retry ladder on four of
  roughly 18 calls. No raw measurements are retained in this page and no
  cause was established. [unverified] Repeat a controlled, low-volume
  measurement if this precision becomes necessary. [source: key-observations]
  [source: throttle-observations]
- The maintainer reported that the Datasets dataset endpoint returned 401
  without a key, 403 with a fabricated or expired key, and 200 with an accepted
  key. [unverified] Retain redacted requests and responses before using this
  as a key diagnostic. [source: key-observations]
- On 2026-12-07 the deployed server's startup keepalive ping drew a 429 on
  two container starts, and an S2-backed tool call minutes later got a 404
  answer. Three direct requests with the same key, 3 seconds apart, got 404,
  429 and 404. A throttled request carrying an accepted key gets 429, so a
  429 is no evidence about the key. [source: key-status-observations]
  [pins: tests/test_s2_client.py::test_a_throttled_ping_then_a_tool_answer_reports_the_key_accepted]
- Whether S2 answers 403 to an accepted key for any other reason, such as an
  endpoint the key is not entitled to, is unknown. [unverified] `key_status`
  reads every 403 to a keyed request as a rejection of the key, and the next
  answer corrects it. It needs an observed keyed 403 that is not about the key.
- Whether a valid key with no remaining quota is refused with 403 or 429 is
  unknown. [unverified] It needs an observed response from such a key.
- Whether a 429 request counts as activity for any key inactivity window is
  unknown. [unverified] It needs a vendor statement or controlled observation.

### Relevance search queries

- `/paper/search`'s `query` is "A plain-text search query string". "No
  special query syntax is supported", and "Hyphenated query terms yield no
  matches (replace it with space to find matches)". The endpoint returns at
  most 1,000 relevance-ranked results. [source: graph-swagger-search]
- How relevance search treats many terms is not documented there; it points
  to an Ai2 blog post for the ranking. [source: graph-swagger-search] Bulk
  search documents that "By default all terms in the query must be present",
  but for its own endpoint only. [source: graph-swagger-search]
- A natural-language question returned `total: 0` while four of its keywords
  returned 4,726: `how can manufacturers verify that the software bill of
  materials delivered with an embedded device is complete and accurate`
  against `SBOM completeness accuracy embedded`. [observed: production
  `search_papers`, 2026-12-05 (#822); the question again on 2026-12-06,
  `total: 0`] The same keywords without the function words, `verify software
  bill of materials embedded device complete accurate`, returned `total: 9`,
  none of the first three about SBOMs. [observed: production `search_papers`,
  2026-12-06] So the count of terms, not the question form, drives it: each
  added term narrows the match. Whether every term is required is not
  established. [unverified: S2 documents no rule for relevance search]
  [pins: tests/test_tools_search.py::test_search_papers_query_asks_for_keywords_not_a_question]
- A hyphenated term matched: `zero-knowledge proof` returned `total:
  106969` with a zero-knowledge-proof paper first, against the specification's
  "Hyphenated query terms yield no matches". [observed: production
  `search_papers`, 2026-12-06] The server does not rewrite hyphens.
- The server adds a `hint` to a `search_papers` result when a query of six or
  more terms matched fewer than ten papers, advising a retry with 3 to 5
  keywords (#832). Both thresholds are a heuristic fitted to the three
  observations above, not a Semantic Scholar rule; it makes no second request
  to check. [pins: tests/test_tools_search.py::test_long_query_hint,
  tests/test_tools_search.py::test_search_papers_hints_at_length_for_a_long_query_that_matched_none]
- A paper's full title can match that paper alone, so the hint also fires
  on a correct hit: the 10-word title `Software Bills of Materials Are
  Required. Are We There Yet?` returned `total: 1`, that paper, while the
  10-word BERT title returned `total: 44` with BERT first. [observed:
  production `search_papers`, 2026-12-06] The hint is worded for that case
  ("if these are not the papers you meant").

### Bulk search

`search_papers_bulk` (#831) is written from these. Observations marked
"direct" are keyed calls to `/paper/search/bulk` made on 2026-12-09 while
designing it.

- The query "will be matched against the paper's title and abstract. All
  terms are stemmed in English. By default all terms in the query must be
  present in the paper." It takes `+`, `|`, `-`, `"` for a phrase, `*` for a
  prefix, parentheses, and `~N` for edit or phrase distance.
  [source: graph-swagger-search]
- `sort` is `field:order` over `paperId`, `publicationDate` or
  `citationCount`; the default is `paperId:asc`, ties break by `paperId`,
  papers without the sort value come last, and only the default order is
  safe against data changing while paging. [source: graph-swagger-search]
  [pins: tests/test_tools_search.py::test_search_papers_bulk_sends_sort_and_filters,
  tests/test_tools_search.py::test_search_papers_bulk_unsorted_sends_no_sort]
- A call answers with up to 1,000 papers, an estimated `total` and a
  continuation `token` when more match. [source: graph-swagger-search]
  `limit=10` still returned 1,000 papers; the token's second page held
  1,000 more, none repeated. [observed: direct, 2026-12-09]
  The tool therefore slices the page itself: `next_offset` comes back with
  the token that named the page, and S2's next token alone at the page end.
  Each slice is a fresh request for the whole page.
  [pins: tests/test_tools_search.py::test_search_papers_bulk_pages_through_the_answer,
  tests/test_tools_search.py::test_search_papers_bulk_keeps_the_token_while_slicing_its_page]
- `tldr` is rejected: `400 {"error":"Unrecognized or unsupported fields:
  [tldr]"}`. [observed: direct, 2026-12-09] So the tool offers only the
  `compact` and `standard` field sets.
  [pins: tests/test_tools_search.py::test_search_papers_bulk_never_asks_for_tldr]
- Size per paper on a 1,000-paper page: `compact` 226 bytes (226,049
  bytes, 2.7 s), `standard` 1,972 bytes (1,972,337 bytes, 3.1 s), for
  `differential privacy`. Relevance search's `standard` page of 100 was
  2,171 bytes per paper. [observed: direct, 2026-12-09]
- `year`, `minCitationCount` and `publicationDateOrYear` filtered every
  returned paper (`year=2020-2021`: 1,000 of 1,000; `minCitationCount=500`:
  90 of 90; `year=2023`: 1,000 of 1,000). `fieldsOfStudy=Medicine` returned
  papers of which 342 of 1,000 carried that field, and `venue=Nature`
  returned none where relevance search returned 2,504. [observed: direct,
  2026-12-09] The tool offers neither of those two filters.
- An unquoted query of several words drifts off topic under a citation
  sort, because every word may appear anywhere: `software bill of
  materials` matched an estimated 1,257 papers and led with *Firewalls and
  Internet Security* (2003, 657 citations); 1 of its top 20 was in relevance
  search's top 100. Quoted, `"software bill of materials"` matched 286 and
  led with SBOM papers (121, 104, 62 citations). [observed: direct,
  2026-12-09] The tool adds a `hint` to quote the phrase when a query of
  several words uses no query syntax, on a first call only; it makes no
  second request to check.
  [pins: tests/test_tools_search.py::test_bulk_phrase_hint]
- The keyed limit counts requests across all endpoints (Rate limits and
  refusals, above), so one bulk call of 1,000 papers costs the budget what
  one relevance call of 100 does. [source: product] [source: tutorial]

### Graph endpoint shape

- Paper search offers `minCitationCount`, while
  `/paper/{paper_id}/citations` exposes `offset`, `limit`, `fields`, `year`,
  and `fieldsOfStudy` but no documented `minCitationCount` or `sort` parameter.
  Client-side citation-count filtering therefore requires scanning pages.
  [source: graph-docs]
- Relevance search (`/paper/search`) documents no `sort` parameter. Its
  parameters are `query`, `fields`, `publicationTypes`, `openAccessPdf`,
  `minCitationCount`, `publicationDateOrYear`, `year`, `venue`,
  `fieldsOfStudy`, `offset` and `limit`. Only bulk search
  (`/paper/search/bulk`) takes `sort`, as `field:order` over `paperId`,
  `publicationDate` or `citationCount`. [source: graph-swagger-search]
  A `sort=citationCount:desc` sent to `/paper/search` is ignored: eight
  results came back with citation counts 121, 12, 25, 11, 10, 29, 32, 4.
  [observed: production `search_papers("software bill of materials",
  sort="citations", limit=8)`, 2026-12-06; #831]
  The 2026-09 pass recorded `sort` as a paper-search parameter from the graph
  docs; that was wrong.
  [pins: tests/test_tools_graph.py::test_get_citations_min_citations_paginates_to_find_results]
- The citations endpoint pages by `offset` and `limit`, with a documented
  maximum limit of 1,000; each data item contains `citingPaper`.
  [source: graph-docs] [pins: tests/test_s2_client.py::test_get_citations]
- Each list endpoint documents its own `limit` maximum in the `limit`
  parameter description: `/paper/search` "Must be <= 100"; `/paper/{id}/citations`,
  `/paper/{id}/references`, `/paper/{id}/authors`, `/author/search` and
  `/author/{id}/papers` "Must be <= 1000"; the Recommendations endpoints
  `/papers/` and `/papers/forpaper/{id}` "Maximum 500". The default is 100 on
  all of them. [source: graph-swagger] [source: recommendations-swagger]
  [pins: tests/test_tools_search.py::test_search_papers_clamps_limit_to_s2_maximum,
  tests/test_tools_graph.py::test_graph_page_clamps_limit_to_s2_maximum,
  tests/test_tools_recommendations.py::test_recommend_papers_clamps_limit_to_s2_maximum]
- `/author/{author_id}` documents no `limit` parameter at all, so there is no
  published bound for `get_author` to clamp to. [source: graph-swagger]
- The specifications list only `400 Bad query parameters` (and `404` for an
  unknown id) as documented refusals on these endpoints. Issue #476 reports
  `search_papers(limit=500)` surfacing `status: 500`, but which status S2 sent
  is not established: an unkeyed `limit=100` search returned 200, while four
  unkeyed `limit=101` and `limit=0` requests at 25-second spacing all received
  429. [observed: unkeyed `curl` to `/graph/v1/paper/search` on 2026-09-25]
  [unverified] Retain a keyed request with an over-maximum `limit` and its
  response. [source: graph-swagger]
- Citation order is not documented as newest-first in the endpoint reference.
  [unverified] Confirm with a vendor guarantee or a dated, repeatable response
  sample before making correctness depend on that order.
- `/author/{author_id}` documents only `fields` and `author_id`; its embedded
  `papers` list is limited only by a 10 MB response cap. `/author/{id}/papers`
  is the documented paginated path, with `limit` and `offset`.
  [source: graph-swagger]
- `/author/{author_id}` ignores both `limit` and `offset`: for author
  1695689, `offset=0`, `offset=5` and `limit=3&offset=5` each returned the
  same 461 papers in the same order. This confirms the maintainer's earlier
  report that `limit=3` was ignored. [observed: unkeyed `curl` of
  `/graph/v1/author/1695689?fields=paperCount,papers.paperId` on 2026-09-28]
  [source: key-observations]
  [pins: tests/test_tools_search.py::test_get_author_offset_returns_the_next_page]
- The embedded list can be shorter than `paperCount`: the same response
  reported `paperCount` 472 against 461 embedded papers. [observed: the same
  request] Why is not established. [unverified]

### Paper types

- The issue records a keyed paper-batch response in which three conference
  papers carried both `JournalArticle` and `Conference`, and a journal control
  carried only `JournalArticle`. The pasted JSON has no retained transport
  provenance. [unverified] Recheck with a saved response before treating this
  as a general type rule. [source: type-observations]
- The venue names in that pasted sample contained none of `conference`,
  `proceedings`, `workshop`, or `symposium`. [unverified] Recheck the sample
  against a saved response. [source: type-observations]
- Whether another publication type should also map to `@inproceedings`, or
  whether `publicationTypes` can be `null`, was not established by that sample.
  [unverified] Check representative records or an explicit schema guarantee.
- The `publicationTypes` filter of `/paper/search`, `/paper/search/bulk` and
  `/paper/search/match` takes these values: `Review`, `JournalArticle`,
  `CaseReport`, `ClinicalTrial`, `Conference`, `Dataset`, `Editorial`,
  `LettersAndComments`, `MetaAnalysis`, `News`, `Study`, `Book` and
  `BookSection`. There is no `BookChapter`. The specification lists them as
  filter values; it does not enumerate the values a response carries.
  [source: graph-swagger-types] (`/paper/search` parameter 2,
  `/paper/search/bulk` parameter 4, `/paper/search/match` parameter 2)
- A `publicationTypes=BookSection` search returned 700 hits (684 distinct
  papers), every one carrying `BookSection` as the filter requires; some also
  carried `Review` (89), `JournalArticle` (44), `Book` (8), `Conference` (5)
  or `CaseReport` (1). The sample was the top 100 hits for each of seven
  topic queries (machine learning, history, psychology, climate, economics,
  language, philosophy). It was ranked by relevance, not drawn at random, so
  its rates describe what a search surfaces, not the corpus. [observed: keyed
  `/graph/v1/paper/search?query=<topic>&publicationTypes=BookSection&fields=title,externalIds,publicationTypes,venue,year,journal,authors&limit=100`,
  2026-11-23]
- S2 types a book chapter `BookSection`: the three DOI-less hits that a
  CrossRef title query found as `book-chapter` works carried it. Whether
  every chapter S2 holds is typed so is not established. [observed: the same
  requests and the CrossRef queries on
  [CrossRef book-chapter fields](crossref-book-chapter-fields.md#yield-for-chapters-that-reach-this-project-without-a-doi)]
  [unverified]
- 37 of the 700 hits (5.3%, all distinct papers) had no `externalIds.DOI`.
  Their `venue` or `journal.name` was usually an institutional repository
  ("IRIS UNIMORE", "OpenDocs (Institute of Development Studies)") or empty,
  so they look like repository copies of published chapters. The list is in
  [`sources/crossref-chapter-title-query/doiless-booksection.tsv`](sources/crossref-chapter-title-query/doiless-booksection.tsv).
  One of them, "Opportunities and Challenges for Computational Social
  Science Methods", carries the title of the book its chapter sits in.
  [observed: the same requests]

### Journal details

- A paper's `journal` object holds, "if available", `name`, `volume` and
  `pages` (the page range); the specification's example is
  `{"volume": "40", "pages": "116 - 135", "name": "IETE Technical Review"}`.
  It documents no issue key. [source: graph-swagger-journal] (`FullPaper`)
- The `publicationVenue` object is documented with `id`, `name`, `type`,
  `alternate_names` and `url`; the description does not list an ISSN.
  [source: graph-swagger-journal] (`FullPaper`)
- For journals, `publicationVenue` also carries `issn`, a single string
  (`"0001-0782"` for Communications of the ACM, `"0031-9007"` for Physical
  Review Letters), and a conference venue carried none. [observed: unkeyed
  paper-batch request for DOIs 10.1145/3065386, 10.1085/jgp.4.6.733,
  10.1103/PhysRevLett.116.061102 and arXiv 1706.03762 with
  `fields=title,venue,journal,publicationVenue,externalIds`, 2026-11-02]
  [pins: tests/test_access_links.py::test_openurl_carries_s2_journal_details]
- `pages` came as `"84 - 90"`, as `"5998-6008"`, and for an article-numbered
  letter as `"\n          061102\n        "`. [observed: the same request]
  [pins: tests/test_access_links.py::test_openurl_carries_s2_journal_details,
  tests/test_access_links.py::test_s2_merged_volume_and_article_number]
- `volume` can hold the volume and the issue together: Physical Review Letters
  116(6) came as `"116 6"`. How often, and whether the second token is always
  the issue, is not established. [observed: the same request] [unverified]
  [pins: tests/test_access_links.py::test_s2_merged_volume_and_article_number]
- A conference paper's `journal` held only `pages` (`"5998-6008"` for
  arXiv 1706.03762). [observed: the same request]

### Batch with unknown ids

- `POST /paper/batch` answers a batch that holds at least one id it knows
  with 200 and `null` for each id it does not. A batch none of whose ids it
  knows gets 400 `{"error":"No valid paper ids given"}` instead.
  `DOI:10.1038/nature14539` alone gave the 400; the same DOI next to
  `DOI:10.1109/TSM.2017.2676245` gave `[null, {…}]`. `GET
  /paper/DOI:10.1038/nature14539` answered 404 "not found".
  [observed: unkeyed `curl` to `/graph/v1/paper/batch` and `/paper/{id}`,
  2026-11-21]
  [pins: tests/test_s2_client.py::test_batch_of_only_unknown_ids_gives_none_each]

### A DOI S2 holds no record for

- S2 holds three records with the title and authors of *Deep learning*
  (LeCun, Bengio and Hinton, Nature 521, 2015, `10.1038/nature14539`):
  `2913c2bf3f92b5ae369400a42b2d27cc5bc05ecb`,
  `9041afca07fe80488229c82eec152a1f3d0323f4` and
  `099129357535c8099653880fd19ef878b6eef88e`. Each is a stub: `externalIds`
  holds only `CorpusId`, `venue` is empty and `citationCount` is 0.
  [observed: keyed `POST /paper/batch` through `S2Client`, 2026-12-09]
- `/paper/search` with `query="Deep learning LeCun Bengio Hinton"` and
  `year=2014-2016` returned 11 results, led by those three stubs; none was a
  record of the Nature review with its DOI or citations. [observed: keyed
  `/paper/search` through `S2Client`, 2026-12-09]
- Issue #486 named `2913c2bf…` as the paper. It is one of the stubs, so
  matching the DOI to it would not have given the paper's S2 data.
  Whether S2 holds the review under some other record is [unverified].
- The paper tools fall back to OpenAlex for a DOI S2 does not resolve
  (`docs/design/doi-fallback.md`).
  [pins: tests/test_tools_search.py::test_get_paper_falls_back_to_openalex]

### One DOI per paper

- A paper's `externalIds.DOI` holds one DOI. For an arXiv paper it is the
  DataCite DOI (`2005.14165`, `2310.06825`, `2402.03300`), the publisher's
  DOI once the paper appeared (`1810.04805` gives `10.18653/v1/N19-1423`), or
  absent (`2412.19437`, `2407.21783`, `2303.08774`). [observed: unkeyed
  `/paper/batch` for eight arXiv papers, 2026-12-05, #816]
- A DOI lookup finds a paper only by the DOI its record holds:
  `/paper/10.48550/arXiv.1810.04805` was not found while
  `/paper/ARXIV:1810.04805` answered. [observed: production `get_paper`,
  2026-12-05, #816]
- `ARXIV:` takes both identifier schemes; `ARXIV:hep-th/9711200` resolves.
  [observed: production `get_paper`, 2026-12-06]
  [pins: tests/test_s2_client.py::test_s2_paper_id_maps_only_an_arxiv_datacite_doi]

### Title match

- `/paper/search/match` "Behaves similarly to `/paper/search`, but is
  intended for retrieval of a single paper based on closest title match to
  given query"; it "Will only return the single highest match result", each
  with `paperId`, `title` and `matchScore` plus the requested fields, and a
  query with no match "Returns with a 404 error and a 'Title match not found'
  message". It takes `query` (plain text, "No special query syntax") and
  `fields`, plus filters including `publicationTypes`, `openAccessPdf`,
  `minCitationCount` and a publication date range.
  [source: graph-swagger-match] (`/paper/search/match`)
  [pins: tests/test_npl_titles.py::test_match_title_returns_the_best_match,
  tests/test_npl_titles.py::test_match_title_not_found_is_none]
- A hit answers 200 with `{"data": [paper]}`; no match answers 404 with
  `{"error":"Title match not found"}`, for "Outline of object recognition" as
  for "totalGarbageNonsense". [observed: unkeyed `curl` to
  `/graph/v1/paper/search/match`, 2026-11-21]
- `matchScore` is unbounded and undocumented: 209.98 and 252.98 for two
  exact long titles, 38.72 for "Deep learning". [observed: the same requests]
- The closest title need not be the work meant: "Deep learning" (LeCun et al.,
  Nature 2015) matched "Deep learning." of 2024 in an orthodontics journal.
  [observed: the same requests]
  [pins: tests/test_npl_titles.py::test_implausible_match_is_dropped]
- Unkeyed, three of five requests a few seconds apart answered 429.
  [observed: the same requests]

## Where this project departs from the subject

`get_patent` never treats a title match as an identification: a hit becomes
a `candidate` marked `confidence: "unconfirmed"` only when its title shares
most significant words with the cited title and its year is within a year of
one the citation names, and the score is not used
(`docs/design/patent-npl-resolution.md`).

`S2Client` sends an arXiv DataCite DOI (`10.48550/arXiv.<id>`, with or
without `DOI:` or a `doi.org` prefix) as `ARXIV:<id>` from `get_paper`,
`get_citations`, `get_references` and `batch_resolve`, because the DOI names
the arXiv identifier exactly and S2 may hold another DOI for the paper (#816).
[pins: tests/test_s2_client.py::test_get_paper_sends_an_arxiv_doi_as_its_arxiv_id,
tests/test_s2_client.py::test_batch_resolve_sends_an_arxiv_doi_as_its_arxiv_id]

The paper-search, citation, reference and recommendation tools clamp a
caller's `limit` into `1..maximum` for their endpoint before the request is
sent, rather than passing an out-of-range value through for S2 to refuse. The
advertised tool descriptions state each cap, so a caller that asked for more
knows why it received fewer.

`S2Client` spaces requests 1.1 seconds apart, including keyed requests. A 429
sets a cooldown on that server's shared S2 gate; a single try's cooldown
doubles with each throttle in a row, up to 60 seconds (#960). This follows the published
introductory keyed rate without assuming the vendor always admits one request
per second. S2-backed tools defer on a throttle and retry within the job's
retention window. The keepalive's 60-day assumption is not established by the
sources above and should not be treated as a vendor guarantee.

## Not covered

Journal details were sampled from five papers on one day; their shapes across
the corpus are not established.

The vendor's private throttle algorithm, exact meaning of a valid key's quota
state, and ordering guarantees for citations remain unknown. The historical
issue observations also need retained evidence or repetition. No live Graph
requests were made for the 2026-09 research pass, to preserve the project's
limited API allowance; the 2026-11-02 pass made one unkeyed batch request.

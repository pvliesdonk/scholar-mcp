---
type: Reference
title: Crossref REST API search, batch lookup, references, citations and rate limits
description: What the Crossref REST API offers for DOI lookup, search, references and citation counts, and the rate and concurrency limits in force in December 2026, judged as a substitute for Semantic Scholar operations.
subject_version: "Crossref REST API 4.11.3 (swagger), observed 2026-12-09; limits as revised 2026-07-21"
valid_for: "Crossref REST API 4.x; limits valid until Crossref announces another revision"
generated:
  by: process:researching-references
  at: 2026-12-09T12:00:00+01:00
stale_after: 2027-03-09T00:00:00+00:00
status: draft
verified:
  - by: process:researching-references-refute
    at: 2026-12-09T13:00:00+00:00
sources:
  - id: access-auth
    title: Crossref documentation, REST API, Access and authentication (last updated 2025-10-16, carries the request-type limit table)
    resource: https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/
    accessed: 2026-12-09
  - id: limits-2026-07
    title: Crossref community forum, Refining REST API limits for improved stability and reliability (2026-07-21)
    resource: https://community.crossref.org/t/refining-rest-api-limits-for-improved-stability-and-reliability/16137
    accessed: 2026-12-09
  - id: limits-2025-12
    title: Crossref community forum, Updates to REST API rate limits (2025-12-02)
    resource: https://community.crossref.org/t/updates-to-rest-api-rate-limits/14872
    accessed: 2026-12-09
  - id: plus-2026-10
    title: Crossref community forum, Changes to the Metadata Plus rate limits and monthly snapshot format (2026-10-29, effective 2027-02-01)
    resource: https://community.crossref.org/t/changes-to-the-metadata-plus-rate-limits-and-monthly-snapshot-format/16712
    accessed: 2026-12-09
  - id: tips
    title: Crossref documentation, REST API, Tips and tricks (last updated 2025-10-24)
    resource: https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/
    accessed: 2026-12-09
  - id: rest-api-doc
    title: github.com/CrossRef/rest-api-doc README.md (filters, queries, sorting, paging; carries a DEPRECATION NOTICE, written for the Solr-era API, so it can lag the live API)
    resource: https://github.com/CrossRef/rest-api-doc/blob/master/README.md
    accessed: 2026-12-09
  - id: swagger
    title: Crossref REST API OpenAPI (swagger) specification, version 4.11.3
    resource: https://api.crossref.org/swagger-docs
    accessed: 2026-12-09
  - id: refs-practice
    title: Crossref documentation, Metadata best practices, References
    resource: https://www.crossref.org/documentation/principles-practices/best-practices/references/
    accessed: 2026-12-09
  - id: cited-by
    title: Crossref documentation, Cited-by overview (member-only full citing list, public counts) and Retrieve citations using Cited-by (credentialed getForwardLinks queries)
    resource: https://www.crossref.org/documentation/cited-by/
    accessed: 2026-12-09
  - id: abstracts
    title: Crossref documentation, Metadata best practices, Abstracts
    resource: https://www.crossref.org/documentation/principles-practices/best-practices/abstracts/
    accessed: 2026-12-09
---

# Crossref REST API search, batch lookup, references, citations and rate limits

This page records what the Crossref REST API can do for the paper operations
scholar-mcp serves through Semantic Scholar (S2), and the limits that decide
whether it can take S2's place under throttling. It leaves out book chapters
and journal fields, which
[CrossRef book-chapter fields](crossref-book-chapter-fields.md) and
[CrossRef work journal fields](crossref-works.md) settle. All observed
claims used `curl` against `https://api.crossref.org` on 2026-12-09 with the
User-Agent `research-client/1.0`, no `mailto`, one request at a time 1.3 s
apart (public pool only; the polite and Plus pools were not exercised).

## Scope

- Covers: single-DOI lookup, `filter=doi:` batching, `query*` parameters,
  sorting, filters, paging, `reference` lists, citation counts and citing
  lists, author lookup, rate and concurrency limits, abstracts, coverage.
- Does not cover: the polite pool under real load, Metadata Plus behaviour,
  the XML query API.
- Depended on by: `src/scholar_mcp/_crossref_client.py` (single-DOI lookup,
  pacing), `src/scholar_mcp/_enricher_crossref.py`.

## Claims

### Lookup of one work and batches

- `GET /works/{doi}` returns one work as a singleton; it counts as a
  single-record request. [source: access-auth]
  [observed: `curl -D - https://api.crossref.org/works/10.1038/nature14539` gave 200 and `x-api-pool: public-single`]
- A DOI registered with another agency gives 404 on `/works/{doi}`;
  `/works/{doi}/agency` says which. [source: rest-api-doc]
  [observed: `/works/10.48550/arXiv.1706.03762` gave 404 and `/agency` gave `datacite`]
- There is no dedicated batch endpoint (swagger lists only `/works/{doi}`).
  [source: swagger] A multi-DOI request is a list request:
  `filter=doi:A,doi:B` ORs repeated filters of one name. [source: rest-api-doc]
  [observed: `/works?filter=doi:10.1038/nature14539,doi:10.1145/3065386,doi:10.1038/nature14539x&select=DOI,title&rows=5` returned total-results 2; the unknown DOI was dropped silently and the call was billed as `public-array`]
- The largest number of DOIs per filter request is not documented; the URL
  length and `rows` (at most 1000) bound it. [unverified] Test 100 and 1000
  DOIs per request.
- A batch request falls in the stricter "filters and queries" limit class
  (1 per second public), so N single lookups at 5 per second are faster than
  N/k batches at 1 per second only when k < 5. [source: access-auth]
  [observed: header values in the Rate limits section]

### Search

- `query` searches any field; the field queries on `/works` are
  `query.bibliographic`, `query.author`, `query.container-title`,
  `query.editor`, `query.chair`, `query.translator`, `query.contributor` and
  `query.affiliation`; field queries AND with each other and with `query`.
  [source: rest-api-doc]
- `query.bibliographic` covers titles, authors, ISSNs and publication years
  and is meant for citation look-up. [source: rest-api-doc]
- The README says `query.title` is deprecated and no longer available, but
  the README carries a deprecation notice itself. Swagger 4.11.3 lists
  `query.title` ("query title") among the field queries of `/works`, which also
  has `query.degree`, `query.description`, `query.event-*`, `query.funder-name`,
  `query.publisher-*` and `query.standards-body-*`. [source: rest-api-doc]
  [source: swagger] The live API answers it and filters on it: a nonsense
  title gave 0 hits and `query.title=attention is all you need` ranked a
  re-deposit titled "Attention Is All You Need" first. [observed: `/works?query.title=zzqxv+zzqxv&rows=1&select=DOI` gave total-results 0; `/works?query.title=attention+is+all+you+need&rows=2&select=DOI,title,score` gave 949,513 hits, top score 34.31] Prefer `query.bibliographic`, the documented title look-up; `query.title` is listed but its removal is announced in the README.
- Without `sort`, a query orders by relevance score; without a query, by
  DOI update date. [source: rest-api-doc]
- Keyword relevance is weak for topical search: `query=transformer attention neural`
  ranked a CRAN package "transformer" first, then supplementary-information
  DOIs, out of 1,167,218 matches. [observed: `/works?query=transformer+attention+neural&rows=3&select=DOI,title,score,is-referenced-by-count,type`]
  The matches are token matches over any field, not phrase or semantic ones
  (a query for `zzqxv zzqxv` gave 0 hits, so unknown tokens do eliminate).
  [observed: `/works?query=zzqxv+zzqxv`]
- `query.bibliographic` with a known title found the target first (score
  42.98 vs 42.82), so title look-up works, but the hits were re-deposited
  copies with different DOIs (10.65215/...), not the arXiv record.
  [observed: `/works?query.bibliographic=Attention+is+all+you+need+Vaswani&rows=3&select=DOI,title,score,type,is-referenced-by-count`]
- `sort` takes `score`/`relevance`, `updated`, `deposited`, `indexed`,
  `published`, `published-print`, `published-online`, `issued`,
  `is-referenced-by-count`, `references-count`; swagger adds `citation` and
  `created`. `order` is `asc` or `desc` (default `desc`). Sorting by `issued`,
  `published`, `published-print` or `published-online` cannot be combined with
  a `cursor`. [source: rest-api-doc] [source: swagger]
- Sorting by citation count replaces relevance rather than combining with it:
  `query=deep learning&sort=is-referenced-by-count&order=desc` returned
  "Deep Residual Learning" (183,308), "Random Forests" (128,728) and
  "Deep learning" (80,292), and omitted the score field.
  [observed: `/works?query=deep+learning&sort=is-referenced-by-count&order=desc&rows=3&select=DOI,title,is-referenced-by-count`]
- Filters combine: different names AND, a repeated name ORs. Documented
  filters include `from-pub-date`, `until-pub-date` (inclusive, year, year-month
  or full date), `type`, `has-references`, `has-abstract`, `has-orcid`,
  `orcid`, `doi`, `issn`, `prefix`, `member`, `funder`. The README also lists
  `reference-visibility` (`open`, `limited`, `closed`) for `/works`, but the live
  API refuses it there (see References). [source: rest-api-doc]
  [observed: `filter=from-pub-date:2024-01,until-pub-date:2024-12,type:journal-article,has-references:true` with `sort=published&order=desc` returned 200, total 123,425]
- No filter selects works by the DOI they cite. The live `/works` valid-filter
  list (returned in a 400 body) holds `has-references`, `gte-citation` and
  `lte-citation` (bounds on a work's own citation count) and `relation.*`
  filters, and nothing that takes a cited DOI. [observed: `/works?filter=reference-visibility:closed&rows=1` 400 body, filter list read in full]
- `rows` is at most 1000. [source: rest-api-doc] [source: swagger]
  (swagger: "List requests return up to 1000 items")
  [observed: `rows=1001` gave 400 "must be a positive integer less than or equal to 1000"]
- `offset` is at most 9,999 on `/works`; the 400 text says to use `cursor`
  beyond that (README: "max 10k"; swagger: "up to 10,000"). [source: rest-api-doc] [source: swagger] [observed: `offset=10001` gave 400 with "offset must be ... less than or equal to 9999"]
- `cursor=*` starts deep paging, returns `next-cursor`, accepts any query,
  filter or sort, and refuses `offset` and `sample`. The 5-minute
  unused expiry ("Cursors expire after 5 minutes if not used") is stated in the
  swagger text only, not in the README. The last page is the one with fewer
  items than `rows`; the README says a cursor used past the end returns an empty
  items list. [source: rest-api-doc] [source: swagger] [source: tips]
  [observed: `cursor=*&rows=2` returned a `next-cursor`]
- `select` limits the returned fields and cuts payloads (345 bytes for two
  items vs 40,565 bytes for one full work); an invalid select name gives 400
  listing the valid names for the route. [source: tips]
  [observed: both responses above, and `select=reference-count` on `/works` gave 400 `select-not-available`]

### References

- References are optional to deposit, and any deposited references "will be
  made available through our APIs". [source: refs-practice] The page does not
  mention closing; visibility is covered next.
- The README gives visibility as `open`, `limited` (Metadata Plus subscribers
  only) or `closed`, filterable with `reference-visibility`, and `has-references`
  filters on presence. [source: rest-api-doc] The live `/works` route refuses
  `reference-visibility` ("filter-not-available"); its valid-filter list holds
  `has-references` but not `reference-visibility`. So the README is stale on this
  filter, and the visibility value is not filterable on `/works`.
  [observed: `/works?filter=reference-visibility:closed&rows=1` gave 400 `filter-not-available` and the route's filter list; no `select` involved]
- Each reference entry may carry a `DOI`; publishers are asked to supply
  DOIs, and Crossref matches the rest where it can. Non-Crossref DOIs are
  passed through unmatched. [source: refs-practice]
- A reference entry is a loose object: `key`, `unstructured`, optional
  `DOI`, `doi-asserted-by`, `author`, `year`, `journal-title`, `volume`,
  `first-page`. [observed: Nature 10.1038/nature14539 `reference[0:2]`] Only
  37 of its 103 references had a `DOI`. [observed: same record, 80,292
  `is-referenced-by-count`, `references-count` 103]

### Citations

- `is-referenced-by-count` is on every work response and is a sort key, so a
  citing count is public and sortable. [source: rest-api-doc]
  [observed: 80,292 for 10.1038/nature14539]
- The count covers citations from Crossref DOIs that deposited references,
  not all literature. [source: rest-api-doc] ("number of times this DOI is
  referenced by other Crossref DOIs")
- The list of citing works is not served by the REST API. Cited-by returns
  citing DOIs through `doi.crossref.org` queries, the admin tool or OAI-PMH,
  and is for members who deposit references: "To retrieve the full list of
  citations you need be a member using Cited-by". The count alone is "visible
  to anyone through our public APIs". The `getForwardLinks` query needs Crossref
  account credentials (`usr`, `pwd`). [source: cited-by]
- The reverse direction, a work's references, is therefore public (when open)
  and its citers are not (without Cited-by membership). Citers can only be rebuilt by scanning `reference`
  lists, which no filter supports. [unverified] Inference from the filter list above; scanning cost not measured.

### Authors

- There is no author entity: swagger paths are works, journals, funders,
  members, prefixes, types and licenses only. [source: swagger]
  [observed: `/authors?query=hinton` gave 404 `route-not-found`]
- Each work has an `author` array of `given`, `family`, `sequence`,
  `affiliation`, optional `ORCID` and `authenticated-orcid`. [observed: Nature record]
- `filter=orcid:{orcid}` returns works whose deposit carries that ORCID, and
  `query.author` matches given and family names as tokens (OR). [source: rest-api-doc]
  [observed: `filter=orcid:0000-0002-1825-0097&rows=1` returned 200, total 3,605; the ORCID is the documentation sample iD and the hits are unrelated authors, so deposit-side ORCIDs are not curated]
- There are no author-level metrics (h-index, paper count) or disambiguation.
  [source: swagger]

### Rate limits and etiquette

- Pools: public (nothing), polite (`mailto` parameter or a `mailto:` in the
  `User-Agent`), Plus (header `crossref-api-key: Bearer ...`).
  [source: access-auth]
- Limits since 2026-07-21 depend on request type. [source: limits-2026-07]
  [source: access-auth]

  | Pool | Single record (DOI lookup) | Lists (query, filter) | Concurrency |
  |---|---|---|---|
  | Public | 5 per second | 1 per second | 1 |
  | Polite | 10 per second | 3 per second | 3 |
  | Plus | 150 per second (until 2027-02-01) | 150 per second | none |

  The table is the documentation's; its concurrency column reads 1/1 for
  public and 3/3 for polite. [source: access-auth] The 2025-12 post had given
  concurrency 1 (public) and 5 (polite) for all requests. The 2026-07 post
  states no concurrency figure, and the documentation page is dated
  2025-10-16 although it reflects the later changes, so when polite concurrency
  fell from 5 to 3 is not dated by any source. [source: limits-2025-12] [source: access-auth] [source: limits-2026-07]
  The Plus row of the table reads 150 per second for all requests with no
  concurrency limit; the 2026-10 post names it "per token". [source: access-auth] [source: plus-2026-10]
- From 2027-02-01 Plus becomes 64 per second with 16 concurrent for DOI
  lookups and 16 per second with 8 concurrent for searches. [source: plus-2026-10]
- Rate limiting is by email address, so that users cannot avoid limits with
  several IP addresses; everyone using the same default address (the post's
  example is `info@example.com`) is limited together. Repeated invalid addresses
  could get access blocked. The post says `mailto` parameter; the documentation
  page also accepts the agent header. [source: limits-2026-07] [source: access-auth]
- Exceeding a limit gives 429 ("wait a short while and try again at a lower
  rate"); a manual block gives 403, after Crossref tries to contact the user
  (hence the advice to send `mailto`). Swagger words it as 429 or 403 meaning
  temporarily or permanently blocked. A 10 s delay in applying automatic blocking
  was removed in 2025-12. [source: access-auth] [source: swagger] [source: limits-2025-12]
- Response headers: `x-rate-limit-limit`, `x-rate-limit-interval`,
  `x-concurrency-limit`; the 2026-07 post announces a new `x-rate-limit-type` (the documentation page does not list it).
  [source: limits-2026-07] [source: access-auth]
  [observed: single lookup gave `x-rate-limit-limit: 5`, `x-rate-limit-interval: 1s`, `x-concurrency-limit: 1`, `x-api-pool: public-single`; list requests gave 1, 1s, 1, `x-api-pool: public-array`; no `x-rate-limit-type` header appeared]
- Etiquette: cache responses, set `mailto` and an identifying `User-Agent`,
  back off on 429 or rising latency, split large crawls, prefer the annual
  public data file or Plus snapshots for bulk. [source: access-auth] [source: tips]
- Whether the polite limits above apply when only the `User-Agent` carries the
  address, and what `x-api-pool` shows for it. [unverified] Needs a real
  address; none was used.

### Abstracts and coverage

- Abstracts are optional deposits in JATS and appear in the work as
  `abstract` with `<jats:p>` markup; `has-abstract` filters on them.
  [source: abstracts] [source: rest-api-doc]
  [observed: a `has-abstract:true` result carried `"abstract":"<jats:p>Learning is an integral part ..."`; the Nature record had no `abstract` key]
- Crossref holds only DOIs registered with Crossref. arXiv, DataCite-registered
  repository records and most preprint servers on DataCite are absent.
  [source: rest-api-doc]
  [observed: Vaswani et al. 10.48550/arXiv.1706.03762 is agency `datacite` and 404 on `/works`]
- The share of works that have an abstract, `reference` list or ORCID is not
  measured here. [unverified] `rows=0` with `filter=has-abstract:true` against
  the unfiltered total, per year, would give it.

## Per-operation verdict against S2

- Paper by DOI (single): supported; 5 per second public, 10 per second polite.
- Batch paper by DOI: partial; `filter=doi:` list requests at 1 per second
  public (3 polite), count 1 request per DOI group.
- Keyword search: partial; token OR-matching over all fields, weak ranking,
  no semantic ranking.
- Title look-up: supported via `query.bibliographic`.
- Search sorted by citations or date, with date and type filters: supported
  (sort replaces relevance).
- References of a paper: partial; open references only, a minority with DOIs.
- Citing papers: not supported (count only).
- Author profile or author papers by ID: not supported (works filter by
  `orcid` or `query.author` only).
- Recommendations and graph traversal: not supported.

## Where this project departs from the subject

Not assessed in this draft. `_crossref_client.py` paces single-DOI requests
only and has no list request.

## Not covered

The marked `[unverified]` items: batch size per `filter=doi:` request,
polite-pool behaviour, `x-rate-limit-type`, forward-link access for
non-members, share of works with abstracts and references.

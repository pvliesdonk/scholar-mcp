---
type: Reference
title: OpenAlex search, lookup and citation graph
description: What the OpenAlex REST API offers for work lookup by identifier, keyword and semantic search, citation traversal, authors, and what each call costs, checked as a possible stand-in for Semantic Scholar.
subject_version: "OpenAlex help site (help.openalex.org), pages as served 2026-12-09; Walden data release (November 2025) onward"
valid_for: "The OpenAlex REST API as documented and served in December 2026; the docs changed many times in 2026 (see section 7), so re-check after 2027-03-01"
generated:
  by: process:researching-references
  at: 2026-12-09T21:00:00+00:00
verified:
  - {by: process:researching-references-refute, at: 2026-12-09T21:31:14+00:00}
stale_after: 2027-06-09T00:00:00+00:00
status: draft
sources:
  - id: quickref
    title: "LLM Quick Reference"
    resource: https://help.openalex.org/api/llm-quick-reference.md
    accessed: 2026-12-09
  - id: singleton
    title: "Get Singleton"
    resource: https://help.openalex.org/api/get-single-entities.md
    accessed: 2026-12-09
  - id: filtering
    title: "Filter"
    resource: https://help.openalex.org/api/filtering.md
    accessed: 2026-12-09
  - id: searching
    title: "Search"
    resource: https://help.openalex.org/api/searching.md
    accessed: 2026-12-09
  - id: semantic
    title: "Semantic Search"
    resource: https://help.openalex.org/api/semantic-search.md
    accessed: 2026-12-09
  - id: sorting
    title: "Sort entity lists"
    resource: https://help.openalex.org/api/sorting.md
    accessed: 2026-12-09
  - id: paging
    title: "Page through Results"
    resource: https://help.openalex.org/api/paging.md
    accessed: 2026-12-09
  - id: auth
    title: "Authentication"
    resource: https://help.openalex.org/api/authentication.md
    accessed: 2026-12-09
  - id: errors
    title: "Error Handling"
    resource: https://help.openalex.org/api/errors.md
    accessed: 2026-12-09
  - id: costs
    title: "Example costs"
    resource: https://help.openalex.org/access/example-costs.md
    accessed: 2026-12-09
  - id: deprecations
    title: "Deprecations"
    resource: https://help.openalex.org/api/deprecations.md
    accessed: 2026-12-09
  - id: work-attrs
    title: "Works: Attributes"
    resource: https://help.openalex.org/data/works/attributes.md
    accessed: 2026-12-09
  - id: works-overview
    title: "Works"
    resource: https://help.openalex.org/data/works.md
    accessed: 2026-12-09
  - id: references
    title: "Reference lists"
    resource: https://help.openalex.org/data/works/references.md
    accessed: 2026-12-09
  - id: citations
    title: "Citations"
    resource: https://help.openalex.org/data/works/citations.md
    accessed: 2026-12-09
  - id: dois
    title: "DOIs"
    resource: https://help.openalex.org/data/works/dois.md
    accessed: 2026-12-09
  - id: corpus
    title: "Expansion corpus"
    resource: https://help.openalex.org/data/works/corpus.md
    accessed: 2026-12-09
  - id: authors
    title: "Authors"
    resource: https://help.openalex.org/data/authors.md
    accessed: 2026-12-09
  - id: sync
    title: "Sync"
    resource: https://help.openalex.org/access/sync.md
    accessed: 2026-12-09
  - id: walden
    title: OpenAlex blog, "OpenAlex rewrite (Walden) launch!"
    resource: https://blog.openalex.org/openalex-rewrite-walden-launch/
    accessed: 2026-12-09
---

# OpenAlex search, lookup and citation graph

What the OpenAlex REST API can do for the paper operations Scholar MCP serves
from Semantic Scholar (S2), what each call costs, and where it differs. The
existing pages cover the work object's fields
([openalex-works](openalex-works.md)) and keys and refusals
([openalex-auth](openalex-auth.md)); this page covers the rest.

## Scope

- Covers: lookup, batch lookup, keyword and semantic search, filters, sorting,
  paging, references, citing works, related works, authors, the cost of each
  operation, freshness and the 2025 and 2026 changes touching them.
- Does not cover: work fields (see [OpenAlex work objects](openalex-works.md)),
  keys, limits and budget (see
  [OpenAlex API keys and limits](openalex-auth.md)), OQL, group_by, the
  snapshot, content downloads, topics, institutions.
- Depended on by: nothing yet. Written to settle whether OpenAlex could serve
  `get_paper`, `batch_resolve`, `search_papers`, `get_references`,
  `get_citations`, `recommend_papers` and `get_author` when S2 throttles.
- Observed claims name keyless responses saved by the 2026-12-09 probe for
  #926 (`probe/` and `obs/` files, not kept in the repository); each names the
  request it records.

## Claims

### 1. Looking up a work

- `GET /works/{id}` returns one work. The id may be an OpenAlex id (`W...`,
  case-insensitive, full URL accepted), `doi:` (or a bare DOI or doi.org URL),
  `arxiv:` (or an arxiv.org URL), `pmid:` (or the PubMed URL), `pmcid:` or
  `mag:`. Prefixes are case-insensitive. [source: singleton]
- arXiv is a lookup key. `arxiv:2305.18290` finds the work that holds arXiv's
  DOI for the paper (`10.48550/arXiv.2305.18290`); a version suffix is
  ignored; old-style ids such as `arxiv:hep-th/9711200` work. The work may be
  the published article when the preprint was merged into it. [source:
  singleton] [observed: `probe/oa.arxiv_lookup.*`, `works/arxiv:1706.03762`
  returned 200 and W2626778328, but `x-ratelimit-credits-used: 1`, although
  the docs call every singleton free and the `doi:` and `pmid:` singletons in
  the same run showed 0; the probe report's "0 credits" for it is wrong]
  The `arxiv:` form is billed as a list call: with a key, `works/arxiv:1706.03762`
  and `works/arxiv:2305.18290` each cost 1 credit, while `works/doi:10.1038/nature14539`
  in the same run cost 0. [observed: 2026-12-10, keyed, `x-ratelimit-credits-used`
  of each response; `/rate-limit` lists `singleton` at 0 credits] Why the
  `arxiv:` form is not billed as a singleton is [unverified].
- The work carries the arXiv id itself, as `ids.arxiv`
  (`https://arxiv.org/abs/1706.03762` for W2626778328), beside an arXiv
  location. [observed: 2026-12-10, `works/arxiv:1706.03762?select=id,doi,ids,locations`]
- A work can carry several DOIs; the `doi` filter and `/works/doi:...` match
  the work's own DOI or any location's DOI, so a preprint DOI finds the
  published work. [source: dois]
- A merged-away id answers `200` with the surviving record (compare the
  response `id`); a filter naming merged ids lists them in `meta.merged_ids`.
  The redirect is "a best-effort convenience, not a permanence promise". A
  deleted id is `404`. [source: singleton] [source: errors]
- Single-entity gets are free for every entity type. [source: singleton]
  [source: costs] [observed: `obs/s_pmid.h`, `works/pmid:29456894`, 200,
  `x-ratelimit-credits-used: 0`, `x-ratelimit-cost-usd: 0`]
- `select=` limits the returned fields. [source: quickref]
- arXiv's DOI finds the same work as the `arxiv:` form at no credit:
  `works/doi:10.48550/arXiv.<id>` and `works/arxiv:<id>` returned the same
  work for `1706.03762` (W2626778328, a conference paper), `hep-th/9711200`
  (W2166248051, the published article, whose own DOI is
  `10.1023/a:1026654312961`) and `1512.03385` (W2949650786, a preprint).
  Each `arxiv:` call cost 1 credit, each DOI call 0; the lower-cased
  `https://doi.org/10.48550/arxiv.hep-th/9711200` form also answered
  W2166248051. [observed: 2026-12-10, keyless, `x-ratelimit-credits-used`]
- `pmcid:` takes the id with or without its `PMC` prefix: `pmcid:PMC8005924`
  and `pmcid:8005924` both returned W3118615836, and the work lists it as
  `https://www.ncbi.nlm.nih.gov/pmc/articles/8005924`, without the prefix.
  `pmid:33782057` and `W3118615836` returned the same work. All four cost 0
  credits. [observed: 2026-12-10, keyless]

### 1b. Batch lookup

- `filter=doi:a|b|c` takes at most 100 values joined by `|`; use
  `per_page=100`. One call costs one list credit ($0.0001), not one per DOI.
  [source: filtering] [source: quickref] [observed: `probe/oa.batch.hdr`, 13
  DOIs, `credits-used: 1`]
- A request URL over 8,190 bytes is refused with a 400, `"error": "Request URL
  too long"`, and no credit is spent. 100 Wiley SICI DOIs
  (`10.1002/(sici)1097-0258(1998…)…`) made a 9,249-byte URL. The message
  suggests OQL in a POST body for a longer query. [observed: 2026-12-10,
  keyless]
- A SICI DOI, with its `(`, `)`, `<`, `>`, `:` and `;`, matches in a list
  call: `doi:10.1002/(sici)1097-0258(19980430)17:8<857::aid-sim777>3.0.co;2-e|10.1038/nature14539`
  returned both works. [observed: 2026-12-10, keyless, 1 credit]
- Both the short and the `https://doi.org/` form work; the response can hold
  fewer works than DOIs sent when two DOIs belong to one work. [source: dois]
- A DOI with no work is silently omitted (no error), the results are not in
  request order (the response's own `x_query.order` was "most cited
  (age-adjusted) first"), and DOIs come back lower-cased. [observed:
  `probe/oa.batch.json`: 13 sent including a fabricated one, `meta.count` 12]
  The docs state none of this. [unverified] That the order is never the
  request order: one call, one sample.
- Batch by OpenAlex id: the singleton page writes `filter=ids.openalex:W1|W2`,
  the quick reference `filter=openalex:W1|W2&per_page=100`. [source:
  singleton] [source: quickref] [observed: the `openalex:` form with 83 ids,
  1 credit: `probe/oa.nature14539_refs.hdr`]
- A list call keeps only the first 100 authorships per work; the single-work
  endpoint returns up to 5,000. [source: work-attrs] Each listed work carries
  `is_authors_truncated`: `filter=doi:10.1016/j.physletb.2012.08.020|10.1038/nature14539`
  returned the ATLAS Higgs paper with 100 authorships and `true`, and the
  Nature paper with 3 and `false`, at `cost_usd` 0.0001. [observed:
  2026-12-10, keyless]

### 2. Keyword search over works

- `search=` on works matches `title` and `alternate_titles`, `abstract`,
  `fulltext` (only works with `has_fulltext:true`, more than 60 million) and
  keywords. [source: searching]
- Scoped forms: `search.title`, `search.title_and_abstract`,
  `search.title_abstract_keywords` (what openalex.org searches by default),
  each with an `.exact` form, each once per request, combined with AND.
  `search.semantic` cannot be combined with another search parameter; only one
  of `search`, `search.exact`, `search.semantic` per request. [source:
  searching] [source: quickref] [source: semantic]
- `search.title` is answered as a parameter and matches titles: `search.title=Xception Deep learning with depthwise separable convolutions&per_page=1` returned the CVPR 2017 paper first (3 matches) at `x-ratelimit-cost-usd: 0.001`, a 10-credit search. [observed: 2026-12-11, keyless, one request]
- `search=software bill of materials&filter=publication_year:2020-2024,cited_by_count:>4&per_page=3` answered `200` with 64,792 matches, the three on SBOMs from 2023 with 85 to 247 citations, at `x-ratelimit-credits-used: 10`: a filtered `search` costs the same 10 credits as an unfiltered one. `search_papers` sends this form when Semantic Scholar is throttled (#952). [observed: 2026-12-11, keyless, one request]
- `search.title_and_abstract="software bill of materials"&filter=publication_year:2020-2026,cited_by_count:>0,to_publication_date:2026-12-11&sort=publication_date:desc&per_page=3` answered `200` with 179 matches, newest first, the latest dated 2026-11-28 and none after the `to_publication_date` bound, at `x-ratelimit-credits-used: 10`. The quoted phrase, the scoped search and the date filter are each accepted, and a sorted scoped search costs a search, not a list call. `search_papers_bulk` sends this form when Semantic Scholar is throttled (#953). [observed: 2026-12-11, keyless, one request]
- The filter spelling `field.search:` (`title.search`, `fulltext.search`,
  `default.search`) still works but is documented as deprecated in favour of
  the `search` parameter; `default.search` is a deprecated alias of
  `fulltext.search`. It costs the same as `search=`. [source: searching]
- Boolean syntax: uppercase `AND`, `OR`, `NOT`, parentheses, quoted phrases;
  adjacent words are `AND`; `NOT` binds tightest, then `AND`, then `OR`; a
  leading minus does not exclude. [source: searching]
- Default `search` stems and drops stop words; `search.exact` does neither.
  Wildcards (`machin*`, at least 3 characters before it) work only with
  `search.exact`; default `search` answers `400`. Fuzzy `term~1` and proximity
  `"a b"~5` exist. [source: searching]
- A GET URL is limited to 8,190 bytes (`400` beyond). [source: searching]
- A list or search request gets up to 5 seconds in the engine; past that
  `meta.timed_out` is `true` and the count and results are incomplete.
  [source: searching]
- Default order is `relevance_score`: text similarity, citations raising it by
  at most half (about 25% at 100 citations, 50% at 5,000), plus a small bonus
  for works carrying a keyword the search names. [source: searching]
- A loose match set sorts badly: "common criteria evaluation smart card" by
  `cited_by_count:desc` led with the GPT-4 report (87,927 matches); "deep
  learning" by `publication_date:desc` led with works dated 2027. [observed:
  `probe/oa.q3_cit.json`, `probe/oa.q1_date.json`]
- `rerank=true` reorders the top 100 of a relevance-sorted works search with a
  model and adds `rerank_score`; +10 credits per reranked page; `400` with
  another `sort`, `group_by`, `sample` or `search.semantic`. [source:
  searching] [source: costs]
- `sort=` accepts `cited_by_count`, `publication_date`, `display_name`,
  `works_count`, `relevance_score`; ascending by default, `:desc` for
  descending, comma-separated for several keys. `relevance_score` needs an
  active search. Sorting by `created_date` or `updated_date` needs a Member+ or
  Partner plan, and so do the `from_`/`to_created_date` and `_updated_date`
  filters (`403 Plan upgrade required`; a `429` until November 2026). [source:
  sorting] [source: quickref] [source: errors]
- Filters: `publication_year:2020-2024` (also `>`, `<`), `type`, `is_oa`,
  `cited_by_count:>100`, `has_abstract`, `has_fulltext`, `language`,
  `is_retracted`; `!` negates, commas AND, `|` ORs (up to 100 values); OR
  between different filters is not allowed. `/properties/works` lists all 193
  keys. [source: filtering] [source: quickref]
- Basic paging: `per_page` 1 to 100 (default 25), and `page * per_page` must
  not exceed 10,000. `per_page=200` still works but is deprecated. [source:
  paging]
- Cursor paging (`cursor=*`, then `meta.next_cursor`) reaches any depth but
  needs a free API key past the first page: keyless, following `next_cursor`
  returns `401`. [source: paging] [source: auth]
- A relevance-ranked cursor walk can repeat or skip a few works; add a
  `sort` on a stored field for an exact walk. [source: paging]
- Semantic search: `search.semantic=<text>`; title, abstract and venue are
  embedded with Qwen3-Embedding-0.6B (1,024 dimensions); input truncated at
  2,000 characters; at most 50 results per query; 1 request per second; a small
  boost for more-cited works. [source: semantic]
- Semantic search honours only 17 filters: `author.id`,
  `authorships.author.id`, `institution.id`, `institutions.id`,
  `authorships.institutions.id`, `authorships.institutions.lineage`,
  `primary_location.source.id`, `funders.id`, `publication_year`, `type`,
  `language`, `is_oa`, `open_access.is_oa`, `primary_location.license`,
  `has_abstract`, `has_fulltext`, `is_retracted`. Any other (`cited_by_count`,
  `topics.id`) returns `400`. [source: semantic]
- Whether semantic search pages past the first 50 is not stated. [unverified]
  One request with `page=2` would settle it.

### 3. References, citing works, related works

- `referenced_works` lists the OpenAlex ids a work cites, up to 5,000; only
  references OpenAlex matched appear, so it can be shorter than the printed
  list. `referenced_works_count` is its length. [source: work-attrs]
  [source: references] [source: citations]
- `GET /works/{W-id}/references` returns the printed reference list line by
  line (`raw_reference_string`, `raw_doi`, `work_id`, null when unmatched).
  It takes only an OpenAlex id (DOI or PMID forms "don't work here yet"), with
  no paging, `select` or filters. About 165 million works have a list.
  [source: references]
- Citing works: `filter=cites:<W-id>` (the work's `cited_by_api_url` is
  exactly that); `cites` is an alternate name of the `referenced_works` filter
  key. It lists the default corpus; add `corpus=all` for the expansion.
  [source: work-attrs] [source: filtering] [observed: `probe/oa.arxiv_attn_cites.hdr`,
  1 credit for a page of 10]
- The `cites` count can differ from the stored `cited_by_count`: for W2626778328
  the filter's `meta.count` was 127,135 against `cited_by_count` 130,935; for
  Nature 14539 108,360 against 113,416. [observed: `probe/REPORT.md` Set C]
  Since 8 December 2026 hidden pieces (supplements, figures) count once, as
  part of the work they belong to, which is "why `filter=cites:` with
  `corpus=all` can list more works than `cited_by_count` counts". [source:
  work-attrs] Which of these explains the gap seen is [unverified].
- A `cited_by` filter key exists; its semantics are [unverified] (the docs
  name the key and do not describe it). [source: filtering]
- OpenAlex links about 82% of printed references whose cited work is in
  OpenAlex, and estimates about 96% of the citations it serves are right
  (sample of about 110,000 references, November 2026). Links from Microsoft
  Academic Graph count only for works whose own reference list OpenAlex does not
  hold. A reference with no id is matched by text since November 2026. [source:
  citations] [source: references]
- The work dictionary lists no citation contexts, intents or "influential"
  flag. [source: work-attrs] [unverified] Absence is not proof.
- `related_works` holds up to 10 OpenAlex ids: the nearest neighbours of the
  work's title, abstract and venue among the embeddings of every titled work;
  paratext, errata, retractions, reviews, retracted works and works with the
  same title are never listed; the list can be short or empty. Recomputed for
  every work in October 2026; before then it was recent papers sharing the most
  topics. [source: work-attrs] [observed: for Nature 14539 the ten ids were
  textbook-like "Deep learning" titles with 0 to 28 citations, for
  W2626778328 translation-model papers: `probe/REPORT.md` Set C]
- Nothing in the docs is called "recommendations". The analogues are
  `related_works` (a single seed) and `search.semantic` with a paper's title
  and abstract as the query. Neither takes sets of positive and negative seed
  papers. [source: work-attrs] [source: semantic]

### 4. Authors

- `GET /authors/{A-id}`, or `/authors/orcid:<orcid>` (also the full ORCID
  URL). The ORCID lookup resolves through the primary ORCID or any
  `observed_orcids`; when several profiles share one the profile holding it as
  primary wins, then the one with most works. [source: singleton]
- Author search: `GET /authors?search=<name>`. [source: quickref] [source:
  searching]
- Works of an author take two steps: resolve the author id, then
  `/works?filter=authorships.author.id:A...`; `author_name:` is an unknown
  filter and a name in a works `search` matches titles, abstracts and full
  text. Alternatives: `filter=authorships.author.orcid:<orcid>`, or
  `raw_author_name.search:"first last"`, which with the quotes is scoped to one
  byline (unquoted, each token may match a different author). [source:
  quickref] [source: searching] [source: filtering]
- Only about one author profile in ten has an ORCID. Filterable on
  `/authors`: `has_orcid`, `is_claimed`, `works_count`, `cited_by_count`,
  `last_known_institutions.id`, `orcid`. [source: authors] [source: filtering]

### 5. Cost and limits

- What each kind of call costs, the per-second limits and the daily budget,
  with and without a key, are in [OpenAlex API keys and limits](openalex-auth.md).
  In short: a single entity is free, a list or filter call costs 1 credit and
  any text search 10, at $0.0001 a credit. [source: costs]

### 6. Freshness and coverage

- API data updates every night; a repeated search gives the same count "unless
  the data changed in between (we update it every night)". Reference lists
  update once a day in the afternoon UTC. [source: searching] [source:
  references]
- The free snapshot is quarterly; daily snapshot and sync filters need Member+
  or Partner. [source: sync] [source: filtering]
- Size: about 323 million core works, 295 million of them in the default view
  (the rest are mostly components); the expansion adds about 122 million (445
  million together); tens of thousands of works arrive daily. [source: corpus]
  [source: works-overview] The expansion is mostly datasets and
  single-repository records, minted once at the Walden cutover, and has not
  grown since. [source: corpus]
- Pulled works (about 118,000 retracted, withdrawn or removed) have been left
  out of default results since 19 November 2026; `include_pulled=true`
  restores them, and a filter on `is_pulled` or `is_retracted` does too.
  [source: quickref] [source: filtering] [source: corpus]

### 7. Recent changes (2025 to 2026)

- Walden went live 3 November 2025 with "190 million new works" (blog); the
  docs count the expansion at about 122 million. [source: walden] [source:
  corpus] The numbers are not reconciled. [unverified]
- Before February 2026 `mailto=` earned a higher limit; now it is ignored.
  `corpus=core|expansion|all` was added August 2026; `include_xpac` is
  deprecated and an error beside `corpus`. [source: deprecations]
- 14 November 2026: `volume` on works removed (use `parent_works`).
  7 December 2026: link types `volume` and `part` replaced by `subwork` and
  `component`, `relationship` renamed `link_type`, and the default view hides
  works that have a `component` or `data-series` link and no `subwork` link;
  `include_parts=true` restores them. The `doi`, `openalex`, `pmid`, `pmcid`,
  `arxiv` and `mag` filters find hidden works. [source: deprecations] [source:
  corpus]
- 8 December 2026: hidden pieces count once toward `cited_by_count`. [source:
  work-attrs]
- `related_works` redefined October 2026; reference matching changed November
  2026; MAG links retired for works with their own lists 25 November 2026.
  [source: work-attrs] [source: citations] [source: references]

## Where this project departs from the subject

Nothing departs yet: no code reads this page.

## Verdict per S2-backed operation

Lookup, batch DOI lookup, keyword search, references, citing works and author
search are supported (sections 1 to 4). Recommendations have analogues only
(`related_works`, `search.semantic`). Author works need two calls. S2 CorpusId,
ACL and DBLP ids have no listed OpenAlex lookup form (the S2 list is from
memory). [unverified]

## Not covered

- Semantic search live behaviour and its cost header (the cost page lists $1 per
  1,000 calls, so 10 credits; no call was made).
- The `cited_by` filter's semantics; the cause of the keyless 429 above.
- Response latency, and behaviour on a made-up key (no key used).

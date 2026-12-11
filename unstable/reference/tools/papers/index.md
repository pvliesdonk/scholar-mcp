# Papers

## `search_papers`

**Search Papers.** Read-only. Reaches outside the server.

Search for papers matching a query, ranked by relevance.

Use `search_papers_bulk` for the most-cited or the newest papers on a topic.

Usually completes in a few seconds. Returns at most 100 papers per call; a larger `limit` is capped at 100, so page further with `offset`.

Answers directly in normal use. Should the call run long it continues in the background and returns a job handle to poll with `get_job_result`.

Draws on the shared Semantic Scholar rate budget. While Semantic Scholar is throttled, OpenAlex may answer instead; `source` names which did. An OpenAlex paper has no `paperId`: look it up by the DOI in its `externalIds`.

**Parameters**

| Name              | Type                          | Default     | Description                                                                                                                                                                                                               |
| ----------------- | ----------------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `query`           | `string`                      | required    | A few distinctive keywords, such as `SBOM completeness accuracy embedded`. Each added term narrows the match, so a long query or a whole question can return a few unrelated papers or none. Plain text, no query syntax. |
| `fields`          | `compact \| standard \| full` | `"compact"` | Field set preset: `compact`, `standard` or `full`.                                                                                                                                                                        |
| `limit`           | `integer`                     | `10`        | Maximum results to return (max 100).                                                                                                                                                                                      |
| `offset`          | `integer`                     | `0`         | Pagination offset.                                                                                                                                                                                                        |
| `year_start`      | `integer \| null`             | `null`      | Earliest publication year (inclusive).                                                                                                                                                                                    |
| `year_end`        | `integer \| null`             | `null`      | Latest publication year (inclusive).                                                                                                                                                                                      |
| `fields_of_study` | `array of string \| null`     | `null`      | Filter by fields, such as `["Computer Science"]`.                                                                                                                                                                         |
| `venue`           | `string \| null`              | `null`      | Filter by venue name.                                                                                                                                                                                                     |
| `min_citations`   | `integer \| null`             | `null`      | Minimum citation count.                                                                                                                                                                                                   |

**Returns**

A mapping with `data` (list of papers), `total` and `source`, `s2` or `openalex`. A Semantic Scholar query of six or more terms that matched fewer than ten papers also carries `hint`, advice to retry with fewer keywords. When neither source could answer, an error mapping instead, with `retry_after_s` when a throttle says how long it holds.

**Field sets:**

- **compact**: `paperId`, `title`, `year`, `venue`, `citationCount`
- **standard**: compact + `authors`, `externalIds`, `abstract`
- **full**: standard + `tldr`, `openAccessPdf`, `fieldsOfStudy`, `referenceCount`

## `search_papers_bulk`

**Search Papers in Bulk.** Read-only. Reaches outside the server.

Find papers whose title or abstract contains the query, most cited or newest first.

Use it for the most-cited or the latest papers on a topic, or to collect many papers at once; use `search_papers` for the papers most relevant to a question. Matches are not ranked by relevance, so quote a concept of several words as a phrase to keep the papers on topic.

Returns at most 1,000 papers per call; a larger `limit` is capped at 1000, so read on by passing back the `next_offset` and `token` a result carries.

Answers directly in normal use. Should the call run long it continues in the background and returns a job handle to poll with `get_job_result`.

Draws on the shared Semantic Scholar rate budget, one request per call however many papers it returns. While Semantic Scholar is throttled, OpenAlex may answer from its first 100 matches instead; `source` names which did. An OpenAlex paper has no `paperId`: look it up by the DOI in its `externalIds`.

**Parameters**

| Name            | Type                          | Default       | Description                                                                                                                                                                                              |
| --------------- | ----------------------------- | ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `query`         | `string`                      | required      | Words that must all appear in the title or abstract, such as `"software bill of materials" vulnerability`. Supports `"phrase"`, `\|` for or, `-` to exclude a word, `*` after a prefix, and parentheses. |
| `sort`          | `citations \| newest \| none` | `"citations"` | `citations` (most cited first), `newest` (latest publication date first) or `none` (no particular order).                                                                                                |
| `fields`        | `compact \| standard`         | `"compact"`   | `compact` (title, year, venue, citation count, id) or `standard` (adds authors, external ids and the abstract, about ten times the size per paper).                                                      |
| `limit`         | `integer`                     | `20`          | Papers to return (max 1000). Every call fetches its 1,000 matches afresh, so ask for all you need in one call.                                                                                           |
| `offset`        | `integer`                     | `0`           | Position within the current set of 1,000 matches; pass `next_offset` from the previous result.                                                                                                           |
| `year_start`    | `integer \| null`             | `null`        | Earliest publication year (inclusive).                                                                                                                                                                   |
| `year_end`      | `integer \| null`             | `null`        | Latest publication year (inclusive).                                                                                                                                                                     |
| `min_citations` | `integer \| null`             | `null`        | Minimum citation count.                                                                                                                                                                                  |
| `token`         | `string \| null`              | `null`        | `token` from the previous result, whenever it carried one; keep the query, sort and filters the same.                                                                                                    |

**Returns**

A mapping with `data` (papers), `total`, the source's estimate of the papers matched, and `source`, `s2` or `openalex`. `next_offset` is present while the current 1,000 matches hold more papers, with `token` when those matches were read with one; at their end, `token` alone names the next 1,000. An OpenAlex answer reads no further than its first 100 matches and carries no `token`. A first call with an unquoted query of several words and no query syntax also carries `hint`, advice to quote the concept. When neither source could answer, an error mapping instead, with `retry_after_s` when a throttle says how long it holds.

**Example:** the ten most-cited papers on software bills of materials since 2020, with the concept quoted so every word does not match on its own:

```
{"query": "\"software bill of materials\"", "sort": "citations", "limit": 10, "year_start": 2020}
```

**Field sets:** `compact` and `standard` as for `search_papers`. Bulk search has no `full` set, because Semantic Scholar rejects `tldr` there.

## `get_paper`

**Get Paper.** Read-only. Reaches outside the server.

Fetch full metadata for a single paper.

A cached paper answers immediately. Otherwise the record is fetched and enriched; should that run long it continues in the background and returns a job handle to poll with `get_job_result`.

When the server's personal library (documents the operator obtained by hand) holds the paper, matched by its DOI or arXiv ID, the record also carries `library`: the entry's `citekey` plus a `file_exists` flag checked when the call is made.

A DOI, arXiv ID, PMID or PMCID is answered by OpenAlex or Semantic Scholar, each answering what the other lacks or cannot answer now, without waiting for a throttled one. A Semantic Scholar paper ID is answered by Semantic Scholar alone, an OpenAlex work ID by OpenAlex alone. Every record names the source that served it in `source`, `"s2"` or `"openalex"`; an OpenAlex record has the same shape, with Semantic Scholar's `paperId`, `tldr` and `fieldsOfStudy` when it can supply them, and null otherwise.

Draws on the shared Semantic Scholar rate budget.

**Parameters**

| Name         | Type     | Default  | Description                                                                                                                                                                                                           |
| ------------ | -------- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `identifier` | `string` | required | Paper identifier: DOI, S2 paper ID, arXiv ID (prefix with `ARXIV:`), ACM ID (`ACM:`), PubMed ID (`PMID:`), PubMed Central ID (`PMCID:`), or OpenAlex work ID (`W...`, as a record's `externalIds.OpenAlex` gives it). |

**Returns**

A mapping with full paper metadata and `source`, or `{"error": "not_found", "identifier": "..."}` when no source holds the paper. When a source that may hold it could not answer, the error is that source's: `rate_limited` (with `retryable: true` and, when known, `retry_after_s`), `upstream_error` or `openalex_unavailable`, with `identifier`. The mapping also carries `access_links`, labelled routes to the paper that the server itself never opens, when the paper has the identifiers a configured route needs. By default that is the doi.org link, so a paper without a DOI gets none. A paper the personal library holds also carries `library`, `{"citekey", "file_exists"}`; any other paper has no such key.

The record uses the `full` field set plus `journal` (name, volume and pages) and `publicationVenue` (the venue, with its ISSN for a journal).

Results are cached for 30 days. Identifier aliases (such as DOI to S2 ID) are cached permanently.

A record can also have [`access_links`](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/#access-links-for-licensed-papers): `{label, url}` routes to the paper, which the server works out again on each call. By default the list holds only the doi.org link, so a paper without a DOI gets no `access_links`. An operator can list library routes in its place or turn links off.

## `get_author`

**Get Author.** Read-only. Reaches outside the server.

Fetch author profile and publications, or search by name.

If *identifier* looks like a numeric S2 author ID, fetches the author directly. Otherwise performs a name search and returns up to 5 candidates for disambiguation.

A direct lookup returns one page of publications, `limit` long from `offset`; `next_offset` is present when more follow. Semantic Scholar can list fewer publications than `paperCount`, so the last page may end short of that count.

Answers directly in normal use. Should the call run long it continues in the background and returns a job handle to poll with `get_job_result`.

Draws on the shared Semantic Scholar rate budget.

**Parameters**

| Name         | Type      | Default  | Description                                               |
| ------------ | --------- | -------- | --------------------------------------------------------- |
| `identifier` | `string`  | required | S2 author ID (numeric string) or free-text author name.   |
| `limit`      | `integer` | `20`     | Publications per page (only used for direct ID lookup).   |
| `offset`     | `integer` | `0`      | Publication page offset (only used for direct ID lookup). |

**Returns**

A mapping with author data and a paginated `papers` list, plus `next_offset` when more publications follow, or `{"candidates": [...]}` for name searches.

Semantic Scholar sends an author's whole publication list at once, so every page is cut from one cached record: later pages cost no further request.

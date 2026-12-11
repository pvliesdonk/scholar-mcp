# 3.9

Paper lookups no longer stop when Semantic Scholar throttles or fails. `get_paper`, `batch_resolve`, `generate_citations`, `enrich_paper`, the PDF tools and `create_upload_link` ask OpenAlex first, and Semantic Scholar answers what OpenAlex lacks. Every paper answer names its source. With an OpenAlex key, `search_papers` and `search_papers_bulk` answer from OpenAlex while Semantic Scholar is throttled. Patent citations are matched to papers through CrossRef. A new setting, `SCHOLAR_MCP_ROUTES`, picks which source answers. `get_server_info` reports the routes, each source's health and the OpenAlex credits left. The Semantic Scholar-only tools now say whether a failure is worth retrying. See Upgrading: a paper OpenAlex serves while Semantic Scholar is throttled has no `paperId` or `tldr`.

## Upgrading

No step is needed to start the new version. Three cases call for a look:

- If an agent or prompt relies on `paperId` or `tldr` in a lookup: a paper is now looked up in OpenAlex first, and while Semantic Scholar is throttled or failing, its `paperId`, `tldr` and `fieldsOfStudy` come back null. The record carries `source: "openalex"` and its DOI in `externalIds`. To ask Semantic Scholar first, as earlier releases did, set `SCHOLAR_MCP_ROUTES="paper.lookup=s2,openalex;paper.lookup.batch=s2,openalex"`. A deployment with a Semantic Scholar key and no OpenAlex key keeps Semantic Scholar first without it ([#981](https://github.com/pvliesdonk/scholar-mcp/pull/981), [Choosing which source answers](https://pvliesdonk.github.io/scholar-mcp/unstable/use/enrichment/#choosing-which-source-answers)).
- If you run without a Semantic Scholar key and fetch patents with their citations: a cited title is no longer matched through Semantic Scholar but through CrossRef, and through OpenAlex when it has a key. To bring Semantic Scholar back, set `SCHOLAR_MCP_ROUTES=paper.search.known_item=s2,crossref` ([#992](https://github.com/pvliesdonk/scholar-mcp/pull/992)).
- If you run with an OpenAlex key: a search that finds Semantic Scholar throttled and OpenAlex unable to answer now ends at once with `rate_limited` and `retry_after_s`, where it used to wait for Semantic Scholar in a background job. A lookup behaves the same way ([#993](https://github.com/pvliesdonk/scholar-mcp/pull/993), [#994](https://github.com/pvliesdonk/scholar-mcp/pull/994)).

**Clients:** nothing beyond reconnecting. Every paper answer carries `source`, `"s2"` or `"openalex"`; a search result and each `batch_resolve` entry carry it too. An error from a Semantic Scholar-only tool carries `source` and `retryable`. `get_citation_graph` lists a seed Semantic Scholar does not hold under `not_found`. `get_server_info` gains a `providers` block.

**State:** the cache carries over. A new table keeps Semantic Scholar's answers for OpenAlex records and is created on first start; nothing is cleared.

**Security posture:** none. The server reaches no new host: OpenAlex and CrossRef were already in use.

## Paper lookups answer without waiting for Semantic Scholar

Semantic Scholar's rate budget is shared by every client of the server, and when it throttles, a lookup used to wait for it or move to a background job. In production on 2026-12-09, `get_paper` for the *Deep learning* paper was deferred by Semantic Scholar's rate limiting before OpenAlex answered ([#940](https://github.com/pvliesdonk/scholar-mcp/issues/940)). The epic that followed asks for a second source for basic lookups, not a fallback asked only once Semantic Scholar has failed ([#920](https://github.com/pvliesdonk/scholar-mcp/issues/920)).

A paper lookup now asks OpenAlex first. The issue behind the change found that Semantic Scholar "throttles under the server's normal load and lacks papers OpenAlex holds: 10 of 12 test papers against OpenAlex's 12 of 12." ([#949](https://github.com/pvliesdonk/scholar-mcp/issues/949))

Semantic Scholar remains the source for its own paper IDs and for papers OpenAlex does not hold. A paper it served before still comes from the cache. The route covers `get_paper`, `batch_resolve`, `generate_citations`, `enrich_paper`, `fetch_paper_pdf`, `fetch_and_convert` and `create_upload_link` ([#961](https://github.com/pvliesdonk/scholar-mcp/pull/961), [#963](https://github.com/pvliesdonk/scholar-mcp/pull/963), [#974](https://github.com/pvliesdonk/scholar-mcp/pull/974), [#975](https://github.com/pvliesdonk/scholar-mcp/pull/975), [#976](https://github.com/pvliesdonk/scholar-mcp/pull/976)). OpenAlex now answers an arXiv ID, a PMID, a PMCID and its own work ID, not only a DOI ([#962](https://github.com/pvliesdonk/scholar-mcp/pull/962)).

An OpenAlex record has the same shape as a Semantic Scholar one. It carries the arXiv ID, the journal, the venue and the publication types where OpenAlex holds them, so the PDF tools and `generate_citations` read it the same way ([#956](https://github.com/pvliesdonk/scholar-mcp/pull/956)). Three fields only Semantic Scholar has, `paperId`, `tldr` and `fieldsOfStudy`, are filled in by one request to Semantic Scholar by DOI per call. That request waits at most five seconds and is never retried, and it is skipped while Semantic Scholar is throttled or failing. Its answer is cached for 30 days, so a repeated lookup fills the fields even while Semantic Scholar is throttled ([#970](https://github.com/pvliesdonk/scholar-mcp/pull/970), [#983](https://github.com/pvliesdonk/scholar-mcp/pull/983), [Semantic Scholar fields on an OpenAlex record](https://pvliesdonk.github.io/scholar-mcp/unstable/use/enrichment/#semantic-scholar-fields-on-an-openalex-record)). A PDF cached under Semantic Scholar's paper ID is found again when OpenAlex serves the record ([#978](https://github.com/pvliesdonk/scholar-mcp/pull/978)).

Nothing needs enabling. A single lookup by identifier costs OpenAlex no credit, with a key or without one; a batch of DOIs costs one credit per hundred. An OpenAlex key, `SCHOLAR_MCP_OPENALEX_API_KEY`, raises the daily budget ([An OpenAlex API key](https://pvliesdonk.github.io/scholar-mcp/unstable/use/enrichment/#an-openalex-api-key)).

## Searches and patent citations keep working while Semantic Scholar throttles

With an OpenAlex key, `search_papers` and `search_papers_bulk` ask Semantic Scholar first and OpenAlex while Semantic Scholar is throttled or failing ([#993](https://github.com/pvliesdonk/scholar-mcp/pull/993), [#994](https://github.com/pvliesdonk/scholar-mcp/pull/994)). Before, "while S2 is throttled, a topical search waits on it" ([#952](https://github.com/pvliesdonk/scholar-mcp/issues/952)). The result carries `source`. An OpenAlex search result has no `paperId`; each paper holds its DOI and OpenAlex ID in `externalIds`, which `get_paper` accepts. Without an OpenAlex key, both tools wait for Semantic Scholar as before: OpenAlex bills a search at ten credits, and a keyless budget runs out after about a hundred.

Some searches always wait for Semantic Scholar, because OpenAlex cannot run them the same way. For `search_papers`, that is a `venue` or `fields_of_study` filter, or a page past the first 100 results. For `search_papers_bulk`, it is a `token`, a page past the first 100 matches, or a query using `|`, `*`, `~`, `+`, a word starting with `-`, or the words `AND`, `OR` and `NOT`. A bulk listing from OpenAlex has no `token` and leaves out works dated in the future ([Choosing which source answers](https://pvliesdonk.github.io/scholar-mcp/unstable/use/enrichment/#choosing-which-source-answers)).

`get_patent` matches a cited title without a DOI to a paper. That match waited on Semantic Scholar too, "though Crossref's `query.bibliographic` costs no credits" ([#951](https://github.com/pvliesdonk/scholar-mcp/issues/951)). It now asks Semantic Scholar when it has a key, then CrossRef, then OpenAlex when it has a key, each once, so a throttled source is skipped. The match stays unconfirmed and names its source ([#992](https://github.com/pvliesdonk/scholar-mcp/pull/992)).

## Choosing and watching the sources

`SCHOLAR_MCP_ROUTES` sets which sources answer a capability, in order: `capability=provider,provider` entries separated by semicolons. The capabilities are `paper.lookup`, `paper.lookup.batch`, `paper.search.known_item`, `paper.search.topical` and `paper.search.filtered`. The providers are `s2`, `openalex` and `crossref`, and `crossref` serves only `paper.search.known_item`. A route you name replaces the automatic one; the rest stay automatic. The server refuses to start on a name it does not know or a provider that does not serve the capability ([#971](https://github.com/pvliesdonk/scholar-mcp/pull/971), [configuration reference](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration/index.md)).

`get_server_info` reports the routes in effect and the health of each source under `providers`. For Semantic Scholar it gives the seconds it is still skipped after a throttle or a failure. For OpenAlex it gives the credits left today, the prepaid balance included, and the seconds each kind of call is held back ([#973](https://github.com/pvliesdonk/scholar-mcp/pull/973), [`get_server_info`](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/tools/server_info/index.md)).

The server keeps OpenAlex's budget for the calls that need it most. It tracks the credits OpenAlex reports and stops sending ten-credit searches once fewer than a tenth of the day's credits remain, so the one-credit batch calls keep working. A refusal holds back only the kind of call it concerns: a search that OpenAlex turns down as too broad does not stop lookups ([#988](https://github.com/pvliesdonk/scholar-mcp/pull/988), [How scholar-mcp spends the budget](https://pvliesdonk.github.io/scholar-mcp/unstable/use/enrichment/#how-scholar-mcp-spends-the-budget)).

## Clearer outcomes when Semantic Scholar cannot answer

Recommendations, references, citations, the graph tools and `get_author` still use Semantic Scholar alone. When it fails, they now say what to do. They used to report most failures as `upstream_error` with a status, "which says neither whether to retry nor whether S2 lacks the paper" ([#954](https://github.com/pvliesdonk/scholar-mcp/issues/954)). The error now carries `source: "s2"` and `retryable` ([#957](https://github.com/pvliesdonk/scholar-mcp/pull/957)):

| Semantic Scholar answered  | `error`          | `retryable` |
| -------------------------- | ---------------- | ----------- |
| 404                        | `not_found`      | false       |
| 429                        | `rate_limited`   | true        |
| 5xx                        | `upstream_error` | true        |
| 401 or 403, a rejected key | `upstream_error` | false       |

`get_citation_graph` and `find_bridge_papers` described a seed Semantic Scholar does not hold as a gap in the walk, "which tells the agent to retry something that won't change" ([#922](https://github.com/pvliesdonk/scholar-mcp/issues/922)). Such a seed is now reported as `not_found`, pointing to OpenAlex for the paper ([#964](https://github.com/pvliesdonk/scholar-mcp/pull/964), [When the graph is incomplete](https://pvliesdonk.github.io/scholar-mcp/unstable/use/citation-graphs/#when-the-graph-is-incomplete)).

Where another source follows on a route, a throttled or failing Semantic Scholar is left alone for a while instead of being asked on every lookup. Each throttle in a row doubles the wait, from one second up to a minute. After a server error or no answer, the server skips it for 30 seconds, doubling up to five minutes, and asks OpenAlex in the meantime ([#966](https://github.com/pvliesdonk/scholar-mcp/pull/966), [#967](https://github.com/pvliesdonk/scholar-mcp/pull/967), [Semantic Scholar throttling](https://pvliesdonk.github.io/scholar-mcp/unstable/use/background-jobs/#semantic-scholar-throttling)).

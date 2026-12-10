---
type: Reference
title: OpenAlex API keys and limits
description: How OpenAlex authenticates a request, what each kind of call costs, the per-second and daily limits with and without a key, and how it refuses a request.
subject_version: "OpenAlex help site (help.openalex.org), pages as served 2026-12-09"
valid_for: "The OpenAlex API access model as documented in December 2026; it changed several times in 2026, so re-check after 2027-03-01"
generated:
  by: process:researching-references
  at: 2026-12-09T21:00:00+00:00
verified:
  - {by: process:researching-references-refute, at: 2026-12-09T21:31:14+00:00}
stale_after: 2027-06-09T00:00:00+00:00
status: draft
sources:
  - id: auth
    title: OpenAlex help, "Authentication"
    resource: https://help.openalex.org/api/authentication.md
    accessed: 2026-12-09
  - id: errors
    title: OpenAlex help, "Errors"
    resource: https://help.openalex.org/api/errors.md
    accessed: 2026-12-09
  - id: costs
    title: OpenAlex help, "Example costs"
    resource: https://help.openalex.org/access/example-costs.md
    accessed: 2026-12-09
  - id: pricing
    title: OpenAlex help, "Pricing overview"
    resource: https://help.openalex.org/access/pricing.md
    accessed: 2026-12-09
  - id: paging
    title: OpenAlex help, "Page through Results"
    resource: https://help.openalex.org/api/paging.md
    accessed: 2026-12-09
  - id: searching
    title: OpenAlex help, "Search"
    resource: https://help.openalex.org/api/searching.md
    accessed: 2026-12-09
  - id: deprecations
    title: OpenAlex help, "Deprecations"
    resource: https://help.openalex.org/api/deprecations.md
    accessed: 2026-12-09
  - id: old-docs
    title: ourresearch/openalex-docs (archived 2026-07-23)
    resource: https://github.com/ourresearch/openalex-docs
    accessed: 2026-12-09
---

# OpenAlex API keys and limits

How OpenAlex decides whether to serve a request: the key, the cost of the
call, the budget, and the refusals. What each operation offers is in
[OpenAlex search, lookup and citation graph](openalex-search-and-graph.md).

## Scope

- Covers: passing a key, the cost of each kind of call, per-second and daily
  limits with and without a key, the 403 and 429 refusals, the `mailto`
  polite pool.
- Does not cover: the work object (see
  [OpenAlex work objects](openalex-works.md)), what the search and graph
  calls return, OQL, content downloads.
- Depended on by: `src/scholar_mcp/domain.py` (`_open_clients`),
  `src/scholar_mcp/_openalex_client.py` (`get_by_doi`, `OpenAlexRefusedError`).
- Observed claims name keyless responses saved by the 2026-12-09 probe for
  #926 (`probe/` and `obs/` files, not kept in the repository); each names the
  request it records.

## Claims

### Passing a key

- A key is passed either as an `api_key` query parameter or as
  `Authorization: Bearer <key>`; the page documents both forms. [source: auth]
  [pins: tests/test_openalex_auth.py::test_key_is_sent_to_openalex_only]
- A key is created on an openalex.org account. [source: auth]
- A key works only after its owner clicks an emailed activation link; until
  then requests with it get a 403 with the code `key_not_activated`.
  [source: auth] [pins: tests/test_openalex_client.py::test_get_by_doi_403_is_refused_not_absent]
- `POST https://api.openalex.org/api-keys` with an `email` returns a key in
  `pending_activation` state and mails the activation link. [source: auth]
  Scholar MCP does not use it (see below).

### Cost, limits and budget

- Rates per call: single entity free; list or filter 1 credit ($0.0001);
  search 10 credits ($0.001), including any `.search` filter; semantic search
  10 credits; rerank +10 per reranked page; group_by 1 credit on a list and 10
  on a search; PDF download $0.01. [source: costs] [source: searching]
  [observed: `probe/oa.q1_rel.hdr` search 10 credits; `oa.batch.hdr`,
  `oa.arxiv_attn_cites.hdr` 1 credit each]
- A free key gives $1 a day: 10,000 list calls, 1,000 searches or 500 reranked
  searches. Without a key it is $0.10: 1,000 list calls or 100 searches.
  [source: costs]
- A search call returns at most 100 results; deeper pages cost the same per
  call. [source: paging] [source: costs]
- Per-second limits: all requests 10 with no key (counted per IP address), 30
  with a free key or prepaid usage (every machine using the key shares it), 50
  on a Member or higher plan. A search with more than 5 `AND`/`OR`/`NOT`: 1, 2,
  2, 5 per second by tier (no key, free key, Member, Member+ or Partner).
  Semantic search: 1 per second on every tier. More than 10 OR'd `topics.id`,
  `primary_topic.id`, `concepts.id` or `concept.id` values: 1 per second.
  [source: auth]
- Until 27 June 2026 every caller could send 100 requests per second; the page
  does not say what changed on that date, only that older copies say 100.
  [source: auth]
- A new free account (made on or after 3 November 2026) spends its first $1 at
  up to $0.10 every 5 minutes; not for annual plans, prepaid usage or
  organization keys. [source: auth]
- A per-second `429` costs nothing and carries `reason` (`requests_per_second`,
  `broad_boolean_query`, `wide_or_filter`, `semantic_search`, `first_dollar`,
  `daily_budget`), `perSecondLimit`, `retryAfter` and `dailyRemainingUsd`; wait
  `Retry-After`. A few rarer `429`s (keyless traffic while search is under
  heavy load, a throttled account) carry no `reason`. [source: errors]
- Every response carries `X-RateLimit-Limit`, `-Remaining`, `-Credits-Used`,
  `-Reset` (seconds to midnight UTC); error responses cost 0 credits. [source:
  auth] [source: errors] [observed: the keyless 200 also carried
  `x-ratelimit-limit-usd`, `-remaining-usd`, `-cost-usd`,
  `-prepaid-remaining-usd`, `-onetime-remaining`; `x-ratelimit-limit: 1000`
  beside `x-ratelimit-limit-usd: 0.1`, so headers count credits at $0.0001;
  the 429 responses carried none of the `x-ratelimit-*` headers, only
  `retry-after`: `obs/s_pmid.h`, `obs/t_pmid.h`]
- Keyless list responses carry a `meta.notice`: "No API key, so this request
  shares one free daily budget ($0.10) with everyone on your network's IP
  address." [observed: `probe/oa.batch.json`] Keyless 429 bodies instead read
  "Insufficient budget. Keyless requests from this client, across every network
  it uses, share one free daily budget, and it is used up (resets at midnight
  UTC)." [observed: `obs/t_list.json`] The help pages state the scope of the
  keyless daily budget in neither form (per-IP is stated only for the
  per-second limit); whether the budget is per IP or per client fingerprint is
  [unverified].
- A keyless 429 that does not fit "budget spent": a `works/pmid:` get
  (User-Agent `research-client/1.0`) returned 200 with
  `x-ratelimit-remaining: 984`; in the same second nine parallel requests got
  `429 Insufficient budget` (`retry-after` 9671 to 9696 s). A separate keyless
  run (User-Agent `scholar-mcp-research/0.1`) still got 200s, including a
  10-credit search at 21:18:27, after those 429s began (21:18:24). [observed:
  `obs/*.h`, `probe/raw/oa.q1_rel.hdr`] Cause [unverified]: parallel burst,
  User-Agent, or client fingerprint; one paced call per User-Agent would tell.
- `GET /rate-limit` (free) shows budget and per-second limits but needs a key.
  [source: auth] [observed: keyless `obs/rl.json` returned `401 Authentication
  required`]
- Paid: prepaid usage in $1 steps, drawn after the free $1; annual plans give
  $20, $100 or $200+ a day. [source: pricing] [source: auth]
- With a key, `GET /rate-limit` costs nothing and returns the daily budget
  (`daily_budget_usd`, `credits_limit` 10,000), what is used and remaining,
  prepaid and one-time balances with their expiry, the per-second limits, and
  the cost of each endpoint class in dollars and credits (`singleton` 0,
  `list` 1, `search` 10, `semantic` 10, `search_rerank` 20, `content` and
  `text` 100). [observed: 2026-12-10, keyed]

### Refusals

- Exceeding the per-second limit or the daily budget returns
  `429 Too Many Requests` with a `Retry-After` header. [source: errors]
  [pins: tests/test_openalex_client.py::test_get_by_doi_429_is_refused_and_retryable]
- 4xx and 5xx responses cost no credits. [source: errors]
- An error body has the shape `{"error": "...", "message": "..."}`. [source: errors]
- The response to a malformed or unknown key is not documented.
  [unverified] A request with a made-up key would settle it.

### The `mailto` polite pool

- The Deprecations page says the polite pool was replaced by API keys before
  February 2026 and that `mailto` "is ignored". [source: deprecations] The
  archived docs repository still describes the polite pool, alongside a
  100,000-calls-a-day limit the current pages contradict. [source: old-docs]
- Whether the live API ignores `mailto` was not tested. [unverified] Comparing
  the rate-limit headers of a keyless request with and without `mailto` would
  settle it.

## Where this project departs from the subject

- Scholar MCP sends the key only as a Bearer header, never as `api_key=`, so
  the key stays out of URLs and request logs.
  [pins: tests/test_openalex_auth.py::test_key_is_sent_to_openalex_only]
- Scholar MCP does not create keys through `POST /api-keys`. The key arrives
  as `SCHOLAR_MCP_OPENALEX_API_KEY`, and a key the server created could not
  be written back to the environment (#619).
- Scholar MCP keeps sending `mailto:<contact_email>` in its User-Agent, which
  costs nothing whether or not OpenAlex still reads it.

## Not covered

- The status and body for an invalid (not merely unactivated) key.
- Whether a 403 for a disabled or revoked key carries its own `error` code.
- How OpenAlex scopes the keyless daily budget (IP address or client), and
  what triggered the `Insufficient budget` refusals while budget remained.

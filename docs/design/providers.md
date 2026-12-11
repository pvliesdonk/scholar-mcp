# Providers: a registry of upstream sources and their capabilities

Status: **approved in #932, being built** (design task
[#930](https://github.com/pvliesdonk/scholar-mcp/issues/930), for epic
[#920](https://github.com/pvliesdonk/scholar-mcp/issues/920) and its
refinement [#921](https://github.com/pvliesdonk/scholar-mcp/issues/921)).
Slices 1 to 9 are built; the [slices](#slices-for-refinement)
say which. The rest describes the design, not the code.

The registry is not specific to papers. A provider is an upstream service,
and it declares capabilities for any kind of record it serves: papers, books,
standards or patents. Epic #920 needs paper capabilities only, so they are
the only ones this design routes. The model leaves room for books, standards
and patents to move onto the same registry in a later refactor, without
reshaping it.

Each statement carries its provenance, as in the
[roadmap](roadmap.md): **[stated]** is the account holder's words,
**[evidenced]** has a durable locator, **[derived]** is synthesis in this
design. The three reference pages this rests on are `status: draft`; their
`[unverified]` items stay unverified here.

Inputs: the account holder's direction on #920 (2026-12-10) and their review
of the first draft on PR #932 (2026-12-10), research
[#926](https://github.com/pvliesdonk/scholar-mcp/issues/926) and its verdict,
and the references
[OpenAlex search, lookup and citation graph](reference/openalex-search-and-graph.md),
[OpenAlex API keys and limits](reference/openalex-auth.md),
[Crossref search and limits](reference/crossref-search-and-limits.md) and
[Semantic Scholar API](reference/semantic-scholar-api.md).

## Decisions for the account holder

Each has a recommended default; the rest of the page assumes the default.

1. **A provider has capabilities; it is not a "paper provider".** One
   provider object stands for one upstream service and declares capabilities
   namespaced by record kind (`paper.lookup`, later `book.lookup`). The
   alternative, one provider class per record kind, is rejected: Crossref
   already serves both paper DOIs and book chapters, and OpenAlex serves works
   and authors. One upstream has one rate budget and one health, so it needs
   one object. **[stated]** The account holder asked for the generalisation to
   be built into the architecture now, even though only papers need it yet.
   *Recommended: accept.*
2. **Failover is not waiting.** A route moves to its next provider without a
   request when a provider is known to be throttled, and after a single
   refused request otherwise; no retry ladder runs before the next provider is
   asked. Only the last provider in a route keeps today's retry and deferral.
   *Recommended: accept.* This is the one sense of "fallback" the design
   keeps; #920 ruled out the other one, a fallback tried after S2's retries
   ran out.
3. **OpenAlex answers paper lookups first, and S2 fills in the TLDR.** A
   lookup by identifier costs OpenAlex nothing. S2 goes first only for the
   identifiers only it resolves, and in a deployment with an S2 key and no
   OpenAlex key. An OpenAlex-served record lacks S2's `paperId`, `tldr` and
   `fieldsOfStudy`. **[stated]** The account holder counts the TLDR as the
   biggest loss. So S2 *augments* such a record with those three fields, but
   only while S2 is not cooling down: one request, no retry, never a wait
   (see [Augmentation](#augmentation)). When S2 is throttled, the record comes
   back without them, at once. Slice 1 adds the arXiv id and journal fields
   before OpenAlex goes first. *Recommended: accept*; the operator override
   (decision 6) restores S2 first.
4. **A record has one serving source; others only fill gaps.** The source
   that answered wins every field it supplies, citation count included.
   Augmenting sources fill fields left empty, as the enrichers do now.
   *Recommended: accept* (the account holder had no preference on citation
   counts).
5. **Paper search is three capabilities.** Known-item, filtered listing and
   topical search get separate routes. Topical search uses OpenAlex only with
   a key. *Recommended: accept.*
6. **One override variable**, `SCHOLAR_MCP_ROUTES`, replaces the automatic
   route of any capability the operator names, for every record kind, and the
   resolved routes appear in `get_server_info`. *Recommended: accept.*
7. **No `!`.** The change is additive against v3.8.0, and S2-first stays
   reachable through decision 6. *Recommended: accept*; see
   [Surface impact](#surface-impact).

## Vocabulary

- **Provider**: one upstream service behind the registry, such as `s2`,
  `openalex`, `crossref` and, later, `openlibrary` or `epo`. A provider wraps
  the client the service already builds; it adds no second HTTP client. It
  holds that upstream's health, which every capability it offers shares.
- **Record kind**: what a capability returns: `paper`, `book`, `standard`,
  `patent`. Each kind keeps its own record type (`PaperRecord`, `BookRecord`,
  `StandardRecord`).
- **Capability**: one kind of question a provider can answer about one record
  kind, for one kind of input, named `<kind>.<operation>`. `paper.lookup` for
  a DOI and `paper.lookup` for an S2 paper id are different capabilities,
  because Crossref answers the first and not the second.
- **Route**: the ordered list of providers that serve one capability.
- **Role**: a provider in a route *serves*; a provider outside it may
  *augment* a served record (the enrichment pipeline).

## Record kinds beyond papers

**[evidenced: `domain.py`, `_tools_books.py`, `_standards_client.py`,
2026-12-10]** The other record kinds already choose between sources, each
with its own mechanism:

| Kind | Upstreams today | How a source is chosen today |
|---|---|---|
| paper | S2, OpenAlex, Crossref | S2 serves; OpenAlex answers a DOI S2 lacks (#923); enrichers augment |
| book | Open Library, Google Books, Crossref (chapters) | Open Library serves `get_book`; the enrichment pipeline adds Google Books and Crossref chapter data |
| standard | IETF, NIST, W3C, ETSI, the synced Relaton, CC and CEN catalogues | `StandardsClient` picks a fetcher by the identifier's body (`_fetchers`) |
| patent | EPO OPS | one source |

**[derived]** These map onto the registry without changing its shape:

- A book source is a provider with `book.*` capabilities. Crossref then has
  `paper.lookup` and `book.chapter`, and one health for both.
- A standards body is an input kind. `standard.lookup` for an `RFC`
  identifier is accepted by the IETF provider only, just as
  `paper.lookup` for an S2 id is accepted by `s2` only. The standards
  fetchers already split their answers into the same outcomes the router uses:
  `None` or `[]` for absent, and `StandardsUpstreamError` for refused
  **[evidenced: the `_StandardsFetcher` docstring]**.
- A kind with one source, such as patents, has a route of length one, and so
  keeps its current behaviour (routing rule, step 4).

**[derived]** What is built now: the registry, the provider protocol and the
outcome types are written for any record kind, and nothing in them names
papers. Only `paper.*` capabilities are declared and routed. Moving books,
standards and patents onto the registry is a later refactor, outside #920.

## Paper capabilities

**[derived]** from #926's per-operation table and the references. A
capability is an operation crossed with an identifier kind, because providers
differ on both.

| Capability | Inputs | `s2` | `openalex` | `crossref` | Tools today |
|---|---|---|---|---|---|
| `paper.lookup` | DOI | yes | yes, free | yes, Crossref DOIs only (DataCite DOIs 404) | `get_paper`, `enrich_paper`, `fetch_paper_pdf`, `fetch_and_convert`, `create_upload_link` |
| `paper.lookup` | arXiv, PMID, PMCID | yes | yes; PMID free, `arxiv:` 1 credit, so that capability declares cost `list`; PMCID cost not measured | no | `get_paper`, `fetch_paper_pdf`, `fetch_and_convert`, `create_upload_link` |
| `paper.lookup` | S2 id, CorpusId, ACM, ACL, DBLP | yes | no | no | `get_paper` |
| `paper.lookup` | OpenAlex id | no | yes, free | no | none (new input) |
| `paper.lookup.batch` | DOI, arXiv, PMID, PMCID, OpenAlex id | yes, `/paper/batch` | yes, up to 100 DOIs for 1 credit, the other kinds one at a time | yes, list call at 1/s public | `batch_resolve`, `generate_citations` |
| `paper.search.known_item` | title or citation string | yes, `/paper/search/match` | yes, `search.title`, 10 credits | yes, `query.bibliographic`, list call | patent NPL resolution (`_npl_titles.py`) |
| `paper.search.filtered` | query matched in title and abstract; year, count, sort | yes, bulk search | yes, `search.title_and_abstract`, 10 credits (#953; a filter call without text costs 1) | yes, list call | `search_papers_bulk` |
| `paper.search.topical` | free text, relevance | yes | yes, 10 credits | weak (token match) | `search_papers` |
| `paper.references` | paper | yes | yes, `referenced_works`, 1 credit to resolve | deposited only, minority with DOI | `get_references` |
| `paper.citing` | paper | yes | yes, `filter=cites:`, 1 credit per 100 | no (members only) | `get_citations` |
| `paper.author` | author id, ORCID, name | yes | yes; name search 10 credits | no | `get_author` |
| `paper.recommend` | seed papers | yes | no (`related_works` is a partial analogue) | no | `recommend_papers` |
| `paper.tldr` | paper | yes | no | no | field of `get_paper` |

**[evidenced: #926 verdict]** Recommendations and TLDRs stay S2-only.
`get_citation_graph` and `find_bridge_papers` walk `paper.references` and `paper.citing` over many hops;
they stay on S2 in this design (see [Out of scope](#out-of-scope)).

## Provider declaration

**[derived]** Each provider declares, once, at service start:

- the capabilities it offers, each with the input kinds it accepts and its
  cost class: `free`, `list` or `search` (OpenAlex's 0, 1 and 10 credits;
  S2 and Crossref have no credits and declare `free` or `list` for their
  per-second pool);
- whether it is **configured**: for S2 and Crossref always; for OpenAlex
  always, with `keyed` true when `SCHOLAR_MCP_OPENALEX_API_KEY` is set;
- a **health** view the router reads without a request: `cooling_down()`
  (S2's shared limiter already has it, `RateLimiter.cooling_down`), and for
  OpenAlex a cooldown per cost class plus the remaining daily credits (see
  [OpenAlex budget](#openalex-budget)).

A sketch of the shape, for the feature issues to refine:

```python { .fragment }
@dataclass(frozen=True)
class Capability:
    kind: str  # "paper", "book", "standard", "patent"
    operation: str  # "lookup", "search.topical", ...
    inputs: frozenset[str]  # {"doi", "arxiv", "pmid"}
    cost: Literal["free", "list", "search"]


class Provider(Protocol):
    name: str  # "s2" | "openalex" | "crossref"
    capabilities: tuple[Capability, ...]

    def available(self, capability: Capability) -> Availability: ...
    async def call(self, capability: Capability, request: Any) -> Outcome: ...
```

The registry is a `Service` attribute next to the clients, built in
`_open_clients` from them, so tests replace a provider the way they replace a
client today.

## Outcomes of one provider call

**[derived]** Every call ends in one of three outcomes, and the router treats
each differently:

| Outcome | Meaning | Router |
|---|---|---|
| `answered` | a record or list | stop; this provider serves |
| `absent` | the provider does not hold it (404, empty list, a batch entry dropped) | ask the next provider |
| `refused` | throttled, budget spent, key rejected, 5xx | mark the provider's health; ask the next provider |

The coverage gap #920 names arrives as `absent`: S2 answers a DOI lookup for
*Deep learning* (`10.1038/nature14539`) with not found **[evidenced: #926
lookup table]**. Its incomplete records for that paper (right title, no DOI,
no venue, 0 citations **[evidenced: #920]**) appear only in search results,
where they are a ranking problem rather than a routing one. The design adds
no "unusable record" outcome. A test such as "the record carries the
identifier it was looked up by" would misfire on OpenAlex, which answers a
preprint DOI with the published work **[evidenced:
openalex-search-and-graph §1]**.

When every provider in a route ends `absent`, the tool answers `not_found` as
today. When at least one ended `refused` and none answered, the
tool answers with the shapes the tools already return: `rate_limited` with
`retryable: true` for a throttle, `openalex_unavailable` with
`retryable: false` for a rejected key **[evidenced:
`openalex_refusal_payload`, `s2_error_payload`]**. **[derived]** A new
`retry_after_s` field, from the earliest cooldown in the route, is added
beside them.

## Routing rule

**[derived]** For a call on capability *C* with input kind *k*:

1. Take *C*'s route and drop providers that do not accept *k*.
2. Drop, without a request, providers that are not configured, are in
   cooldown, or (for `search` cost) have spent their reserve.
3. Ask the remaining providers in order. Every provider but the last is
   asked once: S2 through `with_s2_try_once`, which raises
   `RateLimitedError` on a 429 and starts the shared cooldown. Stop at the
   first `answered`.
4. The last provider is asked as tools ask today. For S2 that means the
   retry ladder and, through `register_s2_tool`, deferral of the running body
   to a job.

**[evidenced: `_last_asked` in `_providers.py`, #989]** Step 4's "last
provider" is not positional. It is the last provider in the route that can
answer now or can wait (`Provider.waits`: S2 yes, OpenAlex no), and health
is read per capability (`unavailable(capability)`), so OpenAlex can hold
its search class while its free lookups stay open. A route ending in a held
OpenAlex, as the search routes do, then asks S2 as the last provider, with
the retry ladder and deferral, rather than asking S2 once and ending
`rate_limited` on its first 429. When no provider can answer now or wait,
the route's own last provider is asked. `lookup_batch` follows the same
rule per entry: S2 waits for an entry when no provider after it in the
route can answer now (`_held_batch_providers`).

**[evidenced: `_providers.py`, #940]** As built, step 2 never skips the
last provider: a route of one provider must keep today's behaviour, waiting
included, or an identifier only S2 resolves would answer `rate_limited` at
once during every cooldown. The paper record cache is read before the route
is asked, so a cached S2 record answers while S2 is skipped. A provider asked
once cannot defer the call, because `with_s2_try_once` refuses rather than
waits when a cooldown holds or starts while the call waits its
turn: under a throttle, many lookups queue on S2's spacing, and one 429
would otherwise hold every one of them for the new cooldown. The keepalive
probe and the PDF tools' bounded lookup, the other try-once callers, get the
same rule. A 5xx or a connection failure refuses without starting the shared
cooldown; only a 429 starts it. **[evidenced: `RateLimiter.throttled`,
#960]** The single try's cooldown starts at 1 s and doubles with each
throttle in a row, up to the retry ladder's 60 s, so S2 stays skipped for
longer the longer it keeps refusing. Requests in flight together when S2
starts refusing count as one throttle. Any answer from S2 other than a 429
(a record, a 404, a 5xx), on either path, restarts the count; a connection
failure does not. No `Retry-After` is read, because S2 is not known to send
one (semantic-scholar-api.md). A refusal S2 never sent a status for (a
skip, no answer) reports `status: null`.

**[evidenced: `FailureHold`, #959]** A 5xx or a request S2 never answered
(a connection failure or a timeout) starts S2's failure hold instead. It
is kept apart from the cooldown because it delays no request: step 2 skips
S2 while it holds, which only happens where another provider follows, so
an S2-only capability still asks S2 and its answer ends the hold. The hold
starts at 30 s, one request's timeout, and doubles with each failure in a
row up to 300 s; failures of requests in flight together count once. Any
answer from S2, a 404 or a 429 included, on either path, ends it. A lookup
skipped this way reports `upstream_error` with `status: null` and
`retryable: true`. The first lookup after each hold still waits out S2's
timeout when S2 hangs; the hold bounds how often, not how long. The PDF
tools' bounded lookup does not consult the hold, and its own 5 s bound
cancels the request without recording a failure.

Step 4 keeps today's behaviour for every S2-only capability, because S2 is
then the only and last provider. Step 3 is what #920's Done when needs: with
S2 in cooldown, a DOI lookup reaches OpenAlex without a request to S2 and
without a wait.

**[derived]** A core tool keeps `register_s2_tool`: S2 is still in its route,
so its description still names the shared rate budget, and the
`S2_BUDGET_PHRASE` check stays valid. The deferral signal fires only from
step 4, so a tool that got its answer from OpenAlex never defers.

## Automatic routes

**[stated]** Which source answers first depends on which sources the
deployment has keys for. **[derived]** The rule below turns that into a table
computed once at start from the configuration; it never reorders at run time.
Health only skips providers (step 2), it does not reorder them.

| Capability | Route | Why |
|---|---|---|
| `paper.lookup` (DOI, arXiv, PMID, PMCID) | `openalex`, `s2`, `crossref` | an OpenAlex DOI or PMID get is free with or without a key (an `arxiv:` get costs 1 credit) and found 12 of 12 test papers; S2 10, Crossref 10 [evidenced: #926] |
| `paper.lookup` (S2-only kinds) | `s2` | no other provider accepts them |
| `paper.lookup.batch` | `openalex`, `s2` | 1 credit per 100 DOIs; S2 `/paper/batch` takes the rest; Crossref's list pool is 1/s public |
| `paper.search.known_item` | `s2` if keyed, `crossref`, `openalex` if keyed | Crossref costs no credits; OpenAlex spends 10 |
| `paper.search.filtered` | `s2`, `openalex` if keyed | S2 bulk search already serves the tool; the tool's query makes an OpenAlex listing a 10-credit search, so keyless it would spend the shared budget as fast as topical search (#953); OpenAlex date sort returned future-dated works, so it is bounded by `to_publication_date` [evidenced: openalex-search-and-graph §2] |
| `paper.search.topical` | `s2`, `openalex` if keyed | a keyless OpenAlex budget is about 100 searches a day, shared [evidenced: openalex-auth] |
| `paper.references`, `paper.citing` | `s2`, `openalex` | S2 first keeps `paperId` chaining for the graph tools; OpenAlex serves papers S2 lacks |
| `paper.author` | `s2`, `openalex` | as above |
| `paper.recommend` | `s2` | S2-only |
| `paper.tldr` | `s2`, as augmenter only | see [Augmentation](#augmentation) |

The one key-dependent swap: **when S2 has a key and OpenAlex has none**,
`paper.lookup` and `paper.lookup.batch` put `s2` first. In that deployment S2 is the
only keyed source. A keyless OpenAlex client shares its per-second limit with
its IP address, and its daily budget refused requests the counters said it
could afford **[evidenced: openalex-auth]**. A keyed S2 still throttles
**[evidenced: #920, production 429s on 2026-12-09]**, so OpenAlex stays second
and step 2 skips S2 while it cools down.

**[evidenced: #949]** Built as `default_paper_routes` in
`_paper_providers.py`, which the registry, the configuration check and
`get_server_info` all read, so the route reported before the server runs is
the one it runs with. A key counts as set when its variable is not empty
(`env` reads an empty value as unset).
`get_paper` still reads the S2 paper cache before it asks the route
(`_cached_paper`), so a paper S2 served once is answered from that cache,
`source: "s2"`, with no request to either source; OpenAlex first changes
only who answers a paper neither cache holds. **[evidenced: #979]** What S2
answered the augmenter is cached by DOI (`s2_augment`), so a repeated lookup
of an OpenAlex-served paper asks S2 for its three fields once until that entry
expires, not once per call.

**[evidenced: `docker inspect ai-scholar-mcp`, variable names only,
2026-12-10]** Production sets `SCHOLAR_MCP_OPENALEX_API_KEY` since its restart
at 12:52 UTC that day, so it gets the routes in the table, including OpenAlex
for topical search. **[observed: `GET /rate-limit` with that key,
2026-12-10]** The key has the free $1 a day (10,000 credits), 30 requests per
second, and a prepaid balance of about $9.89 (98,930 credits) that expires on
2027-02-28 and is drawn after the free dollar. **[stated]** Prepaid credit
is there to be spent: funding the key is how an operator buys more OpenAlex
use, so the server spends it like the free dollar and needs no setting of its
own (see [OpenAlex budget](#openalex-budget)).

### The override

**[derived]** `SCHOLAR_MCP_ROUTES` names routes for some capabilities,
for example `paper.lookup=s2,openalex;paper.search.topical=s2`. It replaces those routes
whole and leaves the rest automatic. The value is validated at start, like
`SCHOLAR_MCP_ACCESS_LINKS`: an unknown capability or provider, or a provider
that lacks the capability, is a configuration error.

**[evidenced: #946]** Built: `parse_routes` and `check_routes` in
`_providers.py`, `paper_routes` in `_paper_providers.py`, checked in
`ProjectConfig.__post_init__`. The capabilities it takes are the ones the
providers declare, so today `paper.lookup` and `paper.lookup.batch`;
each later capability becomes routable as its providers declare it. A route
may leave a provider out: an entry no provider in the route takes comes back
`not_found`. `lookup_batch` follows the `paper.lookup.batch` route in its
configured order. Each provider answers the entries still open in as few
requests as it allows, and S2 waits on a throttle only for the entries it is
the last provider of, as in a single lookup.

### Visibility

**[derived]** `get_server_info` reports each capability's resolved route and
each provider's health (configured, keyed, cooling down, OpenAlex credits
left). Every answer names its serving source in `source` (already true for an
OpenAlex record since #923).

**[evidenced: #947]** Built as the `providers` block
(`_server_info_providers.py`): `routes` from the running registry, or from
the configuration before the lifespan runs, and `health` with each
provider's `keyed`, plus S2's `cooling_down_s` and `failing_s`. "Configured"
is left out: every registered provider is configured, so the field would
always read true. **[evidenced: #950]** OpenAlex's health adds
`credits_left` and `cooling_down_s` per cost class.

## OpenAlex budget

**[evidenced: openalex-auth]** Every successful OpenAlex response carries
`X-RateLimit-Remaining` (credits left today) and `X-RateLimit-Reset`; a
refused one carries only `Retry-After`, and a `reason` in the body for the
per-second kinds.

**[observed: keyed 200s, 2026-12-10]** A keyed response also carries
`X-RateLimit-Prepaid-Remaining-Usd` and `X-RateLimit-Onetime-Remaining`, the
balances drawn after the free dollar.

**[derived]** The OpenAlex provider records, from each 2xx response, the
spendable total: today's free credits left plus the prepaid balance. It also
records the reset time. `search`-cost capabilities skip OpenAlex when fewer
than a reserve of credits remain (proposed: 10% of the free daily limit, so
1,000 credits on a free key). The reserve keeps searches from starving the
1-credit batch and graph calls. Because prepaid credit counts towards the
total, a funded key searches until its prepaid balance is nearly gone, not
only until the free dollar is spent. **[stated]** That is the intent: an
operator who funds the key gets more use, with no extra setting.

**[evidenced: the account holder's OpenAlex usage page, 2026-12-10]** The
two headers are one balance in two units. The account page shows a single
prepaid balance of $9.89 that "kicks in after your daily budget runs out for
the day". The headers read $9.893 and 98,930 credits, the same amount. The
provider counts it once, from `X-RateLimit-Prepaid-Remaining-Usd`.

OpenAlex health is kept **per cost class**, not per provider, because its
refusals are scoped that way. A cooldown set by a `search` call must not
switch off free lookups:

- A 429 whose `reason` names a search limit (`broad_boolean_query`,
  `semantic_search`, `wide_or_filter`) cools only the `search` class, for
  `Retry-After`.
- `requests_per_second`, and any refusal of a `free` call, cools every class
  for `Retry-After`.
- `daily_budget`, or no reason with a `Retry-After` past an hour, cools the
  `list` and `search` classes until the reset. Whether a single-entity get
  still answers once the daily budget is spent is **[unverified]**. The
  `free` class stays open until a free call is itself refused.

S2 keeps one health for the provider, because its shared limiter already has
one cooldown for every S2 request **[evidenced: service-lifecycle.md]**.

Because the 429 carries no counters, the
provider learns the budget only from answers, so the reserve check is a guess
that errs toward skipping. What triggered the keyless `Insufficient budget`
refusals while credits remained is **[unverified]** (openalex-auth), so a
keyless deployment should expect refusals the counters do not predict.

**[evidenced: `OpenAlexBudget`, #950]** Built on the client, not the
provider: `OpenAlexClient` sends every request through its budget, so the
enricher and `enrich_paper`, which call the client directly, spend and
respect the same budget as the routes. This departs from the sketch above,
where only the router reads health. A call whose class is held, or a search
under the reserve, raises `OpenAlexRefusedError` without a request
(`local`), which every caller already reads as a throttle, with
`retry_after_s`. The provider's `unavailable()` reads the `free` class, the
class of a lookup. The reserve is 10% of `X-RateLimit-Limit`, the reasonless
threshold one hour, and a reasonless 429 with a shorter wait, or
`first_dollar`, cools every class like `requests_per_second`. A spent budget
sets the credits left to 0, and the reset seen in the last answer clears
them, so the budget reads as unknown again and skips nothing.

Crossref has no daily budget, only per-second pools **[evidenced:
crossref-search-and-limits]**; its provider wraps the existing pacing.

## Identity and the cache

**[evidenced: `_paper_cache.py`, `_cache.py`, #926]** `papers`, `citations`,
`refs` and `id_aliases` are keyed by S2 `paperId`; `openalex` and `crossref`
are keyed by DOI. An OpenAlex-served record has `paperId: null`, carries
`externalIds.OpenAlex` and `externalIds.DOI`, and is not written to `papers`.

**[derived]**

- `paperId` stays S2's id or null. It is never filled with another source's
  id. The S2 augmenter (see [Augmentation](#augmentation)) fills it with S2's
  own id when S2 answers.
- An agent chains from an OpenAlex-served record by DOI, which every S2 graph
  tool already accepts as `DOI:...`, or by `externalIds.OpenAlex`, which the
  `paper.lookup` capability starts to accept.
- OpenAlex works looked up by arXiv, PMID or PMCID are cached in a new
  alias table that maps each identifier to the work's DOI or OpenAlex id. The
  `openalex` table is not re-keyed. Both changes are additive to the schema.
  **[evidenced: `_doi_fallback.py`, #941]** As built, there is no alias
  table. An arXiv id is looked up by the DOI arXiv registers for it
  (`10.48550/arxiv.<id>`), which finds the same work as OpenAlex's `arxiv:`
  form at no credit, so it shares the DOI's `openalex` row. A PMID, PMCID or
  OpenAlex id is cached in the same table under the key OpenAlex's
  singleton takes (`pmid:<n>`, `pmcid:<n>`, `W<n>`), which no DOI can equal.
  The schema does not change, and a work reached by two ids is cached twice.
- An S2 record answered after an OpenAlex one (or the reverse) for the same
  paper is not merged into one cache row; each table keeps its source's view.
  An OpenAlex record that the S2 augmenter completed is not written to
  `papers` either, because that table holds S2's records only.

## Consumers of a looked-up record

**[evidenced: `git grep 'service.s2.' src/scholar_mcp/_tools_*.py`,
2026-12-10]** Besides `get_paper`, these tools resolve a paper through S2
before doing their own work:

- `fetch_paper_pdf` and `fetch_and_convert` (`_tools_pdf.py`) read
  `externalIds.DOI` and `externalIds.ArXiv` for the library copy and the
  arXiv download route. They already skip S2 when its limiter is cooling
  down, but only for the library lookup (`service.s2.limiter.cooling_down()`).
- `create_upload_link` (`_tools_upload.py`) resolves the identifier to a
  cache stem through `resolve_paper` and `service.s2.get_paper`.
- `enrich_paper` (`_tools_utility.py`) asks S2 for `externalIds` to find
  the DOI.
- `generate_citations` (`_tools_citation.py`) and `batch_resolve` called
  `service.s2.batch_resolve`, and #923 gave them OpenAlex for the DOIs S2
  lacks. Slice 5 (#942) moved both onto the route.

**[evidenced: #943]** `fetch_paper_pdf` and `fetch_and_convert` moved:
`_locate_paper_pdf` asks the `paper.lookup` route, so OpenAlex resolves a
paper while S2 is held, and its open-access URL is tried first as
`openalex_oa`. One paper keeps one cached PDF whichever source served the
record (`paper_pdf_stems`): the file is stored under S2's `paperId` when the
record or the alias table knows it, else under its DOI with the `DOI:`
prefix and the DOI lower-cased (`DOI:10.1038_nature14539.pdf`), else its arXiv id, else the caller's identifier, and every one of these is
probed before downloading. The alias table has no TTL and records every
identifier S2 resolved, so a file named by `paperId` is found from an
OpenAlex record whenever S2 once resolved the same DOI or arXiv id.
**[evidenced: #977]** Both tools, and `create_upload_link`, resolve through
`lookup_paper`, which runs the S2 augmenter on the route's record as
`get_paper` does, so an OpenAlex-served record gets S2's `paperId` while S2
is not held, and a file stored under it is found. `lookup_paper` also
records any record's `paperId` as the alias of its DOI, whichever source
served it, so a file named by `paperId` is found by DOI during a later S2
hold. That closes the case #943 left open: a file asked for by S2's own id
only, and later looked up by DOI while S2 is held. A record whose DOI S2
never named, while S2 is held, is still stored under the DOI. The
library-held path still resolves the record through S2 alone
(`_bounded_record`).

**[evidenced: #944]** `create_upload_link` moved too: it resolves the
identifier along the route, names the upload by the first of
`paper_pdf_stems`, counts a copy under any of them as already stored, and
with `replace=true` drops the PDF and Markdown under every one, so no
older copy is found in place of the upload.

**[evidenced: #945]** `enrich_paper` moved last: a DOI, in any spelling, is
used as given without a lookup, and any other identifier is resolved along
the `paper.lookup` route, so an arXiv id, PMID or PMCID reaches its DOI
through OpenAlex while S2 is held. When no source answers, the route's
refusal payload is returned (`rate_limited`, `upstream_error`, ...), which
names the source and keeps `retryable`; an S2 5xx is no longer reported as
`not_found`. Every consumer in this section is now on the route.

**[derived]** Each of these moved onto the `paper.lookup` route in its own
slice, after OpenAlex records came to carry `externalIds.ArXiv`, which the
PDF tools need to find the arXiv copy, and the journal fields, which the
OpenURL access links carry **[evidenced: `_access_links.py`]**.

## Augmentation

**[derived]** The registry decides who *serves*; the existing
`EnrichmentPipeline` keeps doing the *augmenting*. The two do not merge:

- `OpenAlexEnricher` runs only when `venue` is empty, and `CrossRefEnricher`
  only adds a `crossref_metadata` key a record lacks **[evidenced:
  `can_enrich` in `_enricher_openalex.py` and `_enricher_crossref.py`]**.
  Neither overwrites a served field, which is decision 4's rule.
- Enrichers ask the registry for a provider's health before calling it, so a
  throttled OpenAlex is not asked again from inside enrichment after the
  route skipped it.
- An enricher never runs on its own provider's record: an OpenAlex-served
  record skips `OpenAlexEnricher`.
- **The S2 augmenter** (#948, built: `_s2_augmenter.py`) covers
  `paper.tldr` (decision 3). On an OpenAlex-served record with a DOI, it asks
  S2 for `paperId`, `tldr` and `fieldsOfStudy` by `DOI:`, and fills in those
  of the requested field set that the record leaves empty. It is best-effort
  by construction:
  - it runs only when the route neither asked nor skipped S2
    (`RouteResult.consulted`), so a lookup S2 already refused or lacked is
    not asked again;
  - it reads the alias and paper cache first, and is skipped, without a
    request, while S2 cools down or is on its failure hold;
  - it asks once, with no retry (`retry=False`), and a 429 only starts the
    shared cooldown;
  - it runs outside the tool's S2 retry context, so a throttle never turns
    the call into a background job. `_bounded_record` in `_tools_pdf.py`
    already looks up a record this way **[evidenced]**;
  - `get_paper`, `batch_resolve` and `generate_citations` augment the whole
    call with one `/paper/batch` request per 500 DOIs rather than one request
    per paper, and keep what the requests that answered returned;
  - it waits at most 5 s. The request carries what is left of that bound as
    its timeout, so an S2 that never answers starts the failure hold as any
    unanswered request does. Time spent waiting for a turn on the shared
    rate limit never does: a turn that leaves less than a second is not
    sent, and one that comes past the bound is abandoned without a hold.
    A busy but healthy S2 is therefore never held as failing;
  - the completed record is not written to the paper cache, which holds S2's
    own records only. What S2 answered for each DOI goes to its own table,
    `s2_augment`, keyed by the lower-cased DOI: the fields asked for with S2's
    values, and whether S2 knew the DOI (#979). It is read after the paper
    cache, also while S2 is held, and answers only when it holds every field
    the call wants. An entry for a DOI S2 knew lasts 30 days, as `papers`
    does; one for a DOI S2 did not know lasts 7, so a paper S2 indexes later
    is picked up within a week. A request that S2 refuses, or that times out,
    caches nothing.

  When S2 is skipped, refuses or lacks the paper, the record keeps `tldr`,
  `fieldsOfStudy` and `paperId` null and is returned. The cost: while S2 is
  healthy, the first OpenAlex-served lookup of a DOI still spends one S2 request.
  That is the same S2 request an S2-first route would make, but it happens
  after the answer is in hand, so S2 delays the answer by its bound at most.

A record's `source` names the serving provider only; which enrichers added
fields is not reported, as today.

## Surface impact

**[evidenced: `git ls-remote --tags origin`, 2026-12-10]** v3.8.0 is the last
stable release and contains #923, so an OpenAlex-served `get_paper` record
(`source: "openalex"`, `paperId: null`) is shipped surface.

**[derived]** Assessed against v3.8.0 under the `!` rule in `AGENTS.md`:

- New fields (`retry_after_s`, provider health in
  `get_server_info`) and a new
  input kind (an OpenAlex id) are additive.
- With the default routes, `get_paper` for a DOI both sources hold returns
  OpenAlex's record where it returned S2's. While S2 is healthy, the S2
  augmenter restores `paperId`, `tldr` and `fieldsOfStudy`. While S2 is
  throttled, they are null for papers that had them **[evidenced:
  `work_to_paper`]**. Slice 1 (#939) maps `externalIds.ArXiv`, `journal`,
  `publicationVenue` and `publicationTypes`, which the mapping left out
  before **[evidenced: #926 working notes]**
  (see [Consumers of a looked-up record](#consumers-of-a-looked-up-record)).
  The shape is unchanged and already shipped; the
  previous behaviour stays reachable with `SCHOLAR_MCP_ROUTES=paper.lookup=s2,openalex`.
  That makes it not breaking by the rule, but it is the change an agent will
  notice, and the release notes must say so.
- No persisted table is re-keyed, and no environment variable changes
  meaning.

**[derived]** It does not ship atomically: each slice below leaves the server
working, and the routes table grows one capability at a time.

## Out of scope

- **[stated: #920]** Replacing S2 for the advanced layer, and sources other
  than S2, OpenAlex and Crossref.
- **[derived]** Multi-hop walks (`get_citation_graph`, `find_bridge_papers`)
  over OpenAlex. They stay on S2; #922 names the OpenAlex record in their
  not-found answers.
- **[derived]** Moving books, standards and patents onto the registry. The
  registry is built for any record kind (see
  [Record kinds beyond papers](#record-kinds-beyond-papers)), but only
  `paper.*` capabilities are declared in #920.
- **[stated]** A summarising tool over a downloaded and converted paper, of
  the kind markdown-vault-mcp has, is an idea the account holder is weighing
  as another way to get a short summary when S2's TLDR is missing. It would
  be a tool of its own, not a provider capability, and is not part of this
  design. Filed as
  [#933](https://github.com/pvliesdonk/scholar-mcp/issues/933).
- **[derived]** Querying several providers at once and merging their lists.

## Slices for refinement

**[derived]** Each slice is one behaviour, sized to the PR rule. Slice 2 is
the thin vertical one that proves the routing rule against #920's Done when.

1. **Record parity** (#939, built). `work_to_paper` maps `externalIds.ArXiv`
   from the work's `ids.arxiv` **[observed: W2626778328, 2026-12-10]**, or
   from arXiv's own DOI, plus `journal`, `publicationVenue` and
   `publicationTypes` (mapping in the
   [OpenAlex works reference](reference/openalex-works.md)).
   No routing changes.
2. **Registry core and DOI lookup** (#940, built: `_providers.py`,
   `_paper_providers.py`, `Service.registry`). The registry, the provider protocol and
   the outcome types, written for any record kind. Provider declarations for
   `s2` and `openalex` with their `paper.*` capabilities, the routing rule,
   and `get_paper` for a DOI routed through it:
   with S2 cooling down, the DOI is answered from OpenAlex without an S2
   request. Replaces `_openalex_fallback`.
3. **The S2 augmenter** (#948, built: `_s2_augmenter.py`) for `paperId`,
   `tldr` and `fieldsOfStudy` on OpenAlex-served records. While S2 comes
   first in the route it fills only the records S2 was not asked for (an
   OpenAlex work id); once OpenAlex comes first (slice 8) it covers every
   OpenAlex-served record.
4. **More lookup inputs** (#941, built). OpenAlex lookup by arXiv, PMID,
   PMCID and OpenAlex id, cached without an alias table (see
   [Identity and the cache](#identity-and-the-cache)). S2 takes every kind
   but an OpenAlex id, and OpenAlex every kind but one only S2 resolves
   (`CorpusId:`, `ACM:`, S2's own id), whose route stays S2 alone. An error
   status OpenAlex answers on this route is a refusal, not absence.
5. **Batch lookup** (#942, built: `lookup_batch` in `_paper_providers.py`,
   `openalex_batch` in `_doi_fallback.py`). `batch_resolve` and
   `generate_citations` through `paper.lookup.batch`, each entry routed as
   one lookup is. S2 answers its entries in one `/paper/batch` request. When
   the batch holds an entry only S2 resolves, S2 is that entry's last
   provider, so the request waits on S2 and the call can still defer; the
   other entries ride in the same request, which costs the call no time and
   lets S2's absence be final. Otherwise S2 is skipped while it cools down
   and asked once. An S2 error status or an unreachable S2 now ends each
   entry OpenAlex cannot answer, not the whole call.
   **[derived]** Departure from a plain list call: OpenAlex answers from the
   cache first, then two or more DOIs (arXiv ids as arXiv's DOI) in list calls
   of 100 at 1 credit each, then singletons, three at a time, for a lone DOI
   (a singleton costs no credit), a DOI the list left out (it may name a work
   under another DOI), a work whose authors the list cut
   (`is_authors_truncated`), and every PMID, PMCID and OpenAlex id. List calls
   also split by URL length, because OpenAlex refuses a URL over 8,190 bytes
   with a 400; a list call it rejects with any other 4xx sends its DOIs to
   singletons too.
6. **The PDF, upload and enrich tools on the `paper.lookup` route**, one slice per
   tool module (#943, #944, #945, built), with the S2 augmenter run on their
   record (#977, built).
7. **Override and visibility.** `SCHOLAR_MCP_ROUTES` (#946, built) and the
   routes and health in `get_server_info` (#947, built; OpenAlex credits
   with #950). The OpenAlex-first default (#949, built:
   `default_paper_routes`) lands after them and after slices 1, 3 and 6.
8. **OpenAlex budget** (#950, built: `_openalex_budget.py`). Header
   tracking, the reserve, and the per-class cooldowns.
9. **Known-item search** through Crossref and OpenAlex, used by the patent
   NPL resolver (#951, built: `CrossrefPaperProvider` and
   `match_known_item` in `_paper_providers.py`). Each source is asked once
   and none waits, S2 included, as before; S2's `waits` makes it the last
   asked when the others are held, which for this capability still means
   one request.
10. **Topical and filtered search** through OpenAlex (two slices). Topical
    is built (#952: `paper.search.topical`, the `_search` of S2 and of
    OpenAlex in `_paper_providers.py`). OpenAlex runs `search` with the year
    and citation bounds as a `publication_year` and `cited_by_count` filter,
    one request of `offset + limit` works cut to the page; a venue or
    field-of-study filter, or a page past `OPENALEX_SEARCH_WINDOW` (100, the
    documented `per_page` maximum), is input kind `query.s2`, which only S2
    serves, so S2 is the last provider and waits. An empty S2 page is an
    answer, not absence, so a search with no hits spends no credits.
    Filtered is built too (#953: `paper.search.filtered`, S2's bulk search,
    then OpenAlex's `_list`). OpenAlex runs `search.title_and_abstract`,
    which matches where S2's bulk search does, sorted by `cited_by_count` or
    `publication_date` and bounded by `to_publication_date:<today>`, which
    keeps the future-dated works out of a date sort. It costs 10 credits, not
    the 1 of a filter-only call, because the query is a search. A `token`, a
    page past the window, or S2-only query syntax (`|`, `*`, `~`, `+`, a
    leading `-`) or OpenAlex operator words (`AND`, `OR`, `NOT`) make the
    input kind `query.s2`.
11. **References and citing works** from OpenAlex for papers S2 lacks
    (two slices).
12. **Authors** from OpenAlex.
13. **Crossref as a lookup provider**, last in the DOI route.

Slice 2 depends on 1, and every later slice depends on 2. Slice 8 should land
before 9 and 10.

**The advanced layer needs no slice.** #920's second Done when clause asks
that every tool outside the core layer ends with an outcome the agent can act
on. S2-only tools already do: a throttle defers the running body to a job,
and a throttle that outlasts the retry deadline ends `rate_limited` with
`retryable: true` **[evidenced: `_body` and `_run_s2_body` in
`_s2_jobs.py`]**. A paper S2 lacks ends `not_found`. The two graph tools
#923 did not cover reported a seed S2 lacks as a partial walk instead; #922
makes them answer `not_found` with the OpenAlex record's name.

**[evidenced: `s2_error_payload`, #954]** Any other S2 HTTP error ended as
`upstream_error` with only a status, which said neither whether to retry nor
whether S2 lacks the paper. The payload now carries `source: "s2"` and
`retryable`: a 404 is `not_found` (`retryable: false`), a 429 `rate_limited`
and a 5xx `upstream_error` (both `retryable: true`), and any other status an
`upstream_error` retrying does not cure. A timeout already reaches the
model as pvl-core's "timed out, please retry", and a connection failure as
the boundary's fault message, which also says to retry later.

## Open, not blocking approval

- The reserve figure (10%) and the 1-hour threshold for treating a reasonless
  429 as a spent budget are guesses to tune in slice 8.
- Whether a single-entity get still answers once the daily budget is spent
  stays **[unverified]**. Settling it would mean spending the day's budget,
  so it waits for the first time production runs out. With the prepaid
  balance drawn after the free dollar, that may not happen before 2027-02-28.

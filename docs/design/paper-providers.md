# Paper providers: a registry of sources and capabilities

Status: **proposal, awaiting the account holder's approval** (design task
[#930](https://github.com/pvliesdonk/scholar-mcp/issues/930), for epic
[#920](https://github.com/pvliesdonk/scholar-mcp/issues/920) and its
refinement [#921](https://github.com/pvliesdonk/scholar-mcp/issues/921)).
Nothing here is built. Refinement cuts feature issues from the slices at the
end once the decisions below are settled.

Each statement carries its provenance, as in the
[roadmap](roadmap.md): **[stated]** is the account holder's words,
**[evidenced]** has a durable locator, **[derived]** is synthesis in this
design. The three reference pages this rests on are `status: draft`; their
`[unverified]` items stay unverified here.

Inputs: the account holder's direction on #920 (2026-12-10), research
[#926](https://github.com/pvliesdonk/scholar-mcp/issues/926) and its verdict,
and the references
[OpenAlex search, lookup and citation graph](reference/openalex-search-and-graph.md),
[OpenAlex API keys and limits](reference/openalex-auth.md),
[Crossref search and limits](reference/crossref-search-and-limits.md) and
[Semantic Scholar API](reference/semantic-scholar-api.md).

## Decisions for the account holder

Each has a recommended default; the rest of the page assumes the default.

1. **Failover is not waiting.** A route moves to its next provider without a
   request when a provider is known to be throttled, and after a single
   refused request otherwise; no retry ladder runs before the next provider is
   asked. Only the last provider in a route keeps today's retry and deferral.
   *Recommended: accept.* This is the one sense of "fallback" the design
   keeps; #920 ruled out the other one, a fallback tried after S2's retries
   ran out.
2. **OpenAlex answers lookups first by default**, because a lookup by
   identifier costs OpenAlex nothing. The one exception is a deployment with
   an S2 key and no OpenAlex key, where S2 goes first. S2 is also first for
   the identifier kinds only S2 resolves. The cost: an OpenAlex-served
   record has no S2 `paperId`, `tldr` or `fieldsOfStudy`. *Recommended:
   accept*; the operator override (decision 5) restores S2 first.
3. **A record has one serving source; others only fill gaps.** The source
   that answered wins every field it supplies, citation count included.
   Augmenting sources fill fields left empty, as the enrichers do now.
   *Recommended: accept* (the account holder had no preference on citation
   counts).
4. **Search is three capabilities.** Known-item, filtered listing and topical
   search get separate routes. Topical search uses OpenAlex only with a key.
   *Recommended: accept.*
5. **One override variable**, `SCHOLAR_MCP_PAPER_ROUTES`, replaces the
   automatic route of any capability the operator names, and the resolved
   routes appear in `get_server_info`. *Recommended: accept.*
6. **No `!`.** The change is additive against v3.8.0, and S2-first stays
   reachable through decision 5. *Recommended: accept*; see
   [Surface impact](#surface-impact).

## Vocabulary

- **Provider**: one upstream paper source behind the registry: `s2`,
  `openalex`, `crossref`. A provider wraps the client the service already
  builds; it adds no second HTTP client.
- **Capability**: one kind of question a provider can answer, for one kind of
  input. `lookup` for a DOI and `lookup` for an S2 paper id are different
  capabilities, because Crossref answers the first and not the second.
- **Route**: the ordered list of providers that serve one capability.
- **Role**: a provider in a route *serves*; a provider outside it may
  *augment* a served record (the enrichment pipeline).

## Capabilities

**[derived]** from #926's per-operation table and the references. A
capability is an operation crossed with an identifier kind, because providers
differ on both.

| Capability | Inputs | `s2` | `openalex` | `crossref` | Tools today |
|---|---|---|---|---|---|
| `lookup` | DOI | yes | yes, free | yes, Crossref DOIs only (DataCite DOIs 404) | `get_paper`, `generate_citations`, `enrich_paper` |
| `lookup` | arXiv, PMID, PMCID | yes | yes, free (`arxiv:` cost unverified) | no | `get_paper` |
| `lookup` | S2 id, CorpusId, ACM, ACL, DBLP | yes | no | no | `get_paper` |
| `lookup` | OpenAlex id | no | yes, free | no | none (new input) |
| `lookup.batch` | DOIs | yes, `/paper/batch` | yes, 100 DOIs for 1 credit | yes, list call at 1/s public | `batch_resolve` |
| `search.known_item` | title or citation string | yes, `/paper/search/match` | yes, `search.title`, 10 credits | yes, `query.bibliographic`, list call | patent NPL resolution (`_npl_titles.py`) |
| `search.filtered` | author, venue, year, count, sort; no text | yes, bulk search | yes, filter call, 1 credit | yes, list call | `search_papers_bulk` |
| `search.topical` | free text, relevance | yes | yes, 10 credits | weak (token match) | `search_papers` |
| `graph.references` | paper | yes | yes, `referenced_works`, 1 credit to resolve | deposited only, minority with DOI | `get_references` |
| `graph.citing` | paper | yes | yes, `filter=cites:`, 1 credit per 100 | no (members only) | `get_citations` |
| `author` | author id, ORCID, name | yes | yes; name search 10 credits | no | `get_author` |
| `recommend` | seed papers | yes | no (`related_works` is a partial analogue) | no | `recommend_papers` |
| `tldr` | paper | yes | no | no | field of `get_paper` |

**[evidenced: #926 verdict]** Recommendations and TLDRs stay S2-only.
`get_citation_graph` and `find_bridge_papers` walk `graph.*` over many hops;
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
  OpenAlex the remaining daily credits (below).

A sketch of the shape, for the feature issues to refine:

```python { .fragment }
@dataclass(frozen=True)
class Capability:
    operation: str          # "lookup", "search.topical", ...
    inputs: frozenset[str]  # {"doi", "arxiv", "pmid"}
    cost: Literal["free", "list", "search"]

class Provider(Protocol):
    name: str               # "s2" | "openalex" | "crossref"
    capabilities: tuple[Capability, ...]
    def available(self, capability: Capability) -> Availability: ...
    async def call(self, capability: Capability, request: Any) -> Outcome: ...
```

The registry is a `Service` attribute next to the clients, built in
`_open_clients` from them, so tests replace a provider the way they replace a
client today.

## Outcomes of one provider call

**[derived]** Every call ends in one of four outcomes, and the router treats
each differently:

| Outcome | Meaning | Router |
|---|---|---|
| `answered` | a usable record or list | stop; this provider serves |
| `absent` | the provider does not hold it (404, empty list, a batch entry dropped) | ask the next provider |
| `unusable` | a record that does not answer the question (below) | ask the next provider; keep the record as a last resort |
| `refused` | throttled, budget spent, key rejected, 5xx | mark the provider's health; ask the next provider |

`unusable` covers the coverage gap #920 names: for *Deep learning*
(`10.1038/nature14539`) S2 holds records with the right title but no DOI, no
venue and 0 citations **[evidenced: #920]**. The test is per capability and
cheap: a `lookup` record is usable when it carries the identifier it was
looked up by, or, for an S2-id lookup, a title. Search results are never
`unusable`; a short list is an answer.

When every provider in a route ends `absent` or `unusable`, the tool answers
`not_found` as today (with the best `unusable` record if one exists, marked
`incomplete: true`). When at least one ended `refused` and none answered, the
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
| `lookup` (DOI, arXiv, PMID, PMCID) | `openalex`, `s2`, `crossref` | an OpenAlex single-entity get is free with or without a key and found 12 of 12 test papers; S2 10, Crossref 10 [evidenced: #926] |
| `lookup` (S2-only kinds) | `s2` | no other provider accepts them |
| `lookup.batch` | `openalex`, `s2` | 1 credit per 100 DOIs; S2 `/paper/batch` takes the rest; Crossref's list pool is 1/s public |
| `search.known_item` | `s2` if keyed, `crossref`, `openalex` if keyed | Crossref costs no credits; OpenAlex spends 10 |
| `search.filtered` | `s2`, `openalex` | S2 bulk search already serves the tool; OpenAlex date sort returned future-dated works [evidenced: openalex-search-and-graph §2] |
| `search.topical` | `s2`, `openalex` if keyed | a keyless OpenAlex budget is about 100 searches a day, shared [evidenced: openalex-auth] |
| `graph.references`, `graph.citing` | `s2`, `openalex` | S2 first keeps `paperId` chaining for the graph tools; OpenAlex serves papers S2 lacks |
| `author` | `s2`, `openalex` | as above |
| `recommend`, `tldr` | `s2` | S2-only |

The one key-dependent swap: **when S2 has a key and OpenAlex has none**,
`lookup` and `lookup.batch` put `s2` first. A keyed S2 lookup is reliable
enough, and a keyless OpenAlex client shares its per-second limit with its IP
address. Whether production has an OpenAlex key is **[unverified]**
(openalex-auth "Not covered"); the default above does not depend on it.

### The override

**[derived]** `SCHOLAR_MCP_PAPER_ROUTES` names routes for some capabilities,
for example `lookup=s2,openalex;search.topical=s2`. It replaces those routes
whole and leaves the rest automatic. The value is validated at start, like
`SCHOLAR_MCP_ACCESS_LINKS`: an unknown capability or provider, or a provider
that lacks the capability, is a configuration error. The field follows the
`config-contract` skill when built.

### Visibility

**[derived]** `get_server_info` reports each capability's resolved route and
each provider's health (configured, keyed, cooling down, OpenAlex credits
left). Every answer names its serving source in `source` (already true for an
OpenAlex record since #923).

## OpenAlex budget

**[evidenced: openalex-auth]** Every successful OpenAlex response carries
`X-RateLimit-Remaining` (credits left today) and `X-RateLimit-Reset`; a
refused one carries only `Retry-After`, and a `reason` in the body for the
per-second kinds.

**[derived]** The OpenAlex provider records the last remaining count and its
reset time from each 2xx response. `search`-cost capabilities skip OpenAlex
when fewer than a reserve of credits remain (proposed: 10% of the day's
limit), so searches cannot starve the free lookups' neighbours: batch and
graph calls at 1 credit each. A 429 sets the cooldown to `Retry-After`; with
`reason: daily_budget`, or with no reason and a `Retry-After` past an hour,
the cooldown runs to the reset. Because the 429 carries no counters, the
provider learns the budget only from answers, so the reserve check is a guess
that errs toward skipping. What triggered the keyless `Insufficient budget`
refusals while credits remained is **[unverified]** (openalex-auth), so a
keyless deployment should expect refusals the counters do not predict.

Crossref has no daily budget, only per-second pools **[evidenced:
crossref-search-and-limits]**; its provider wraps the existing pacing.

## Identity and the cache

**[evidenced: `_paper_cache.py`, `_cache.py`, #926]** `papers`, `citations`,
`refs` and `id_aliases` are keyed by S2 `paperId`; `openalex` and `crossref`
are keyed by DOI. An OpenAlex-served record has `paperId: null`, carries
`externalIds.OpenAlex` and `externalIds.DOI`, and is not written to `papers`.

**[derived]**

- `paperId` stays S2's id or null. It is never filled with another source's
  id.
- An agent chains from an OpenAlex-served record by DOI, which every S2 graph
  tool already accepts as `DOI:...`, or by `externalIds.OpenAlex`, which the
  `lookup` capability starts to accept.
- OpenAlex works looked up by arXiv, PMID or PMCID are cached in a new
  alias table that maps each identifier to the work's DOI or OpenAlex id. The
  `openalex` table is not re-keyed. Both changes are additive to the schema.
- An S2 record answered after an OpenAlex one (or the reverse) for the same
  paper is not merged into one cache row; each table keeps its source's view.

## Augmentation

**[derived]** The registry decides who *serves*; the existing
`EnrichmentPipeline` keeps doing the *augmenting*. The two do not merge:

- `OpenAlexEnricher` runs only when `venue` is empty, and `CrossRefEnricher`
  only adds a `crossref_metadata` key a record lacks **[evidenced:
  `can_enrich` in `_enricher_openalex.py` and `_enricher_crossref.py`]**.
  Neither overwrites a served field, which is decision 3's rule.
- Enrichers ask the registry for a provider's health before calling it, so a
  throttled OpenAlex is not asked again from inside enrichment after the
  route skipped it.
- An enricher never runs on its own provider's record: an OpenAlex-served
  record skips `OpenAlexEnricher`.

A record's `source` names the serving provider only; which enrichers added
fields is not reported, as today.

## Surface impact

**[evidenced: `git ls-remote --tags origin`, 2026-12-10]** v3.8.0 is the last
stable release and contains #923, so an OpenAlex-served `get_paper` record
(`source: "openalex"`, `paperId: null`) is shipped surface.

**[derived]** Assessed against v3.8.0 under the `!` rule in `AGENTS.md`:

- New fields (`incomplete`, `retry_after_s`, provider health in
  `get_server_info`) and a new
  input kind (an OpenAlex id) are additive.
- With the default routes, `get_paper` for a DOI both sources hold returns
  OpenAlex's record where it returned S2's, so `paperId`, `tldr` and
  `fieldsOfStudy` become null for papers that had them **[evidenced:
  `work_to_paper`]**. The shape is unchanged and already shipped; the
  previous behaviour stays reachable with `SCHOLAR_MCP_PAPER_ROUTES=lookup=s2,openalex`.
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
- **[derived]** Books, patents and standards. Their sources already have
  their own routing (the book enrichment chain, EPO, the standards fetchers);
  folding them into this registry is a later question.
- **[derived]** Querying several providers at once and merging their lists.

## Slices for refinement

**[derived]** Each slice is one behaviour, sized to the PR rule; the first is
the thin vertical one that proves the routing rule against #920's Done when.

1. **Registry core and DOI lookup.** Provider declarations for `s2` and
   `openalex`, the routing rule, and `get_paper` for a DOI routed through it:
   with S2 cooling down, the DOI is answered from OpenAlex without an S2
   request. Replaces `_openalex_fallback`.
2. **More lookup inputs.** OpenAlex lookup by arXiv, PMID, PMCID and OpenAlex
   id, with the alias table; the `unusable` test for S2 records.
3. **Batch lookup.** `batch_resolve` through `lookup.batch`.
4. **Override and visibility.** `SCHOLAR_MCP_PAPER_ROUTES` and the routes
   and health in `get_server_info`.
5. **OpenAlex budget.** Header tracking, the reserve, and cooldown from
   `reason`.
6. **Known-item search** through Crossref and OpenAlex, used by the patent
   NPL resolver.
7. **Topical and filtered search** through OpenAlex (two slices).
8. **References and citing works** from OpenAlex for papers S2 lacks
   (two slices).
9. **Authors** from OpenAlex.
10. **Crossref as a lookup provider**, last in the DOI route.

Slices 2 to 10 depend on 1; 5 should land before 6 and 7.

## Open, not blocking approval

- The cost of an `arxiv:` singleton: one probe showed 1 credit where the docs
  say free **[unverified: openalex-search-and-graph §1]**. If it is billed,
  arXiv lookup drops to cost `list`; the route does not change.
- The reserve figure (10%) and the 1-hour threshold for treating a reasonless
  429 as a spent budget are guesses to tune in slice 5.

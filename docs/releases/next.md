# Next release

<!-- notes-range-end: 4b3cf2da053feb92e879b5906dba2b8ae7ffba31 -->

<!-- RELEASE-SUMMARY NEXT START -->
A new tool, `search_papers_bulk`, lists the papers on a topic ordered by
citation count or by date. `search_papers` drops its `sort` parameter,
which never changed the order. A DOI Semantic Scholar does not hold now
resolves through OpenAlex in `get_paper` and `generate_citations`, as it
already did in `batch_resolve`. Standards records are more accurate.
Joint ISO/IEC and IEEE publications report their joint body and ETSI
editions on approval report as drafts. W3C records list the specifications
they replaced, and a multi-word catalogue search matches every word in any
order. NIST Cybersecurity White Papers have records. A failing IETF, W3C,
NIST or EPO source is reported as an upstream failure instead of an empty
answer. The docling-serve conversion timeout is configurable. See
Upgrading.
<!-- RELEASE-SUMMARY NEXT END -->

## Upgrading

No step is needed to start the new version. Four cases call for a look:

- If you sync ISO, IEC or IEEE standards with `sync-standards`: run it once
  after upgrading. That run rewrites every synced record, even when
  upstream has not moved, so joint publications get their joint body.
  Until then, synced joint records keep the single body
  ([#907](https://github.com/pvliesdonk/scholar-mcp/pull/907),
  [Standards](../use/standards.md#joint-isoiec-standards)).
- If a client or prompt passes `sort` to `search_papers`: the parameter is
  gone, and a call that still sends it is refused. It never changed the
  order. Use `search_papers_bulk` with `sort="citations"` or
  `sort="newest"` for an ordered list
  ([#912](https://github.com/pvliesdonk/scholar-mcp/pull/912),
  [#915](https://github.com/pvliesdonk/scholar-mcp/pull/915)).
- If you convert PDFs with `use_vlm=true` and your VLM endpoint failed at
  times: Markdown cached as `_vlm.md` before this release is not checked
  again. A conversion in which every VLM call failed may sit in the cache
  as the enriched one ([#910](https://github.com/pvliesdonk/scholar-mcp/pull/910);
  re-checking it is [#909](https://github.com/pvliesdonk/scholar-mcp/issues/909)).
- If you run without `SCHOLAR_MCP_CONTACT_EMAIL`: Open Library requests are
  now spaced 1.1 s apart instead of 0.6 s, to stay within the rate Open
  Library allows anonymous requests. Set the contact email to keep 0.6 s
  ([#899](https://github.com/pvliesdonk/scholar-mcp/pull/899)).

**Clients:** nothing beyond reconnecting. One tool is new,
`search_papers_bulk`, and `search_papers` loses `sort`. `get_sync_status`
rows gain `removed`. `get_paper` can return a record with
`source: "openalex"` and a null `paperId`. A not-found from
`get_references` or `get_citations` can carry a `hint`.

**State:** most of the cache carries over. On first start, the server
clears the cached standards searches and every standards record it fetched
live (W3C, ETSI, ISO, IEC, IEEE), and fetches each again when it is next
needed.
It adds a `removed` column to the sync history, which reads 0 for runs
made before the upgrade. The NIST catalogue file is rebuilt under a new
name, so it includes the white papers.

**Security posture:** none changed. The one new setting,
`SCHOLAR_MCP_DOCLING_TIMEOUT_S`, sets how long the server waits for
docling-serve.

## Papers ordered by citations or date

`search_papers` ranks papers by relevance only. Its `sort` parameter was
passed to Semantic Scholar's relevance search, which takes no sort, so it
was ignored. The [issue](https://github.com/pvliesdonk/scholar-mcp/issues/831)
records the production call that showed it:
`search_papers("software bill of materials", sort="citations", …)` came
back with citation counts in the order 121, 12, 25, 11, 10, 29, 32, 4.

`search_papers_bulk` answers the questions the `sort` was meant for. It
lists the most-cited or the newest papers on a topic, and it returns many
papers in one call ([#915](https://github.com/pvliesdonk/scholar-mcp/pull/915),
[reference](../reference/tools/papers.md)). It uses Semantic Scholar's bulk
search, which matches papers whose title or abstract contains every word
of the query rather than ranking by relevance. Quote a phrase to keep it
together; the first page of an unquoted multi-word query carries a hint
saying so. `sort` takes `citations` (the default), `newest` or `none`.
Filters for year and minimum citations carry over from `search_papers`;
venue and field of study do not. Results page through `offset` and the
`token` the tool returns. It draws on the same shared Semantic Scholar
rate budget as the other paper tools. Nothing needs enabling.

## A DOI Semantic Scholar does not hold

`batch_resolve` already answered a DOI Semantic Scholar does not hold from
OpenAlex, while `get_paper`, `get_references` and `generate_citations`
answered not found. [The issue](https://github.com/pvliesdonk/scholar-mcp/issues/486)
used the *Deep learning* review in Nature (2015) as the example: "Being unable to cite one of the most-cited papers in the field
by its DOI is where a caller notices." Semantic Scholar holds that paper
only as stub records without DOI or citations
([comment](https://github.com/pvliesdonk/scholar-mcp/issues/486#issuecomment-7562279442)).

Now ([#923](https://github.com/pvliesdonk/scholar-mcp/pull/923)):

- `get_paper` returns OpenAlex's record in the same shape, with
  `source: "openalex"` and a null `paperId`. It is enriched through its DOI
  and carries access links and the personal-library mark like any other
  record.
- `generate_citations` cites that record.
- `get_references` and `get_citations` still answer not found, as OpenAlex
  supplies no citation data here, but add a hint naming the paper and
  pointing at `get_paper`.
- `batch_resolve` also recognises a DOI written without the `DOI:` prefix.

The fallback spends no Semantic Scholar requests.

## Standards

These changes serve the standards epic's aim that researchers can
"identify, locate, enrich, cite, and track standards" across the sources
the server supports ([#412](https://github.com/pvliesdonk/scholar-mcp/issues/412)).
None needs a setting.

**More accurate records.**

- A joint publication reports its joint body: `ISO/IEC`, `IEC/IEEE`,
  `ISO/IEC/IEEE` or `ISO/IEEE`. Before, ISO/IEC 27001:2022 came out as
  `"ISO"` or `"IEC"` depending on which dump was read
  ([#907](https://github.com/pvliesdonk/scholar-mcp/pull/907)). Synced
  records change at the next `sync-standards` run (see Upgrading).
- An ETSI edition still on approval reports `draft`, not `published`, and
  `get_standard` answers with the published edition when one exists
  ([#908](https://github.com/pvliesdonk/scholar-mcp/pull/908)).
- W3C records fill `supersedes`: `get_standard("HTML5")` lists Web Forms
  2.0 and Window ([#906](https://github.com/pvliesdonk/scholar-mcp/pull/906)).
- A `search_standards` query of several words matches records whose
  identifier or title contains every word, in any order, for ISO, IEC,
  IEEE, CC and CEN. Before, the words had to be adjacent and in order, so
  adding a word could [turn a hit into nothing](https://github.com/pvliesdonk/scholar-mcp/issues/820)
  ([#911](https://github.com/pvliesdonk/scholar-mcp/pull/911)).
- A sync that changes records also drops the cached searches that held the
  old copies ([#905](https://github.com/pvliesdonk/scholar-mcp/pull/905)).

**New coverage.** NIST Cybersecurity White Papers have records, CSWP 29
(CSF 2.0) among them. The NIST export listed 49 when the change was made,
four of them replaced or withdrawn. `get_standard` accepts forms such as
`NIST CSWP 29` and `NIST.CSWP.39upd1`, so a white paper's `superseded_by`
now leads to a record ([#917](https://github.com/pvliesdonk/scholar-mcp/pull/917)).

**Failures reported.** When IETF, W3C or NIST does not answer, a search
names the body in its `partial` and `failed_bodies` fields, as it already
did for the other bodies, and `get_standard` no longer answers not found
for a standard that exists ([#903](https://github.com/pvliesdonk/scholar-mcp/pull/903)).
`get_sync_status` reports how many records a sync deleted, in a new
`removed` field ([#904](https://github.com/pvliesdonk/scholar-mcp/pull/904)).

## PDF conversion

**A configurable timeout.** `SCHOLAR_MCP_DOCLING_TIMEOUT_S` sets how many
seconds the server waits for docling-serve to finish one conversion,
queueing included; the default is 600. `salmonumbrella`, sizing a deployment,
[asked for it](https://github.com/pvliesdonk/scholar-mcp/issues/810): "My
docling-serve is CPU-only, runs one worker and is shared with other
clients … when it does happen there is nothing on the Scholar MCP side an
operator can turn." Raise it for a slow or shared
docling-serve ([#916](https://github.com/pvliesdonk/scholar-mcp/pull/916),
[configuration](../reference/configuration.md)).

**An honest `vlm_used`.** `vlm_used` came from the configuration, not
from the conversion, so a `use_vlm=true` conversion in which every VLM
call failed was reported as enriched and cached in the enriched file
([#604](https://github.com/pvliesdonk/scholar-mcp/issues/604)). The server
now checks what the enrichment returned. When every attempt failed, the
result says `vlm_used: false` with `vlm_skip_reason:
"vlm_enrichment_failed"`, the standard conversion is cached instead, and a
later `use_vlm=true` call tries again
([#910](https://github.com/pvliesdonk/scholar-mcp/pull/910),
[VLM enrichment](../use/pdf-conversion.md#vlm-enrichment)).

## Books and patents

- An EPO server error, or no answer from EPO, comes back as
  `{"error": "upstream_error", "source": "epo", "retryable": true}`
  instead of the generic server fault, so the model can tell an EPO outage
  from a defect and retry later. `get_citing_patents` reports it instead of
  dropping the patent ([#902](https://github.com/pvliesdonk/scholar-mcp/pull/902)).
- `get_book` no longer caches a book without its authors when Open Library
  failed the author lookup. A book cached that way earlier gets its authors
  on the next `get_book` for it
  ([#900](https://github.com/pvliesdonk/scholar-mcp/pull/900)).
- Open Library requests follow the rate it allows: 1.1 s apart without a
  contact email, 0.6 s with one
  ([#899](https://github.com/pvliesdonk/scholar-mcp/pull/899)).

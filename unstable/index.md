# Scholar MCP

Scholarly papers, patents, books, standards and PDF conversion

What the server can reach, what it changes and who gets in is set out in the [security model](https://pvliesdonk.github.io/scholar-mcp/unstable/security-model/index.md).

## Where to go

- [Get started](https://pvliesdonk.github.io/scholar-mcp/unstable/get-started/index.md): a first success with the client you use.
- [Deploy](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/index.md): run it for real, in a container and behind authentication.
- [Use](https://pvliesdonk.github.io/scholar-mcp/unstable/use/index.md): get more out of its features.
- [Reference](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration/index.md): configuration, [tools](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/tools/index.md), resources, prompts and the command line.
- [Upgrade](https://pvliesdonk.github.io/scholar-mcp/unstable/upgrade/index.md): release channels and what changes when you move.
- [Contribute](https://pvliesdonk.github.io/scholar-mcp/unstable/contribute/index.md): change the project.

## Features

Scholar MCP exposes 33 tools that let LLM-powered applications search, cross-reference, and retrieve scholarly sources across four peer domains:

- **Papers**: full-text search (year, venue, field, citation filters); single-paper and batch lookup by DOI / S2 ID / arXiv / ACM / PubMed / PubMed Central / OpenAlex ID, with OpenAlex answering a DOI, arXiv ID, PMID or PMCID Semantic Scholar lacks, or cannot answer while it is throttled or down, and an OpenAlex work ID; author profile and name search; forward citations, backward references, BFS citation graph, shortest-path bridge discovery; recommendations from positive/negative examples; BibTeX/CSL-JSON/RIS citation generation, with book chapters CrossRef identifies cited as chapters of their book; OpenAlex enrichment (affiliations, funders, OA status, and concepts).
- **Patents**: search across 100+ patent offices via EPO OPS with CPC / applicant / inventor / jurisdiction filters; biblio, claims, description, family, legal and citations sections, with claims and description as Markdown and the description paged; NPL-to-paper resolution via Semantic Scholar (by DOI or arXiv ID, with unconfirmed title-matched candidates for the rest) and NPL-to-book resolution by ISBN via Open Library and paper-to-patent citation discovery; patent PDF download via EPO OPS; biblatex, CSL-JSON and RIS patent citations through `generate_citations`.
- **Books**: search by title/author/keywords via Open Library; lookup by ISBN or Open Library ID; subject recommendations. Papers with an ISBN are automatically enriched with publisher/edition/cover/subject metadata.
- **Standards**: identifier resolution, search, and metadata retrieval for NIST, IETF, W3C and ETSI, and for ISO, IEC, IEEE, Common Criteria and CEN/CENELEC from a locally synced catalogue, with optional full-text fetch and Markdown conversion via docling.
- **Personal library**: describe the documents you obtained yourself in a BibTeX file, and the fetch tools use your copies before any network source; records mark what you hold ([Personal library](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/index.md)).
- **Transfer links**: one-time HTTP links that move a PDF between the server and a client on another machine ([Transfer links](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/transfer-links/index.md)).
- **Cross-source Utility**: resolve up to 100 mixed identifiers (paper DOIs, patent numbers, ISBNs) to full metadata in one call.
- **PDF conversion**: [docling-serve](https://github.com/DS4SD/docling-serve) converts PDFs to Markdown, optionally with VLM enrichment for formulas and figures. Without an open-access link from Semantic Scholar the server looks elsewhere (ArXiv, PubMed Central, Unpaywall). An alternative version can be fetched by URL.
- **Background jobs**: slow work returns a job handle to poll with `get_job_result`, while a fast call or a cache hit answers directly.

Results are cached in a local SQLite database with per-table TTLs to reduce API calls and speed up repeated lookups.

Coverage by domain

Per-domain depth varies: papers have the richest tool surface and standards the least. That reflects public data availability, not a value hierarchy: writing a paper typically needs all four source types for citations and prior art. Parity work is tracked in [GitHub issues](https://github.com/pvliesdonk/scholar-mcp/issues) and [milestones](https://github.com/pvliesdonk/scholar-mcp/milestones), the roadmap shows intent, not a completeness commitment.

## Architecture

```
┌───────────────────────────────────────────────────────────────┐
│                       MCP Client                              │
│             (Claude Desktop, Claude Code, etc.)               │
└──────────────────────────┬────────────────────────────────────┘
                           │ stdio / HTTP / SSE
┌──────────────────────────▼────────────────────────────────────┐
│                  scholar-mcp (FastMCP)                        │
│                                                               │
│  ┌────────┐ ┌────────┐ ┌────────┐ ┌───────────┐ ┌──────────┐  │
│  │ Papers │ │Patents │ │ Books  │ │ Standards │ │   PDF    │  │
│  │  (10)  │ │  (4)   │ │  (3)   │ │    (3)    │ │   (4)    │  │
│  └────┬───┘ └────┬───┘ └────┬───┘ └─────┬─────┘ └─────┬────┘  │
│       │         │          │           │             │       │
│       + Cross-source Utility (1) · Job Polling (1)          │
│                                                               │
│  ┌────▼─────────▼──────────▼───────────▼─────────────▼────┐  │
│  │                  SQLite Cache (TTL)                    │  │
│  └───┬──────┬──────────┬───────┬──────────┬─────────┬─────┘  │
└──────┼──────┼──────────┼───────┼──────────┼─────────┼────────┘
       │      │          │       │          │         │
  ┌────▼───┐ ┌▼────────┐ ┌▼────┐ ┌▼──────┐ ┌▼───────┐ ┌▼──────┐
  │Semantic│ │OpenAlex │ │ EPO │ │ Open  │ │ NIST / │ │docling│
  │Scholar │ │   API   │ │ OPS │ │Library│ │  IETF /│ │ -serve│
  │  API   │ │         │ │     │ │       │ │  W3C / │ │(opt.) │
  │        │ │         │ │     │ │       │ │  ETSI  │ │       │
  └────────┘ └─────────┘ └─────┘ └───────┘ └────────┘ └───────┘
```

## What you can do

- **Survey a field**: "Find 20 papers on graph neural networks from 2020 to 2024 with at least 100 citations each and draft a literature review outline." Composes `search_papers` + `get_citations` + `enrich_paper`.
- **Find the most-cited work**: "List the ten most-cited papers on software bills of materials, then the newest from this year." Uses `search_papers_bulk`.
- **Trace a citation path**: "What's the shortest citation path from 'Attention is All You Need' to 'RLHF for dialogue agents'?" Uses `find_bridge_papers` + `get_citation_graph`.
- **Cross-reference prior art**: "For this patent family, list academic papers it cites and any books or standards that show up in the description." Composes `get_patent` + `batch_resolve` + standards/book enrichment.
- **Generate a bibliography**: "Emit BibTeX for these 30 DOIs with OpenAlex venue data." Uses `generate_citations`.
- **Look up a standard**: "What's the latest status of RFC 9000, and fetch the Markdown full text." Uses `resolve_standard_identifier` + `get_standard`.

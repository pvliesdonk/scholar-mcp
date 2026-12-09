---
okf_version: "0.2"
type: Index
title: External behaviour references
description: How things outside this repository behave, with the evidence.
---

# External behaviour references

An [Open Knowledge Format](https://github.com/pvliesdonk/claude-plugins/tree/main/plugins/open-knowledge-format)
v0.2 bundle. Each page records how something **outside** this repository
behaves, with a marker on every claim saying how it is known and a `[pins: ...]`
link to the test that asserts this project honours it.

`docs/design/` says what this project does and why. These pages say what the
world does. Read the relevant one before changing code that talks to it — the
`researching-references` skill explains when to write or refresh a page.

## Pages

| Page | Subject | Depended on by |
| --- | --- | --- |
| [EPO OPS image inquiry and retrieval](epo-ops-images.md) | How OPS advertises and serves patent page images | `_epo_client.py`: `_parse_pdf_instance`, `get_pdf`, `_fetch_pdf_page` |
| [EPO OPS throttling and fair-use quota](epo-ops-throttling.md) | The two independent limits OPS applies, and which path bills which bucket | `_epo_client.py`: `_check_throttle`, `_is_service_throttled`, every `service=` argument |
| [EPO OPS bibliographic responses](epo-ops-biblio.md) | Where OPS places the elements of a biblio response, and which sit outside `bibliographic-data` | `_epo_xml.py`: `parse_biblio_xml` |
| [EPO OPS full-text claims and description](epo-ops-fulltext.md) | The namespace, languages and element split of a claims or description response, and which publications answer 404 | `_epo_xml.py`: `parse_claims_xml`, `parse_description_xml` |
| [ISBNs in free-text citations](isbn-in-citation-text.md) | ISBN check digits, and the forms ISBNs take in EPO NPL citations | `_cache.py`: `checked_isbn13`; `_tools_patent.py`: `_attach_npl_books` |
| [EPO OPS published-data search range](epo-ops-search.md) | The default range, the 100-results-per-request limit and the 2,000-result cap | `_tools_patent.py`: `EPO_SEARCH_RANGE_MAX`, `search_patents` |
| [EPO OPS search query relations](epo-ops-cql.md) | How `=`, `all` and `any` read a multi-word term, and the limits on a query's terms | `_tools_patent.py`: `_build_cql`, `_cql_all_words`, `_cql_keyword_clauses` |
| [EPO OPS legal-status events](epo-ops-legal-events.md) | How OPS represents INPADOC legal events, and why they need no code dictionary | `_epo_xml.py`: `parse_legal_xml`; `_epo_client.py`: `get_legal` |
| [GitHub and git behaviour behind integration branches](github-integration-branches.md) | Up-to-date requirements, merge queue, branch filters, closing keywords, retargeting and merge methods | Template integration-branch workflow |
| [GitHub planning objects](github-planning-objects.md) | Milestones, issue relationships, and pull request design material | `roadmapping` and release automation |
| [GitHub repository security settings](github-repository-security-settings.md) | Private vulnerability reporting, Dependabot alerts, push protection and the security policy file | `bootstrap.yml` security job, `SECURITY.md` |
| [MCP model-facing text](mcp-model-facing-text.md) | Who reads each description field, how clients cut it, how FastMCP builds it from a docstring | `writing-model-facing-text` skill, `tests/test_model_facing_text.py` |
| [MCP tool outcomes and errors](mcp-tool-outcomes-and-errors.md) | A negative outcome versus a tool error, on the wire and in the logs, including pvl-core's `tool_boundary` | `designing-tool-outcomes` skill, `tests/test_tool_outcomes.py`, `_s2_jobs.py` |
| [Negative outcomes and faults outside MCP](negative-outcomes-and-faults.md) | How HTTP, gRPC, OpenTelemetry, GraphQL and language error models separate a valid "no" from a fault | Companion to the MCP outcomes page |
| [Pull request size and review effectiveness](pull-request-size.md) | What review studies, practice guides and coding-agent benchmarks say about lines, files and concerns per change | PR sizing rule in `AGENTS.md` and the `authoring-issues-prs` skill |
| [Semantic Scholar API behaviour](semantic-scholar-api.md) | Published rate limits, endpoint shapes and publication types (`BookSection` for a chapter), with historical throttle reports marked unverified | `_s2_client.py`, `_rate_limiter.py`, `_tools_graph.py` |
| [Google Books volume search](google-books-api.md) | ISBN search, result shape, and observed anonymous 429 | `_google_books_client.py`, `_enricher_google_books.py`, `_tools_books.py` |
| [How docling reports a failed VLM enrichment](docling-vlm-enrichment-failures.md) | What a docling-serve conversion returns when the VLM behind formula, code or picture enrichment fails, and how to detect it from the JSON document | `_docling_client.py`: `_convert_vlm`, `_enrichment_counts` |
| [PDF file header behaviour](pdf-file-header.md) | PDF 1.7's required header and HTTP Content-Type semantics | `_tools_pdf.py`: downloaded PDF and cache validation |
| [ETSI standards search data endpoint](etsi-standards-search.md) | The `data.php` JSON endpoint behind ETSI's search page, its row shape, status and supersession fields, and the request filter | `_standards_client.py`: `_ETSIFetcher`, `_normalize_etsi` |
| [Replaced-edition data for IETF, NIST and W3C](standards-supersession-sources.md) | Where each body's live service and Relaton dump says a document was replaced or withdrawn, and how far each covers it | #592; `_standards_client.py`: `_IETFFetcher`, `_NISTFetcher`, `_W3CFetcher` |
| [Relaton data dumps on the v2 branch](relaton-data-v2.md) | Which branch carries current data, and how a v2 record writes identifiers, stage, links, dates, relations and committee | `_sync_relaton.py`: `_yaml_to_record`, `_parse_tarball_sync`, `_remove_missing`; `_relaton_live.py`: `_identifier_to_relaton_slug` |
| [Book-chapter entries in BibTeX, biblatex, CSL-JSON and RIS](chapter-citation-entry-types.md) | `@incollection` versus `@inbook`, CSL `chapter`, RIS `CHAP`, the fields for the book, and missing authors | `_chapter_citation.py`, `infer_entry_type` in `_citation_formatter.py` |
| [Patent entries in biblatex, CSL-JSON and RIS](patent-citation-formats.md) | How the three formats represent a patent, and which kind codes mark an application at EP, US, WO and DE | `_patent_citation.py`, used by `_citation_formatter.py` |
| [Relaton bibitem titles](relaton-titles.md) | How ISO, IEC and IEEE Relaton records list a title's parts, its composed `main` title and its languages | `_sync_relaton.py`: `_full_title` (sync and `_relaton_live.py`) |
| [OpenURL 0.1 and 1.0 query strings](openurl.md) | The keys, identifier forms and encoding of OpenURL 0.1 and Z39.88-2004 KEV links, and hybrid links | `_access_links.py`: the `{openurl}` placeholders |
| [CrossRef work journal fields](crossref-works.md) | ISSN, volume, issue, pages and container title of a CrossRef work | `_access_links.py`: `_crossref_details` |
| [CrossRef book-chapter fields](crossref-book-chapter-fields.md) | Chapter and parent-book fields of a CrossRef work, how often publishers fill them, the `is-part-of` link, and `type:book-chapter` title queries with their yield for DOI-less S2 chapters (2 of 37) | `_enricher_crossref_chapter.py`; #593; #745 (not built) |
| [Crossref search, batch lookup, references, citations and rate limits](crossref-search-and-limits.md) | DOI lookup and batch, search and sorting, deposited references, citation counts without citing lists, and the per-pool limits for single-record and list requests | nothing yet; #926 (Crossref as an alternative to S2) |
| [Open Library answers for missing records and rate limits](openlibrary-error-statuses.md) | The status a missing record gets on each JSON endpoint the client calls, and the documented rate limits | `_openlibrary_client.py`: `_get`, `OpenLibraryUnavailableError` |
| [Open Library tables of contents](openlibrary-table-of-contents.md) | Where an edition keeps its table of contents, the entry shape, and coverage for academic chapter books (0 of 305 with numbered or paged entries) | #744 (no code yet); `_openlibrary_client.py`: `get_by_isbn` fetches the record |
| [OpenAlex work objects](openalex-works.md) | The work fields Scholar MCP reads and how they map onto an S2-shaped paper | `_openalex_client.py`: `work_to_paper`, `work_venue`; `_enricher_openalex.py`; `_tools_utility.py` |
| [OpenAlex API keys and limits](openalex-auth.md) | Passing a key, the cost of each kind of call, per-second limits and the daily budget, and the 403 and 429 refusals | `domain.py`: `_open_clients`; `_openalex_client.py`: `get_by_doi`, `OpenAlexRefusedError` |
| [OpenAlex search, lookup, citation graph and budget](openalex-search-and-graph.md) | Lookup by DOI, arXiv and other ids, batch lookup, keyword and semantic search, references, citing and related works, authors, and the 2026 API changes | nothing yet; #926 (OpenAlex as an alternative to S2) |
| [DOIs in free-text citations](doi-in-citation-text.md) | DOI syntax, and the forms a DOI takes in EPO non-patent literature citations | `_epo_xml.py`: `extract_doi`; `_tools_patent.py` NPL resolution |
| [Bibliography manager BibTeX exports](bibliography-manager-exports.md) | How Zotero, Better BibTeX, JabRef, Mendeley, BibDesk, KBibTeX, calibre, EndNote, Citavi and Paperpile write `file`, `keywords`, `number`, arXiv, DOI, ISBN and citation keys; CSL-JSON as an alternative | `_library.py`: `_resolve_file`, `_file_candidates`, `_is_record`, `_unescape`, `_to_entry`'s `number`, `_arxiv_id`, `_arxiv_id_from_url`, `normalize_arxiv_id`, `_first_isbn`, `_isbn_key`, `_split_list`, `normalize_number` |

## Vendored sources

`sources/epo-ops/` holds the EPO artefacts the pages cite. Obtain fresh copies
from <https://www.epo.org/en/searching-for-patents/data/web-services/ops>, which
is also where the reference guide is downloaded. They are vendored rather than
linked because the portal gates them behind a login, and a URL alone would not
let the next reader check a claim.

No EPO document carrying a restricted-distribution marking is reproduced here,
in whole or in part. Where one would have been the obvious source, the pages say
so and cite what is public instead. Only the ones this project's code depends on are
kept — the register, CCD and CPC schemas are not, and neither is the reference
guide PDF, which at 4.8 MB the repository's large-file hook refuses. Its
passages are quoted in the pages instead.

## Known gaps

- The Semantic Scholar issue reports need retained request and response
  evidence before the draft page's historical claims can be promoted from
  `[unverified]`. The Google Books draft also needs a successful no-match
  response and a keyed quota response.

**Whitespace in the vendored files was normalised** by the repository's
`trailing-whitespace` and `end-of-file-fixer` hooks. Verified whitespace-only:
`diff -w` against the captures is empty, and each file parses. Expect a
whitespace diff when re-capturing, and check it with `diff -w` before concluding
EPO changed something.

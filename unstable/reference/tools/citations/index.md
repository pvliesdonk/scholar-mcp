# Citations

## `generate_citations`

**Generate Citations.** Read-only. Reaches outside the server.

Generate formatted citations for papers and patents.

Papers resolve through OpenAlex or Semantic Scholar, each answering what the other lacks or cannot answer now. A DOI, arXiv ID, PMID or PMCID goes to either, a Semantic Scholar paper ID to Semantic Scholar alone, and an OpenAlex work ID to OpenAlex alone. Papers can be enriched with OpenAlex and CrossRef metadata. Patent numbers such as `EP1234567A1` may be mixed into `paper_ids`; they are resolved through EPO and come out as patent entries. Entries keep the order of `paper_ids`. The output is BibTeX, CSL-JSON or RIS.

Enrichment fans out per paper, so a large batch can take a while; such a call answers with a job handle to poll using `get_job_result` instead of the citations themselves.

Resolving papers draws on the shared Semantic Scholar rate budget; patent numbers do not.

**Parameters**

| Name              | Type                        | Default    | Description                                                                                                                                                                                               |
| ----------------- | --------------------------- | ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `paper_ids`       | `array of string`           | required   | Paper identifiers (S2 IDs, DOIs, arXiv IDs, `PMID:` and `PMCID:` IDs, OpenAlex work IDs, etc.) and patent numbers (`EP1234567A1`, `US11234567B2`), in the order the citations should appear. Maximum 100. |
| `citation_format` | `bibtex \| csl-json \| ris` | `"bibtex"` | Output format: `bibtex`, `csl-json` or `ris`.                                                                                                                                                             |
| `enrich`          | `boolean`                   | `true`     | Look up OpenAlex and CrossRef metadata for papers with a DOI: fills a missing venue, and cites a book chapter in its book with editors and pages. False skips the lookups.                                |

**Returns**

`{"format": ..., "output": ...}` where `output` is the formatted text: papers as `@article`-style entries, a book chapter found through CrossRef (`enrich` only) as BibTeX `@incollection`, CSL `chapter` or RIS `CHAP`, and patents as biblatex `@patent`, CSL `patent` or RIS `PAT` entries. Unresolved identifiers are included as comments in the comment style of the chosen format, each with its reason: `not found` for a paper no source holds (`rate_limited`, `upstream_error` or `openalex_unavailable` when a source that may hold it could not answer), or the EPO outcome for a patent (`not_found`, `epo_not_configured`, `rate_limited`, `epo_unavailable`, `invalid_patent_number`, `resolve_failed`).

When nothing resolves, `{"error": "no_papers_resolved", "failed": [...], "errors": [{"identifier": ..., "reason": ...}, ...]}`. Other failures return an error mapping.

The key is `output` rather than `citations` because the CSL-JSON formatter emits its own `citations` key, which would collide.

**BibTeX output** includes entry type inference (`@article`, `@inproceedings`, `@incollection`, `@misc`, `@book`), proper author formatting (`{Last}, First`), title casing preservation, DOI, arXiv eprint fields, and special character escaping. Papers with `book_metadata` (ISBN or publisher) are emitted as `@book` entries with `publisher`, `edition`, and `isbn` fields.

A paper is emitted as `@inproceedings` when Semantic Scholar reports it as a conference paper, and otherwise when its venue name contains conference, proceedings, workshop, or symposium. The first rule matters because venue names such as "Neural Information Processing Systems" and "Computer Vision and Pattern Recognition" contain none of those words. The same inference drives the CSL-JSON `paper-conference` type and the RIS `CONF` tag.

A book chapter is emitted as `@incollection` when enrichment finds a CrossRef `book-chapter` record for its DOI. Its `title` and `author` are the chapter's; `booktitle` is the book. Where CrossRef has them, the entry also gets the book's `editor`, the chapter's `pages`, and `publisher`, `address`, `edition` and `isbn`. A chapter with no author or editor is still emitted as a chapter, without those fields. A paper Semantic Scholar marks as a conference paper stays `@inproceedings`, even though CrossRef files proceedings volumes such as LNCS as books. With `enrich` set to false no CrossRef lookup runs, so a chapter is inferred like any other paper. CSL-JSON writes a chapter as `type: "chapter"` with `container-title`, `editor`, `page`, `publisher`, `publisher-place`, `edition` and `ISBN`; RIS writes `TY - CHAP` with `T2` (book title), `A2` (editors), `SP`/`EP`, `PB`, `CY`, `ET` and `SN`.

**CSL-JSON output** puts a JSON document in `output`, so reaching the entries means parsing that string: it is `{"citations": [...], "errors": [...]}`, whose citations array contains standard CSL-JSON objects compatible with Zotero, Mendeley, Pandoc, and other CSL processors. Book entries use `type: "book"` with `publisher` and `ISBN` fields.

**RIS output** uses standard RIS tags (`TY`, `AU`, `TI`, `PY`, `JO`/`BT`, `DO`, `UR`, `AB`, `ER`). Book entries use `TY - BOOK` with `PB` (publisher) and `SN` (ISBN) tags.

In CSL-JSON output, papers that fail to resolve go in the errors array. When all papers fail, a structured error is returned: `{"error": "no_papers_resolved", "failed": [...]}`.

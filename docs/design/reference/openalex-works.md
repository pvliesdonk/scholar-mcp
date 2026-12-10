---
type: Reference
title: OpenAlex work objects
description: The fields of an OpenAlex work that Scholar MCP reads, and how they map onto an S2-shaped paper record.
subject_version: "OpenAlex API, work object docs at openalex-docs 8cec9db, observed September 2026"
valid_for: "The OpenAlex works API as documented and served in September 2026"
generated:
  by: process:researching-references
  at: 2026-09-28
stale_after: 2027-03-28
status: draft
sources:
  - id: work-object
    title: OpenAlex docs, "Work object"
    resource: https://github.com/ourresearch/openalex-docs/blob/8cec9dba1ee17af56e5de4666f63650a02fb798b/api-entities/works/work-object/README.md
    accessed: 2026-09-28
  - id: work-attrs
    title: 'OpenAlex help, "Works: Attributes"'
    resource: https://help.openalex.org/data/works/attributes.md
    accessed: 2026-12-09
  - id: filtering
    title: OpenAlex help, "Filter"
    resource: https://help.openalex.org/api/filtering.md
    accessed: 2026-12-09
  - id: deprecations
    title: OpenAlex help, "Deprecations"
    resource: https://help.openalex.org/api/deprecations.md
    accessed: 2026-12-09
  - id: work-types
    title: OpenAlex help, "Work types"
    resource: https://help.openalex.org/data/work-types.md
    accessed: 2026-12-10
---

# OpenAlex work objects

The OpenAlex work fields this project reads. The venue enricher uses one of
them; `batch_resolve`'s DOI fallback maps a whole work onto the S2 field names
(#478).

## Scope

- Covers: `title`, `publication_year`, `cited_by_count`, `type`, `biblio`,
  `primary_location`,
  `best_oa_location`, `open_access`, `authorships`, `ids`, `doi`, `id`,
  `abstract_inverted_index`, `referenced_works` and `referenced_works_count`.
- Does not cover: concepts, topics, funders, affiliations (read by
  `enrich_paper` through `_select_enrichment_fields`), or filtering and paging.
- Depended on by: `src/scholar_mcp/_openalex_client.py` (`work_to_paper`,
  `work_venue`), `_enricher_openalex.py`, `_tools_utility.py` (`batch_resolve`).

## Claims

### Identity and bibliographic fields

- `title` is exactly the same as `display_name`. [source: work-object]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_compact_has_exactly_the_compact_keys]
- `title` may be null, for about 2.3 million of roughly 465 million works.
  [source: work-attrs]
- The `work-object` source above is the archived `ourresearch/openalex-docs`
  repository; the current field dictionary is the help site's "Works:
  Attributes" page. [source: work-attrs]
- `publication_year` is an integer year; `cited_by_count` is the integer
  number of works citing this one. [source: work-object]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_compact_has_exactly_the_compact_keys]
- `primary_location.source.display_name` names the venue, for a journal
  article the publisher's journal. [source: work-object]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_compact_has_exactly_the_compact_keys]
- `primary_location` and `best_oa_location` can be null. [observed: the live
  record for 10.1038/nature14539 on 2026-09-28 had a `best_oa_location` whose
  `pdf_url` was null; a null location object itself was not observed]
  [unverified] for the whole object. The mapper tolerates both.
  [pins: tests/test_tools_utility.py::test_openalex_fallback_tolerates_missing_objects]

### External identifiers

- `ids` lists every known external identifier as a URI where possible: `doi`,
  `mag`, `openalex`, `pmid`, `pmcid`. Keys for null IDs are omitted.
  `ids.doi` repeats `doi`, and `ids.openalex` repeats `id`. [source: work-object]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_standard_maps_authors_ids_and_abstract]
- The docs type `mag` as an integer; the live record served it as the string
  `"2919115771"`. [source: work-object] [observed: `curl
  https://api.openalex.org/works/doi:10.1038/nature14539` on 2026-09-28]
  The mapper converts it to a string either way.
- The current dictionary lists the `ids` keys `openalex`, `doi`, `mag`,
  `pmid`, `pmcid`, plus `isbn` on books, and no `arxiv`. A live work did carry
  `ids.arxiv` (`https://arxiv.org/abs/1706.03762`), and `ids.arxiv` is a
  filter key. [source: work-attrs] [source: filtering] [observed: keyless
  `GET /works/doi:10.48550/arXiv.1706.03762` on 2026-12-09]
  [pins: tests/test_openalex_client.py::test_work_to_paper_maps_the_arxiv_id_journal_and_venue]
- How often an arXiv preprint's work carries `ids.arxiv` is [unverified]:
  one work was checked. arXiv's own DOI (`10.48550/arXiv.<id>`) also names
  the id; OpenAlex serves that DOI lower-cased (`10.48550/arxiv.1706.03762`).
  [observed: keyless `GET /works/W2626778328` on 2026-12-10]
  [pins: tests/test_openalex_client.py::test_work_to_paper_takes_the_arxiv_id_from_arxivs_doi]

### Type, venue and bibliographic details

- `type` holds one value of a controlled vocabulary of 25 work types,
  including `article`, `review`, `conference-paper`, `book`, `book-chapter`,
  `dataset`, `editorial`, `letter` and `preprint`. `conference-paper` and four
  other types were added recently and are still being rolled out, so their
  coverage is low. [source: work-types]
- A proceedings paper can still be typed `article`, with a
  `primary_location.source.type` of `conference`; the two NeurIPS and KDD
  papers checked were already `conference-paper`. [observed: keyless
  `GET /works/W2626778328` and `/works/doi:10.1145/3292500.3330701` on
  2026-12-10] Whether most proceedings papers are still `article` is
  [unverified].
  [pins: tests/test_openalex_client.py::test_work_to_paper_publication_types]
- `primary_location.source` carries `display_name`, `type` (`journal`,
  `conference`, `repository` and others), `issn_l` and `issn` (a list);
  `issn_l` and `issn` were null for a conference without an ISSN. [observed:
  the same requests, and `/works/doi:10.1038/nature14539`]
- `biblio` carries `volume`, `issue`, `first_page` and `last_page` as
  strings, each possibly null. [observed: the same requests]
  [pins: tests/test_openalex_client.py::test_work_to_paper_journal_takes_a_single_page_and_issn_list]

### Authors, abstract and references

- `authorships` is a list of authorship objects; each carries
  `author.display_name`. [source: work-object] The 100-author limit holds only
  in list responses; the single-work endpoint returns up to 5,000, and
  `is_authors_truncated` flags truncation. [source: work-attrs]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_standard_maps_authors_ids_and_abstract]
- OpenAlex publishes no plain-text abstract, only `abstract_inverted_index`,
  which maps each word to its positions in the text. Coverage falls with age:
  over 60% of 2022 works have one against 45% of works before 2000.
  [source: work-object]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_standard_maps_authors_ids_and_abstract]
- The live record for 10.1038/nature14539 had an empty inverted index.
  [observed: `curl https://api.openalex.org/works/doi:10.1038/nature14539`
  on 2026-09-28]
- `referenced_works` lists the OpenAlex IDs this work cites.
  `referenced_works_count`, the length of `referenced_works`, appeared in
  live records before the archived docs described it; the current dictionary
  has an entry for it. [source: work-object] [source: work-attrs]
  [observed: the same request]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_full_takes_only_a_pdf_url]

### Open access

- `best_oa_location` is the best open location by a documented scoring:
  publisher over repository, published over accepted version, a location with
  a `pdf_url` over one without. [source: work-object]
- `best_oa_location.pdf_url` can be null while `open_access.oa_url` is set;
  in the live record `oa_url` was a HAL landing page, not a PDF.
  [observed: the same request]
  [pins: tests/test_tools_utility.py::test_openalex_fallback_full_takes_only_a_pdf_url]
- `open_access.oa_status` is one of `diamond`, `gold`, `green`, `hybrid`,
  `bronze`, `closed`. [source: work-attrs] [observed: `green` in the same
  request]

### The default works view

- Since 7 December 2026 the default works view hides components and data
  series, and since 19 November 2026 it hides pulled works. `/works/W...`
  still answers for a hidden work, and the `doi`, `pmid` and `arxiv` filters
  find it. [source: deprecations]

## Where this project departs from the subject

`work_to_paper` renames fields to S2's names and sets `paperId`, `tldr` and
`fieldsOfStudy` to null: OpenAlex has no S2 id, no TLDR, and its topic fields
are not S2's field-of-study vocabulary.

`work_to_paper` also builds S2's `journal` (`name` from the source,
`volume`, and `pages` as `first-last`), `publicationVenue` (`name`, `type`,
`issn` from `issn_l` or the first `issn`; no `id`, which is S2's own), and
`publicationTypes` (#939). `publicationTypes` maps only the types S2's
vocabulary has: `article` to `JournalArticle`, `review` to `Review`,
`conference-paper` to `Conference`, `book` to `Book`, `book-chapter` to
`BookSection`, `dataset`, `editorial`, and `letter` to `LettersAndComments`.
A conference source adds `Conference`. Any other type, `preprint` included,
leaves the field null rather than guessing. `openAccessPdf` is built from
`best_oa_location.pdf_url` only, never `oa_url`, because callers download
`openAccessPdf.url` as a PDF. Its `status` is `oa_status` upper-cased to match
the S2 records this project stores (`"GREEN"`).

## Not covered

- Whether S2's `openAccessPdf.status` vocabulary matches OpenAlex's six
  `oa_status` values. [unverified] The S2 reference has no claim for it.

---
type: Reference
title: EPO OPS search query relations
description: How the OPS published-data search reads a multi-word term under the =, all and any relations, and the limits on a query's terms.
subject_version: "OPS 3.2, Reference Guide 1.3.21"
valid_for: "OPS 3.x"
generated:
  by: process:researching-references
  at: 2026-12-06T18:30:00+01:00
stale_after: 2027-12-06T18:30:00+01:00
verified:
  - by: process:researching-references
    at: 2026-12-06T19:15:00+01:00
  - by: process:researching-references
    at: 2026-12-07T22:22:00+01:00
status: draft
sources:
  - id: ops-guide
    title: Open Patent Services RESTful Web Services Reference Guide, version 1.3.21 (cover dated November 2026; the CQL section, 4.2 "CQL index catalogue", is on PDF pages 154-159 and is word for word the text of version 1.3.19, June 2023)
    resource: https://link.epo.org/web/web-services/ops/en-ops-v3.2-documentation-version-1.3.21.pdf
    accessed: 2026-12-06
  - id: espacenet-operators
    title: Espacenet classic help, "Operators" (page dated 26.08.2019; read through the Internet Archive because the live page refuses automated clients)
    resource: https://web.archive.org/web/20240326075708/https://worldwide.espacenet.com/help?locale=en_EP&method=handleHelpTopic&topic=operators
    accessed: 2026-12-06
  - id: espacenet-limitations
    title: Espacenet classic help, "Limitations" for CQL search (page dated 26.08.2019; Internet Archive copy)
    resource: https://web.archive.org/web/20240205163216/https://worldwide.espacenet.com/help?locale=en_EP&method=handleHelpTopic&topic=limitationscql
    accessed: 2026-12-06
  - id: epo-field-operators
    title: EPO, "Did you know... Espacenet has special field operators for keywords?" (02.06.2025)
    resource: https://www.epo.org/en/searching-for-patents/helpful-resources/patent-knowledge-news/did-you-know-espacenet-has-special
    accessed: 2026-12-06
  - id: espacenet-release-notes
    title: Espacenet release notes (entries 1.14.3, 26 August 2020, and 1.36.2, 29 June 2022)
    resource: https://www.epo.org/en/searching-for-patents/technical/espacenet/release-notes
    accessed: 2026-12-06
  - id: ops-cql-faq
    title: EPO FAQ, "What are the differences between the Espacenet SmartSearch and OPS bibliographic search requests?" (undated)
    resource: https://www.epo.org/en/service-support/faq/searching-patents/open-patent-services/search-formats/what-are-differences
    accessed: 2026-12-06
---

# EPO OPS search query relations

How the OPS published-data search reads the relation between an index and a
quoted, multi-word term, which decides whether `search_patents` finds the
patents that contain a caller's words or only those that contain them as one
phrase. It covers the `=`, `all` and `any` relations on the text and name
indexes, proximity, truncation and the documented limits on a query's terms.
It leaves out the result range (see [EPO OPS published-data search
range](epo-ops-search.md)) and the date relations. `_build_cql` in
`src/scholar_mcp/_tools_patent.py` depends on it.

## Scope

- Covers: `=`, `all`, `any` and `prox` on `ta`, `ti`, `ab`, `pa`, `in`,
  `ia` and `txt`; truncation; term limits; how names are stored.
- Does not cover: date and number relations (`within`), the
  `cpc` and `pn` indexes beyond their use as single values, result ranges.
- Depended on by: `src/scholar_mcp/_tools_patent.py` (`_build_cql`,
  `_cql_all_words`, `_cql_keyword_clauses`, `search_patents`).

## Claims

### The `=` relation

- `=` is the default relation, and a quoted multi-word term under it is
  matched as a phrase, its words adjacent and in order. The OPS guide's
  example `ti="green energy technology"` reads "All publications where a
  title contains exact words/phrase", and the Espacenet help says of
  quoted terms that "the order will be respected". [source: ops-guide]
  [source: espacenet-operators] [source: epo-field-operators]
- On `ta` this showed as a phrase match on 2026-12-05: `software bill of
  materials` matched 91 publications, `software bill of materials
  validation` 1 and `validation software bill of materials` 0 (#819).
  [observed: three `search_patents` calls on the production server,
  3.6.0-rc.1, recorded in #819]
- `ta` is "the publication title or abstract in English"; `ti` and `ab` are
  the title and the abstract. [source: ops-guide]

### The `all` and `any` relations

- OPS supports an "any or all relation for a terms which are list of words,
  where any means any of these words and all means all of these words".
  [source: ops-guide]
- The guide's examples apply them to titles, applicants and full text:
  `ti all "green energy"` finds titles containing both words, `pa all
  "intelligence agency atomic"` applicant names containing all three, and
  `ia any "John Smith"` names containing either. [source: ops-guide]
- Under `all` the words are found "although perhaps not in the order in
  which they appear". [source: espacenet-operators]
- `ta all "..."` is not among the guide's examples; nothing in the guide
  restricts the relation to the indexes it shows. [source: ops-guide]
- `ta all` matches its words in any order on OPS, as `ti all` does:
  `search_patents` with `software bill of materials validation` and
  `validation software bill of materials` both returned 5 results, with the
  same top three, while the quoted phrase `"software bill of materials"`
  still returned 91. [observed: `search_patents` on the production server
  running v3.7.0-rc.0, 2026-12-07, before the stable cut]
  [pins: tests/test_tools_patent.py::test_build_cql_query_words_match_in_any_order]
- Lower-case relation names are the documented form. Espacenet once read a
  capitalised `ALL` as a search word, fixed in its release 1.14.3; whether
  OPS ever did is not documented. [source: espacenet-release-notes]

### Other forms

- Clauses join with the Boolean operators `and`, `or` and `not`, and OPS
  requires them where Espacenet lets them be left out. [source: ops-guide]
  [source: ops-cql-faq]
- Proximity is written `ta=green prox/distance<=3 ta=energy`, optionally
  `/ordered=true`, and both terms must be in the same index. [source: ops-guide]
- Truncation is `*` (any string), `?` (any character or none) and `#`
  (exactly one character); left truncation works only in the title and
  abstract indexes. [source: ops-guide]

### Limits on terms

- The OPS guide states no limit on the number of terms in a query.
  [source: ops-guide]
- Classic Espacenet allowed "up to 20 search terms in total, with a maximum
  of ten per searchable piece of bibliographic data", and counted an `all`
  string as one term but each word of an `any` string as one. Espacenet
  raised its own limit to 500 terms in release 1.36.2. [source:
  espacenet-limitations] [source: espacenet-operators] [source:
  espacenet-release-notes]
- [unverified] that OPS still refuses a query of more than 20 terms. An OPS
  support forum thread of 2019 quotes that error for a `pn any` query of a
  few publication numbers;
  the forum is not a primary source, and the limit was not reproduced.

### Stop words and characters

- Classic Espacenet does not search stop words such as FOR, WITH, THE, BUT,
  AND, OF and ANY, and refuses apostrophes, hyphens and slashes in the
  worldwide database. [source: espacenet-limitations] The OPS guide says
  neither.
- On OPS a stop word is not unmatchable: `ta="of"` matched 74,973,246
  publications, about the whole database, rather than none. [observed:
  `search_patents(query="of")` on the production server, 3.6.0, 2026-12-06]

### How names are stored

- A biblio response gives applicant and inventor names surname first in
  the `docdb` and `epodoc` formats, such as `THORNE JASON B [US]`, so a
  phrase written given name first does not match the stored order.
  [observed: the inventor names in the EPO biblio responses under
  `tests/fixtures/`; see also [EPO OPS bibliographic
  responses](epo-ops-biblio.md), "Parties in several name formats"]
- The `in` index matches the surname-first form as a phrase:
  `in="Jason Thorne"` matched 4 publications and `in="Thorne Jason"` 105.
  [observed: two `search_patents(inventor=...)` calls on the production
  server, 3.6.0, 2026-12-06] [unverified] that `pa` behaves the same; the
  guide describes it only as "an applicant name".

## Where this project departs from the subject

- `search_patents` reads its `query` as keywords, not as one phrase: the
  words outside double quotes go into one `ta all "..."` clause, and each
  double-quoted run into its own `ta="..."` phrase clause, joined with
  `AND`. A one-word value keeps `=`. (#819)
  [pins: tests/test_tools_patent.py::test_build_cql_basic_query, tests/test_tools_patent.py::test_build_cql_quoted_run_is_a_phrase, tests/test_tools_patent.py::test_build_cql_single_word_query_keeps_equality]
- `applicant` and `inventor` go through `pa all` and `in all`, so a name
  matches whichever order EPO stores it in, at the cost of matching names
  that merely contain the same words. Double quotes in a name are dropped.
  [pins: tests/test_tools_patent.py::test_build_cql_with_inventor, tests/test_tools_patent.py::test_build_cql_drops_quotes_from_names]

## Not covered

- Whether `ta all` reaches across the title and the abstract, so that one
  word in each matches: the guide says only "title or abstract".
- Whether OPS matches terms case-insensitively: not documented, and every
  query observed so far was lower case.
- Whether a stop word inside an `all` string is ignored, as the lone `of`
  above suggests, or matched; either way it does not empty the result.

---
name: scholar-patents
description: Use when searching patents or prior art through the European Patent Office; covers patent numbers and families, query shape for search_patents, reading claims and descriptions, cited and citing literature, and what a zero or a busy EPO means.
metadata:
  requires-tools: search_patents get_patent get_citing_patents
---

# Patents

Patents are where practised technology is often described first, and they
cover products and methods that never reach the scholarly literature. Search
them whenever a question asks whether something has been built or claimed.

Three rules first:

- **Unfinished is not empty.** When EPO reports itself busy, a call waits
  and may come back as a job handle; poll it to `completed`. A
  `rate_limited` result has no outcome yet: rerun the search later. An
  `epo_unavailable` result means the daily quota is spent: record the search
  as not run today.
- **A zero needs a control.** Before recording that search_patents found
  nothing, run one distinctive word of the query on its own, or the name of
  an applicant known to work in the field. A zero that the control also
  returns says the query or filters are wrong, not that no patent exists.
- **A cut list is unfinished.** EPO serves only the first 2,000 results of a
  search. When `total_count` is larger, narrow the query; do not page past
  the cap or present the first pages as the whole.

## Patent numbers and families

- get_patent takes a number in any common form: `EP1234567A1`,
  `WO2024/123456`, `US11,234,567B2`. The answer gives it back in EPO's
  normalised form.
- The letters and digits after the number are the kind code. They mark the
  publication's stage: for EP, `A1` and `A2` are applications and `B1` and
  `B2` granted patents. The same invention is published several times.
- One invention filed at several offices forms a family. Ask for the
  `family` section to see its members, and treat them as one work when
  counting prior art.
- The `legal` section lists INPADOC legal events, which say whether a patent
  was granted, lapsed in a state or was withdrawn. Read them before saying a
  patent is in force.

## Search

- `query` searches titles and abstracts. Every word must appear, in any
  order; put a phrase in double quotes to require it exactly. Use the
  vocabulary patent drafters use, which is often more generic than the
  field's own: "data carrier" rather than a product name.
- Combine a short `query` with `cpc_classification` to stay in a technical
  field, and with `date_from`, `date_to` and `date_type` (`priority` dates
  matter for prior art).
- `applicant` and `inventor` filter by name; every word must appear, in any
  order. Omit `query` to list everything by one applicant or inventor.
- `jurisdiction` limits to one office, such as `EP`, `WO` or `US`.
- Results are publication numbers only. Read the abstract and claims of the
  ones that bear on the question with get_patent before judging them.

## Read a patent

- Ask get_patent for only the sections you need: `biblio` (the default),
  `claims`, `description`, `family`, `legal`, `citations`.
- The claims define what is protected; the description explains it. Read
  the claims before saying what a patent covers.
- The description comes in pages. While the result carries `next_offset`,
  call again with it as `text_offset`, and read every page that bears on the
  question.
- When claims and description are null, EPO holds no full text for that
  publication. Try another member of the family, which may have it.
- Names appear twice under `applicants` and `inventors`: as the office
  supplied them and in EPO's standardised spelling.

## Literature cited by and citing patents

- The `citations` section lists what a patent cites, including non-patent
  literature. A reference with a DOI or arXiv ID is resolved to a paper, one
  with an ISBN to a book. A `candidate` marked `confidence: "unconfirmed"`
  was matched by title only: check it before citing it. Resolving cited
  papers draws on the shared Semantic Scholar budget.
- get_citing_patents finds patents that cite a paper, best with a DOI. It
  returns confirmed matches only, from EPO's citation search, which misses
  many patent-to-paper citations. An empty result does not show that no
  patent cites the paper.

---
name: scholar-papers
description: Use when finding, identifying or following the citations of scholarly papers through Semantic Scholar; covers paper identifiers and versions, query shape for search_papers and search_papers_bulk, forward and backward citations, recommendations and citation output.
metadata:
  requires-tools: search_papers search_papers_bulk get_paper get_author get_citations get_references get_citation_graph find_bridge_papers recommend_papers batch_resolve enrich_paper generate_citations search_library
---

# Papers

Three rules first, because a paper search that breaks them looks like an
answer and is not one:

- **Unfinished is not empty.** A job handle not polled to `completed`, a
  `rate_limited` result or an error is a search with no outcome. Rerun it in
  the same tool once the limit lifts; never record it as "nothing found".
- **A zero needs a control.** Before recording that search_papers found
  nothing, search one distinctive word of the query, or the exact title of
  a paper you know exists. If that also returns nothing, the query shape is
  the problem.
- **One shared budget.** Every tool below except search_library draws on
  the Semantic Scholar rate budget that all clients and agents of this
  server share. Run one caller at a time, prefer one batch_resolve call to
  many get_paper calls, and expect a job handle under load.

## Identify the paper

- With an identifier in hand, call get_paper; do not search for it. It
  takes a DOI, `ARXIV:<id>`, `PMID:<id>`, `ACM:<id>` or a Semantic Scholar
  paper ID.
- For an arXiv paper, `ARXIV:<id>` is the reliable form. Its arXiv DOI
  (`10.48550/arXiv.<id>`) also works: the server turns it into the arXiv ID.
- Semantic Scholar keeps one DOI per paper. A published arXiv paper usually
  holds its publisher's DOI, so a second DOI for the same work may not be
  found even though the paper is there. Try the arXiv ID or the title.
- A DOI that get_paper reports as `not_found` may still resolve through
  batch_resolve, which falls back to OpenAlex. A record from there carries
  `"source": "openalex"` and a null `paperId`, so citation tools cannot
  follow it; use its title to find the Semantic Scholar record, if any.
- Many identifiers at once: one batch_resolve call, not a loop.
- Compare what comes back with what you expected: the title, the first
  author, the year. An identifier copied from notes can name another work.

### Versions of one work

Preprint archives behave differently, so check which record you hold:

- An arXiv preprint and its published version are usually one record, which
  keeps the arXiv ID and one DOI.
- An IACR ePrint copy is usually merged into the venue's record; there is no
  ePrint identifier to look it up by. Use the venue DOI or the title.
- A bioRxiv or medRxiv preprint and its journal article can be separate
  records, each with its own DOI. Look up both when citations to either
  matter.

Prefer the version of record when citing, and check whether a later preprint
version changed a figure you rely on.

## Search

search_papers wants a few distinctive keywords, not a question:

- Start with three to five words the field itself uses, then try variants
  and synonyms. Each added word narrows the match.
- When the result carries a `hint`, follow it before concluding anything:
  it means a long query matched few papers.
- `total` is the number of matches; the page holds at most `limit`. Report
  "first N of M" unless you paged or narrowed until the relevant work fits.
- Results come in relevance order only. `min_citations` keeps influential
  work; `year_start`, `year_end`, `fields_of_study` and `venue` narrow the
  set. For citation or date order across every match, use
  search_papers_bulk (below).
  Remember what a filter excluded when you report a result.
- Search for a recent survey of the topic early.
- While Semantic Scholar is throttled, either search may answer from
  OpenAlex: the result carries `"source": "openalex"` and its papers a null
  `paperId`. Pass a paper's DOI from `externalIds` to get_paper before
  following its citations.

### Most cited, newest, or many papers

search_papers_bulk returns papers in citation or date order, up to 1,000
per call for one request against the shared budget. Use it for "the most
cited work on X", "what appeared on X this year", or to collect a set you
will sift yourself; keep search_papers for the papers most relevant to a
question.

- It matches words, not meaning: every word must appear in the title or
  abstract, and nothing is ranked by relevance. Quote a concept of several
  words, `"software bill of materials"`, or the most-cited matches of its
  separate words come first, whatever their topic.
- Combine phrases and words: `"large language model" hallucination`. Use
  `|` for alternatives (`SBOM | "software bill of materials"`), `-` to
  exclude a word, and `*` after a prefix.
- Ask for all you need in one call, up to 1,000: each call fetches its
  1,000 matches afresh. `total` is an estimate. To read on, pass back the
  `next_offset` and `token` the result carries, with the same query, sort
  and filters.
- Ask for `standard` fields only when you need abstracts or authors: a
  standard paper is about ten times the size of a compact one.
- A relevance search and a bulk search on the same topic complement each
  other: the first finds what the question is about, the second shows the
  most cited or newest work that matches its words.

## Follow citations

### Forward: who built on it

get_citations lists the papers that cite a paper. It is the main test of a
claim that no work does something: take the one to three papers the claim
rests on, read the titles of everything that cites them, then read the
abstracts and texts of those that bear on the claim.

- Page with `offset` until the list is exhausted, or narrow with
  `year_start` and `fields_of_study`. `min_citations` is applied after
  fetching and drops papers whose count is unknown, so leave it off when
  completeness matters.
- The list is Semantic Scholar's index only. A short or empty list is not
  proof that no one cited the paper.

### Backward: what it builds on

get_references lists what a paper cites. It shows where a field's work sits
and finds older sources; it matters less for a claim of absence.

### Neighbourhoods and paths

- get_citation_graph expands from 1 to 10 seed papers. Depth 1 usually
  suffices; past that, set a tight `max_nodes`, because each node is one
  request on the shared budget and the walk becomes a long job. Choose
  `direction` from the question; `both` doubles the requests.
- A graph whose `stats.partial` is true is incomplete: a missing node or
  edge is unknown, not absent. `stats.truncated` means `max_nodes` stopped
  it.
- find_bridge_papers finds a citation path between two papers. A partial
  `{"found": false}` does not show that no path exists.

## Recommendations

recommend_papers takes one to five Semantic Scholar paper IDs as positive
examples and optional negative ones. Pick positives that span the topic, and
negatives that are close but off-topic. Treat the output as leads to check,
not as a search of the field.

## Authors

get_author with a name returns up to five candidates. Choose by affiliation
and topic; when candidates differ only by name, ask the user rather than
guess. With a numeric author ID it returns the profile and a page of
publications, which may end short of `paperCount`.

## Metadata and citation output

- enrich_paper adds OpenAlex affiliations, funders, open-access status and
  concepts for a paper with a DOI.
- generate_citations writes BibTeX, CSL-JSON or RIS for up to 100
  identifiers in the order given. Read the comments in its output: an
  unresolved identifier is listed there with its reason, not dropped.

## Copies the operator holds

A paper record that carries `library` is one the operator holds; it is
matched on the record's DOI or arXiv ID only. For a paper without either,
such as many conference papers, search the operator's library directly with
search_library, by citekey or by words of the title, author names or year.

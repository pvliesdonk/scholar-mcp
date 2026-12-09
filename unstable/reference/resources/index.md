# Resources

## Reading a resource

A resource is data this server serves at a URI, for a client to attach to the conversation rather than for the model to call. In Claude Code, mention one as `@<server>:<uri>`, where `<server>` is the name you gave this server when you added it; a resource template takes its parameters in the URI.

## `scholar-books/SKILL.md`

`skill://scholar-books/SKILL.md` (text/markdown)

Use when finding or identifying books and book chapters through Open Library and Google Books; covers ISBNs and Open Library IDs, title and author search, what an excerpt is and is not, and an upstream error against a book that does not exist.

## `scholar-books/_manifest`

`skill://scholar-books/_manifest` (application/json)

File listing for scholar-books

## `scholar-citation-check/SKILL.md`

`skill://scholar-citation-check/SKILL.md` (text/markdown)

Use when checking that a text's citations say what its sources say, such as a draft, a report or a text by another author; covers the order of checks, matching quotations and numbers in the source, retrieval status, how deep to read, verdicts, the per-claim record, sentences with several citations, and who runs the check.

## `scholar-citation-check/_manifest`

`skill://scholar-citation-check/_manifest` (application/json)

File listing for scholar-citation-check

## `scholar-delegation/SKILL.md`

`skill://scholar-delegation/SKILL.md` (text/markdown)

Use when running research with several agents, such as a lead that hands parts of a question to other agents or agents that search in parallel; covers agent briefs, pacing on the shared Semantic Scholar budget, raw-text reads, when a record may close, relayed findings, the merge scan, and independent review.

## `scholar-delegation/_manifest`

`skill://scholar-delegation/_manifest` (application/json)

File listing for scholar-delegation

## `scholar-full-text/SKILL.md`

`skill://scholar-full-text/SKILL.md` (text/markdown)

Use when a paper has to be read in full rather than judged by its abstract; covers which fetch tool to use, reading paged Markdown to the end, library copies, checking that a copy is the right work, and what to do when no copy can be fetched.

## `scholar-full-text/_manifest`

`skill://scholar-full-text/_manifest` (application/json)

File listing for scholar-full-text

## `scholar-papers/SKILL.md`

`skill://scholar-papers/SKILL.md` (text/markdown)

Use when finding, identifying or following the citations of scholarly papers through Semantic Scholar; covers paper identifiers and versions, query shape for `search_papers` and `search_papers_bulk`, forward and backward citations, recommendations and citation output.

## `scholar-papers/_manifest`

`skill://scholar-papers/_manifest` (application/json)

File listing for scholar-papers

## `scholar-patents/SKILL.md`

`skill://scholar-patents/SKILL.md` (text/markdown)

Use when searching patents or prior art through the European Patent Office; covers patent numbers and families, query shape for `search_patents`, reading claims and descriptions, cited and citing literature, and what a zero or a busy EPO means.

## `scholar-patents/_manifest`

`skill://scholar-patents/_manifest` (application/json)

File listing for scholar-patents

## `scholar-project/SKILL.md`

`skill://scholar-project/SKILL.md` (text/markdown)

Use when starting, resuming or updating a research project with this server, such as a literature review or a question worked on over several sessions; covers what this deployment cannot read and what the operator could enable, the records to keep (search log, source ledger, copies to request, open items), resuming from them, and checking a project for newer work.

## `scholar-project/_manifest`

`skill://scholar-project/_manifest` (application/json)

File listing for scholar-project

## `scholar-standards/SKILL.md`

`skill://scholar-standards/SKILL.md` (text/markdown)

Use when identifying, finding or reading technical standards (NIST, IETF, W3C, ETSI, ISO, IEC, IEEE, Common Criteria, CEN/CENELEC); covers resolving a citation to its identifier, which bodies are searched live and which from a catalogue, editions and revisions, partial answers, and full text.

## `scholar-standards/_manifest`

`skill://scholar-standards/_manifest` (application/json)

File listing for scholar-standards

## `scholar-workflow/SKILL.md`

`skill://scholar-workflow/SKILL.md` (text/markdown)

Use when answering a research question from scholarly sources (papers, patents, books, standards); covers where to search, when a search counts as finished, how to check a zero result, and how to pace calls on a shared rate budget.

## `scholar-workflow/_manifest`

`skill://scholar-workflow/_manifest` (application/json)

File listing for scholar-workflow

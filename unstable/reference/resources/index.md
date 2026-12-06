# Resources

## Reading a resource

A resource is data this server serves at a URI, for a client to attach to the conversation rather than for the model to call. In Claude Code, mention one as `@<server>:<uri>`, where `<server>` is the name you gave this server when you added it; a resource template takes its parameters in the URI.

## `scholar-books/SKILL.md`

`skill://scholar-books/SKILL.md` (text/markdown)

Use when finding or identifying books and book chapters through Open Library and Google Books; covers ISBNs and Open Library IDs, title and author search, what an excerpt is and is not, and an upstream error against a book that does not exist.

## `scholar-books/_manifest`

`skill://scholar-books/_manifest` (application/json)

File listing for scholar-books

## `scholar-full-text/SKILL.md`

`skill://scholar-full-text/SKILL.md` (text/markdown)

Use when a paper has to be read in full rather than judged by its abstract; covers which fetch tool to use, reading paged Markdown to the end, library copies, checking that a copy is the right work, and what to do when no copy can be fetched.

## `scholar-full-text/_manifest`

`skill://scholar-full-text/_manifest` (application/json)

File listing for scholar-full-text

## `scholar-papers/SKILL.md`

`skill://scholar-papers/SKILL.md` (text/markdown)

Use when finding, identifying or following the citations of scholarly papers through Semantic Scholar; covers paper identifiers and versions, query shape for `search_papers`, forward and backward citations, recommendations and citation output.

## `scholar-papers/_manifest`

`skill://scholar-papers/_manifest` (application/json)

File listing for scholar-papers

## `scholar-patents/SKILL.md`

`skill://scholar-patents/SKILL.md` (text/markdown)

Use when searching patents or prior art through the European Patent Office; covers patent numbers and families, query shape for `search_patents`, reading claims and descriptions, cited and citing literature, and what a zero or a busy EPO means.

## `scholar-patents/_manifest`

`skill://scholar-patents/_manifest` (application/json)

File listing for scholar-patents

## `scholar-standards/SKILL.md`

`skill://scholar-standards/SKILL.md` (text/markdown)

Use when identifying, finding or reading technical standards (NIST, IETF, W3C, ETSI, ISO, IEC, IEEE, Common Criteria, CEN/CENELEC); covers resolving a citation to its identifier, which bodies are searched live and which from a catalogue, editions and revisions, partial answers, and full text.

## `scholar-standards/_manifest`

`skill://scholar-standards/_manifest` (application/json)

File listing for scholar-standards

## `scholar-workflow/SKILL.md`

`skill://scholar-workflow/SKILL.md` (text/markdown)

Use when answering a research question from scholarly sources (papers, patents, books, standards); covers where to search, when a search counts as finished, how to check a zero result, and how to pace work across agents.

## `scholar-workflow/_manifest`

`skill://scholar-workflow/_manifest` (application/json)

File listing for scholar-workflow

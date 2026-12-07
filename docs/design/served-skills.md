# Skills served over MCP

Scholar serves its agent skills from the package, over MCP (SEP-2640). Each
skill is a folder under `src/scholar_mcp/skills/` holding a `SKILL.md` whose
front-matter `name` equals the folder name. The template-owned `make_server`
hands that folder to pvl-core's `register_skills`, and the skills are served
when `finalize_instructions` runs. A client that supports the skills extension
sees each skill's name and description and loads the body on demand; any
other client sees the files as ordinary `skill://` resources, which is why
`docs/reference/resources.md` lists `skill://<name>/SKILL.md` and
`skill://<name>/_manifest` for each one and must be regenerated whenever a
skill is added, renamed or removed. The folder is part of the package, so the
wheel and the Docker image carry it. How to add a skill, and the limits a
served skill must fit, are the template's
[`docs/contribute/served-skills.md`](../contribute/served-skills.md).

A skill is gated by `metadata.requires-tools` in its front matter: one string
of tool names separated by whitespace, such as
`requires-tools: search_patents get_patent`. A YAML list is rejected, and the
key anywhere else (top-level `requires-tools` or `requires_tools`, or an
underscored key under `metadata`) makes `make_server` raise
`ConfigurationError`. The check runs once, at `finalize_instructions`: the
skill is served only while every tool it names is registered and still
exposed after tag visibility (the `write` tag in read-only mode, the `patent`
tag without EPO credentials) and the operator's `SCHOLAR_MCP_TOOLS_ALLOW` /
`SCHOLAR_MCP_TOOLS_DENY`. A skill without the key is always served. Each
skill left out logs `skill_hidden name=%s hidden=%s not_registered=%s` at
`DEBUG`, and when no skill is left the server advertises no
`io.modelcontextprotocol/skills` extension. `tests/test_served_skills.py`
builds the widest server from `[tool.docs-reference.env]` in `pyproject.toml`
(write tools on, EPO credentials set, a public base URL) and fails a skill
that names a tool even that server does not expose.

The Claude Code plugin carries no skills. `scholar-workflow` used to ship in
`.claude-plugin/plugin/skills/`; it moved into the package, with only its
description's em-dashes replaced because Vale lints the regenerated
`docs/reference/resources.md`, so one copy remains and every client and deployment receives it, not only Claude
Code users who install the plugin. A plugin user now gets the skill from the
server, which works only where Claude Code supports skills over MCP; the
contributor page lists the exceptions.

## Which skills, and how each is gated

#824 splits the guidance into one core skill and one skill per kind of
source. `scholar-workflow` is the core: the research method (where work
would appear, a finished search against an unfinished one, a control for a
zero, claims of absence, reading in full, writing from the passage,
checking identifiers, pacing on the shared budget, independent review
and a one-line rule to log every search) and routing by kind of source. Writing from the passage
([#860](https://github.com/pvliesdonk/scholar-mcp/issues/860)) is in the
core rather than a skill of its own because every research answer ends in
sentences that rest on sources, and drift enters when such a sentence is
written from a note, a summary or a rewrite instead of the passage. The
core names no tool but `get_job_result`, which every deployment registers,
so `requires-tools: get_job_result` serves it everywhere. The source skills
each carry the tools, identifiers and query shapes of one kind of source.
`scholar-papers` covers Semantic Scholar papers: identifiers and versions,
search query shape, forward and backward citations, recommendations,
citation output, and `search_library` for library entries without a DOI or
arXiv ID. It requires every tool it names, all of which every deployment
registers. `scholar-full-text` covers reading papers in full: which fetch
tool to use, paged Markdown, library copies, checking that a copy is the
right work, and copies to request. It requires the four write-tagged PDF
tools, so a read-only server does not serve it. `scholar-patents` covers
EPO patents: numbers, kind codes and families, query shape, reading claims
and descriptions, legal events, and the literature patents cite or are
cited by. It requires the three read-only patent tools, so a server without
EPO credentials does not serve it; `fetch_patent_pdf`, which also needs
write mode, stays out of it. `scholar-books` covers Open Library and
Google Books: ISBNs, work and edition IDs, title and author search,
recommendations, chapters as paper records, and why an excerpt is not the
book's text. `scholar-standards` covers technical standards: resolving a
citation, which bodies are asked live and which come from the catalogue,
partial answers, editions, full text, and library copies. It states the
current multi-word matching for the catalogue bodies (#820), so the fix
for #820 updates this skill in the same pull request.

`scholar-delegation`
([#861](https://github.com/pvliesdonk/scholar-mcp/issues/861)) is an
activity skill: method for one kind of work rather than one kind of
source. It covers research run by several agents: briefing each with the
purpose, the standard and facts rather than the lead's view; one caller of
the shared Semantic Scholar budget at a time, counting the PDF fetch tools
that draw on it; reading in raw text and naming the tool that read each
source; keeping a record open while a search in it is unfinished; scanning
records and keeping transcripts at merge; re-reading a source before
relaying a finding; and review in a fresh context, with a different model
where the client offers one. The core's briefing and transcript bullets
moved here; the core keeps the shared-budget pacing and one line saying
that a different agent or a person reviews the record, and its description
no longer claims pacing work across agents. Like the core, it names no
tool but `get_job_result` and requires only that tool, so every deployment
serves it. It refers to the PDF fetch tools and the batch lookup without
naming them, and it does not name the core, so the rules below hold.

`scholar-citation-check`
([#857](https://github.com/pvliesdonk/scholar-mcp/issues/857)) is the
second activity skill: checking that a text's citations say what its
sources say, whether the text is the agent's own draft or someone else's.
It merges the reference check with the claim check and runs them cheapest
first: identity (one `batch_resolve` call, with `get_job_result` for a
batch that comes back as a job), then quotations and numbers matched in
the source text through the `find` option of the reading tools
([#859](https://github.com/pvliesdonk/scholar-mcp/issues/859)), then the
claim against its passage. It covers retrieval status before any verdict,
how deep to read for each kind of claim, a five-step verdict scale whose
"not checked" never counts as a pass, what each kind of source allows on
this server, a per-claim record with a run header in which zero claims
checked is a failure, sentences with several citations, and who checks:
the writer's own pass is a pre-filter, and the check proper runs in a
fresh context given the claim list and the sources, or is handed to the
user when the client cannot start one. It requires `batch_resolve
get_job_result`, which every deployment registers, so a read-only
server serves it too, and only an operator's `SCHOLAR_MCP_TOOLS_DENY` or
`SCHOLAR_MCP_TOOLS_ALLOW` can hide it. There, patents and standards can still be checked
in full, and the skill says that most paper claims end as "not checked:
abstract only". It names no reading tool: the `find` option adds no tool,
and the skill refers to "the tool that reads that kind of source". It
points to the core's rules for writing from the passage instead of
repeating them; the core requires only `get_job_result`, which this skill
also requires, so the core is served wherever this skill is and the
pointer never reaches a skill the deployment hides. `scholar-full-text`
gains one line with it: a passage missing from a conversion is recorded
as "not in the conversion" only where the conversion is broken or cut off
there; where the text reads intact, the source does not hold the passage.

`scholar-project`
([#862](https://github.com/pvliesdonk/scholar-mcp/issues/862)) is the third
activity skill: starting, resuming and updating a research project. It
orients on `get_server_info`, field by field: `deployment` (read-only mode,
and `operator_hidden_tools`, a tool the operator removed, which credentials
or write mode alone do not bring back), `sources` (below), and the
`semantic_scholar` key status. From those it tells the user what the
deployment cannot do and what the operator could enable (write mode, EPO
credentials, a Semantic Scholar key, a personal library), and writes the
limits into the "not searched" list. It then defines the records by what
they hold, with no format: the question and its scope, the search log, a
source ledger (identifier, copy and version, how and how deeply it was
read, the passages relied on with their locations), copies to request
kept apart from what was not searched, open items, and a bibliography
built from identifiers; plus an optional snippet for the project's
agent-instructions file, written only if the user agrees. Resuming reads
the records and server info first and closes the open items before new
work: it follows a job handle that still answers, and reruns a search
whose handle has expired (pvl-core keeps job records for a limited
time). Updating reruns the logged searches with a
year or date filter where the search has one and checks forward citations of the key sources, newer
editions of cited standards, the legal status of cited patents and
preprints since published, then records the date. The core's search-log
section moved here; the core keeps one line, "log every search, with the
query exactly as sent and its outcome, failures included". The skill
requires only `get_server_info`, which every deployment registers, names
no other tool, and refers to each kind of source's tools as "the skill for
each kind of source", so it names neither the core nor any other skill.

Three rules keep a skill from describing a tool the deployment hides:

- **A skill names only the tools in its own `requires-tools`.**
  `tests/test_skill_gating.py` scans each skill's text for every tool name
  the server can register and fails on one the front matter does not list.
  With that, pvl-core's gate is exact: a skill is served only where every tool
  it talks about is exposed.
- **No skill names another skill that is gated.** The core routes by kind of
  source and each source skill's description triggers it, so the core never
  points a read-only server at patents or full text it lacks.
- **A tool that needs two hideable groups gets no skill.** `fetch_patent_pdf`
  (write and patent) and the transfer links (write and an HTTP transport)
  keep their guidance in their descriptions; a sequence that spans them
  belongs in an instructions snippet whose `requires_tools` names them.

The same test file builds the default server (read-only, no EPO
credentials) and checks that every skill it serves names only tools it
exposes, and that it serves exactly the skills whose required tools it
exposes.

A skill carries judgement: which tool, which query, when to stop. A fact a
call depends on stays in the tool's description, a parameter or the result,
because a client without skills over MCP never sees the skill.

No stable scholar release may fall between serving the skill
([#825](https://github.com/pvliesdonk/scholar-mcp/issues/825)) and #824: a
stable release in that window would hand every client the ungated interim
skill. Both issues sit in the same release package, `063 workflow-skill`,
under the `ships-atomically` epic
[#846](https://github.com/pvliesdonk/scholar-mcp/issues/846).

## What a deployment reads in full (`get_server_info`'s `sources`)

A skill that has to say "on this deployment, paper claims can be checked
against the abstract only" needs to know which kinds of source this server
reads in full ([#858](https://github.com/pvliesdonk/scholar-mcp/issues/858)).
`get_server_info` reports it in a `sources` block, passed to pvl-core's
`register_server_info_tool` through `extra_blocks` (pvl-core 10.4.0) from
`_server_info_sources.py`.

The block is derived on every call from the tools a client can see, not from
`read_only`, `epo_configured` or the operator's lists. Those are three
separate reasons a tool disappears, and the visible listing is the one place
all three have already been applied; it is also the listing pvl-core's
`deployment` block and the skill gate above read, so the three cannot
disagree about whether a tool is exposed. pvl-core's `list_visible_tools` is
not exported, so `_visible_tool_names` repeats it: the stdio transport
pinned and request middleware skipped, giving the global view rather than
one subject's. No scholar tool declares a component-level `auth=`, so the
stdio pin changes nothing today; it is kept so the two listings stay equal
if one ever does. Read-only mode and the hidden tools themselves stay in
`deployment` and are not repeated.

Per kind of source, `search` is the search tool's visibility and `full_text`
the visibility of a tool that returns the document's text: `fetch_and_convert`
or `convert_pdf_to_markdown` for papers (`fetch_paper_pdf` only downloads),
`get_patent` for patents, `get_standard` for standards. Books are always
`false`: `get_book_excerpt` is a publisher's summary. `full_text` says a route
is exposed, not that a given document has text behind it; a standard's text
still depends on its body or a library copy.

A flag and its kind's source skill can disagree. A skill requires every tool
it names; a flag needs only its one or two tools. `scholar-full-text`, for
instance, requires all four write-tagged PDF tools and `search_library`,
while `papers.full_text` needs `fetch_and_convert` or
`convert_pdf_to_markdown`; `scholar-patents` also requires
`get_citing_patents`. Read-only mode and missing EPO credentials hide whole
tag groups, so on those the flags and the skills agree. They split only when
an operator's `SCHOLAR_MCP_TOOLS_ALLOW` / `SCHOLAR_MCP_TOOLS_DENY` removes
some of a skill's tools but not the flag's: the flag stays `true` and the
skill is not served, which is accurate, since the remaining tool still reads
that source in full.

`library.entries` comes from the running service's `PersonalLibrary` through
`loaded_entry_count`, which reads neither the file nor its `stat`. It is
`null` until a tool first reads the library, so asking for server info never
triggers a parse of a large `.bib`, and `0` after a load that failed, which
is the number of entries a tool would find. `configured` comes from the
bound configuration, so it is correct even where no lifespan has run.

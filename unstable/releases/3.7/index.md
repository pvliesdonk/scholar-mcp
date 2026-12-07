# 3.7

Scholar MCP now serves its research guidance itself, as skills over MCP. A core skill covers research method, five skills cover one kind of source each, and three new skills cover checking citations against their sources, research run by several agents, and research projects that span sessions. A skill is offered only when the deployment exposes every tool it names. Six tools that return document text accept a new `find` option that locates a quotation or a figure in the text, and `get_server_info` now reports which kinds of source this deployment can search and read in full. Its Semantic Scholar key status no longer reports a valid but throttled key as failing. A multi-word `search_patents` query now matches all its words in any order instead of an exact phrase. See Upgrading.

## Upgrading

No step is needed. Four cases call for a look:

- If you use the Claude Code plugin: the plugin no longer bundles its own copy of the `scholar-workflow` skill. Claude Code now receives the skills from the server, which works only where Claude Code supports skills over MCP, a public beta from Claude Code v2.1.331. Sessions run with `claude -p`, cloud sessions and the Agent SDK receive none, nor do Team or Enterprise organisations until an Owner turns skills over MCP on ([#847](https://github.com/pvliesdonk/scholar-mcp/pull/847), [Claude Code](https://pvliesdonk.github.io/scholar-mcp/unstable/get-started/claude-code/index.md)).
- If you search patents: a `search_patents` query of several words now returns the records that contain all the words, usually more than before. Put a phrase in double quotes to keep it exact. Multi-word `inventor` and `applicant` values match the same way ([#849](https://github.com/pvliesdonk/scholar-mcp/pull/849)).
- If you alert on `s2_keepalive_degraded`, or read `get_server_info`'s `semantic_scholar` block: that log line and its `s2_keepalive_recovered` partner are gone, and so are the `degraded` and `failing` key statuses and the failure-count fields. A key Semantic Scholar refuses with `403` shows as `rejected`, and the keepalive still logs `s2_keepalive_key_forbidden` at `ERROR` for it ([#883](https://github.com/pvliesdonk/scholar-mcp/pull/883), [key health](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration/#semantic-scholar-key-health)).
- If you develop from a source checkout with `uv sync` on PyPy: the lock now covers CPython only. pip installs from PyPI and the Docker image are unaffected ([#879](https://github.com/pvliesdonk/scholar-mcp/pull/879)).

**Clients:** nothing beyond reconnecting. A client that supports skills over MCP lists the served skills; other clients see them as `skill://` resources. Six tools gain an optional `find` parameter. `get_server_info` gains two blocks, and its `semantic_scholar` block changes shape. No tool was added or removed.

**State:** the cache keeps everything. No cache format changed, and `find` searches text the cache already holds.

**Security posture:** no setting or default changed, and no route was added. The skills are read-only text shipped in the package. The new `deployment` block of `get_server_info` names the tools a client cannot see. That list includes the tools the operator removed with an allow or deny list.

## Research guidance from the server

Until this release, scholar's guidance on using its tools came as one skill bundled in the Claude Code plugin. [The issue that moved it](https://github.com/pvliesdonk/scholar-mcp/issues/825) said so plainly: "Anyone who connects to the server directly never sees it." It names a claude.ai connector and other MCP hosts among those. The skill had also fallen behind the tools; [its revision](https://github.com/pvliesdonk/scholar-mcp/issues/824) found it no longer covered what the server does or how its tools behave.

The server now serves the guidance over MCP, following the skills extension proposal (SEP-2640), so a connected client receives the guidance that matches the server it talks to. It serves nine skills ([resources](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/resources/index.md)):

- `scholar-workflow`, the core. It covers where to search, when a search counts as finished and how to check a zero result, pacing on the shared Semantic Scholar budget, and writing a sentence from its source ([#851](https://github.com/pvliesdonk/scholar-mcp/pull/851), [#865](https://github.com/pvliesdonk/scholar-mcp/pull/865)).
- One skill per kind of source: `scholar-papers`, `scholar-full-text`, `scholar-patents`, `scholar-books` and `scholar-standards` ([#852](https://github.com/pvliesdonk/scholar-mcp/pull/852) to [#856](https://github.com/pvliesdonk/scholar-mcp/pull/856)).
- The activity skills `scholar-citation-check`, `scholar-project` and `scholar-delegation`, described in the sections below.

Each skill declares the tools it names, and the server offers it only when every one of them is exposed. A read-only server, the default, leaves out `scholar-full-text`, whose PDF tools need write mode. A server without EPO credentials leaves out `scholar-patents`. Hiding a tool with `SCHOLAR_MCP_TOOLS_DENY` or `SCHOLAR_MCP_TOOLS_ALLOW` also hides every skill that names it. Nothing turns the skills on: they arrive with the upgrade. The [Claude Code page](https://pvliesdonk.github.io/scholar-mcp/unstable/get-started/claude-code/index.md) lists them and the clients that receive them.

## Checking citations against their sources

[The issue behind it](https://github.com/pvliesdonk/scholar-mcp/issues/857) records a problem the maintainer found in research with this server: "Agent-written research text drifts from its sources." Among its examples are a changed figure and a hedged result stated as settled. This release addresses it in three places.

**Writing from the passage.** The core skill gains five rules for writing a sentence that relies on a source. The passage, not a note or a summary of it, is in context while the sentence is written; quotations are copied, not retyped; a number or a scope is never restated from a note. The source's conditions and hedges stay in the sentence, and after a rewrite the claim is compared with the earlier version ([#865](https://github.com/pvliesdonk/scholar-mcp/pull/865)).

**The check.** A new skill, `scholar-citation-check`, starts with the identity of each cited work, resolved through one `batch_resolve` call. It then matches quotations and numbers in the source text, and only after that compares the claim with its passage. Each claim ends as supported, partly supported, not supported, contradicted, or not checked with its reason. A run that checked no claim counts as a failure. The skill also says who runs the check. It belongs in a fresh context given the claims and the sources, not with the writer re-reading its own draft ([#870](https://github.com/pvliesdonk/scholar-mcp/pull/870)). The skill is served on read-only deployments too. There most paper claims end as not checked because only the abstract is available, which the skill records in the run's header.

**The `find` option.** Until now an agent could only, in [the issue's words](https://github.com/pvliesdonk/scholar-mcp/issues/859), "page through the text and compare by reading." Yet a quotation or a number is settled only by a mechanical match. `convert_pdf_to_markdown`, `fetch_and_convert`, `fetch_pdf_by_url`, `fetch_patent_pdf`, `get_standard` and `get_patent` now accept `find` ([#869](https://github.com/pvliesdonk/scholar-mcp/pull/869)):

- It searches the text the call returns and fetches nothing of its own.
- Verbatim matches come first. Then come matches that differ only in case, spacing, quote or dash style, soft hyphens, or a hyphen between letters, so `risk- based` matches `risk-based`.
- `find_total` counts the matches from `text_offset` on, and `find_matches` lists up to 20, each with its position in the original text and up to 100 characters of context on each side.
- The returned page starts just before the first match. With no match, the result says so and returns the ordinary page.
- `get_patent` also searches the claims when they are requested.

The [full-text tool reference](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/tools/full-text/index.md) describes the parameter.

## Knowing what a deployment can read

[The issue](https://github.com/pvliesdonk/scholar-mcp/issues/858) put it plainly: "Nothing tells an agent which kinds of source this deployment can read in full." `get_server_info` now answers that with two blocks ([#871](https://github.com/pvliesdonk/scholar-mcp/pull/871)):

- `deployment`, from the shared server library ([fastmcp-pvl-core#707](https://github.com/pvliesdonk/fastmcp-pvl-core/pull/707)), says whether the server is read-only, which tools and tool groups are hidden, and which of them the operator removed with an allow or deny list.
- `sources` says, for papers, patents, standards and books, whether this deployment can search them and whether a tool returns their text. It also says whether a personal library is configured and how many entries it holds. It is worked out on each call from the tools a client can see.

A `full_text` of true means a route exists, not that every document has text. A standard is readable only where its body publishes it or the library holds a copy, and books are never read in full. See [`get_server_info`](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/tools/server_info/index.md).

The new `scholar-project` skill starts from that report. An agent tells the user what the deployment cannot do and what the operator could enable. It then keeps records of the work, among them a search log with each query as sent, a ledger of the sources and how each was read, and the open items. A later session resumes from those records, and an update reruns the logged searches for newer work ([#872](https://github.com/pvliesdonk/scholar-mcp/pull/872)). [Its issue](https://github.com/pvliesdonk/scholar-mcp/issues/862) cites earlier agent-run research where searches were "left unfinished and recorded as 'nothing found'" and abstracts were treated as reads.

## Research run by several agents

`scholar-delegation` covers a lead that hands parts of a question to other agents ([#866](https://github.com/pvliesdonk/scholar-mcp/pull/866)). Each agent is briefed with the purpose and the facts, and only one agent at a time calls the tools that share the Semantic Scholar budget. Sources are read in raw text rather than through a client's summary of a page, a record stays open while a search in it is unfinished, and the work is reviewed in a fresh context. [Its issue](https://github.com/pvliesdonk/scholar-mcp/issues/861) reports that three of four errors in agents' findings came through a client fetch tool that returns a model's summary of a page.

## Fixes

- **`search_patents` matched a multi-word query as one phrase.** EPO reads a quoted search value as an exact phrase, so `software bill of materials` found 91 records and `validation software bill of materials` found none ([#819](https://github.com/pvliesdonk/scholar-mcp/issues/819)). A query now matches all its words in any order, and a double-quoted part stays an exact phrase. Inventor and applicant names match the same way, so a name matches in either order; EPO stores names surname first ([#849](https://github.com/pvliesdonk/scholar-mcp/pull/849), [patent tools](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/tools/patents/index.md)).
- **Tools did not say which of them share the Semantic Scholar budget.** The server instructions said such tools share one rate budget, but no tool said it was one of them, so an agent planning parallel work could not tell which calls compete. Each tool that draws on the budget now says so in its description, the PDF fetch tools included ([#823](https://github.com/pvliesdonk/scholar-mcp/issues/823), [#848](https://github.com/pvliesdonk/scholar-mcp/pull/848)).
- **`get_server_info` reported a throttled Semantic Scholar key as failing.** A single `429` on the startup keepalive ping set `key_status` to `failing` with no successful request on record, and it stayed that way for up to an hour while tool calls with the same key were being answered. A `429` says too many requests, not that the key is wrong, and a valid key draws them too ([#882](https://github.com/pvliesdonk/scholar-mcp/issues/882)). `key_status` is now `accepted` once Semantic Scholar answers any request carrying the key, a tool's included, and `rejected` on a `403`. A `429`, a server error or a network error leaves it unchanged. The block reports `last_accepted` and `last_rejected` instead of a failure count, and says nothing about throttling ([#883](https://github.com/pvliesdonk/scholar-mcp/pull/883), [key health](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration/#semantic-scholar-key-health)).

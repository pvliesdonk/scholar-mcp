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

`scholar-workflow` is interim. It declares no `requires-tools`, so it is
served ungated, although it describes the write-tagged PDF tools that
read-only mode hides (the default) and the patent tools that are hidden
without EPO credentials. Its revision for the current server
([#824](https://github.com/pvliesdonk/scholar-mcp/issues/824)) splits it so
that each part is gated on the tools it describes. Until then a deployment
that hides those tools still serves guidance about them.

No stable scholar release may fall between serving the skill
([#825](https://github.com/pvliesdonk/scholar-mcp/issues/825)) and #824: a
stable release in that window would hand every client the ungated interim
skill. Both issues sit in the same release package, `063 workflow-skill`,
under the `ships-atomically` epic
[#846](https://github.com/pvliesdonk/scholar-mcp/issues/846).

---
description: "Run Scholar MCP inside Claude Code through its plugin, or connect Claude Code to a server that already runs."
kind: tutorial
---

# Claude Code

Claude Code can start the server for you, as Claude Desktop does. It can also connect to a server that already runs somewhere else. Started locally, the server runs with your user account's access and trusts the Claude Code session that started it; the [security model](../security-model.md) says what that reaches.

## The plugin

The shortest route. In a Claude Code session, run:

```text
/plugin marketplace add pvliesdonk/claude-plugins
/plugin install scholar-mcp@pvliesdonk
```

The first command registers the `pvliesdonk` marketplace, once. The second opens the plugin's details and asks for a scope:

- **user**: you, in every project on this machine;
- **project**: everyone who works in this repository;
- **local**: you, in this repository only.

The plugin follows stable releases and runs the released package with `uvx` at the version it was published with. Install `uv` first; the machine also needs network access the first time the server starts.

Run `/mcp` to see the server connected. To update or remove the plugin later, open `/plugin`, select it under **Installed**, and choose **Update now** or **Uninstall**; from a shell, `claude plugin update scholar-mcp@pvliesdonk` does the update.

From a shell, without a session (a setup script, say):

```bash
claude plugin marketplace add pvliesdonk/claude-plugins
claude plugin install scholar-mcp@pvliesdonk
```

The shell form installs at user scope unless `--scope project` or `--scope local` says otherwise, and the plugin loads when Claude Code next starts.

## The command

Without the plugin, install the server as a command, then register it with Claude Code:

```bash
uv tool install "pvliesdonk-scholar-mcp"
claude mcp add --transport stdio scholar-mcp -- scholar-mcp serve
```

Claude Code runs whatever follows the `--`, so settings for the server go on the command line as environment variables: `--env NAME=value` before the server's name, one per variable, from the [configuration reference](../reference/configuration.md). The entry is stored for the current project; `--scope user` makes it available in every project. `/mcp` shows it connected.

## A server that already runs

When someone runs the server for you over HTTP, register its URL instead:

```bash
claude mcp add --transport http scholar-mcp https://mcp.example.com/mcp
```

With a bearer token, add `--header "Authorization: Bearer <token>"`. Which credential the server wants is up to whoever runs it; [A remote server](http-client.md) covers both kinds.

## Ask Claude one question

> Which version of Scholar MCP is running?

Claude calls the server's `get_server_info` tool, which reads the server's version and the protocol revision in use and changes nothing. Then the first task below.

### Your first task

<!-- DOMAIN-CLAUDE-CODE-FIRST-TASK-START -->
<!-- The first task to give Claude Code with this server, read-only where the server has such a mode, and the `--env` settings it needs; kept across copier update. -->
When you install the plugin, Claude Code asks for its settings. Only the cache directory is required: give it a writable local path such as `~/Documents/scholar-mcp`. Read-only mode is on by default. Enter a Semantic Scholar API key there too if you have one, and an EPO OPS key and secret to turn on the patent tools.

With the command instead of the plugin, pass the same settings with `--env`:

```bash
claude mcp add --transport stdio \
  --env SCHOLAR_MCP_CACHE_DIR="$HOME/.local/share/scholar-mcp" \
  --env SCHOLAR_MCP_S2_API_KEY=your-key \
  scholar-mcp -- scholar-mcp serve
```

The key is optional: without one, requests share Semantic Scholar's public capacity and are throttled more often. Then give Claude a read-only task:

> Find the three most cited papers on retrieval-augmented generation and show how they cite each other.

That uses search and the citation graph. PDF download and conversion need write mode and a docling-serve; [PDF conversion](../use/pdf-conversion.md) covers both.

Claude Code receives the server's skills over MCP: `scholar-workflow` on research method, `scholar-delegation` on research run by several agents, `scholar-citation-check` on checking that a text's citations say what its sources say, `scholar-project` on starting, resuming and updating a research project, and one skill each for papers, full text, patents, books and standards. The server offers a source skill only when it exposes the tools that skill names, so a read-only server leaves out `scholar-full-text` and a server without EPO credentials leaves out `scholar-patents`. From the next stable release, the plugin no longer bundles a copy. A client or setup that does not support skills over MCP does not get it: `claude -p`, cloud sessions, the Agent SDK, and Team or Enterprise organisations until an Owner turns on skills over MCP.
<!-- DOMAIN-CLAUDE-CODE-FIRST-TASK-END -->

## Next

- [Claude Desktop](claude-desktop.md): the same server in the desktop app.
- [Installation](installation.md): the other ways to install it.
- [Use](../use/index.md): what the server does for real tasks.

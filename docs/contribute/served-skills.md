---
description: "Serve an agent skill from the package over MCP, gate it on the tools it needs, and keep the tests passing."
kind: how-to
---

# Served skills

A skill is a folder with a `SKILL.md` in it, written for the model, such as a long procedure or a workflow that spans many tool calls. The server serves the skills in its package over MCP, through the skills extension (SEP-2640). Where the client supports that extension, the model sees each skill's name and description up front and loads the body on demand. Any other client sees the files as ordinary `skill://` resources. Which text belongs in a skill, and which stays in a tool description, is in the `writing-model-facing-text` skill under `.agents/skills/`.

`make_server` hands the `src/scholar_mcp/skills/` folder to pvl-core's `register_skills`, and the skills are served when `finalize_instructions` runs. With no folder, or none of its skills visible, the server serves nothing and advertises no `io.modelcontextprotocol/skills` extension.

## Add a skill

1. Create `src/scholar_mcp/skills/<name>/SKILL.md`. The folder name must equal the `name` in its front matter.
2. Write the front matter: `name`, a `description` that follows the tool-description recipe in `writing-model-facing-text`, and `metadata.requires-tools` when the skill is about tools a deployment can hide (next section). The description also appears on `docs/reference/resources.md`, which Vale lints, so it must pass the project's prose rules too, which reject an em-dash.

    ```yaml
    ---
    name: triage-notes
    description: Triage the inbox with the note tools.
    metadata:
      requires-tools: search read write
    ---
    ```

3. Put any further files the skill reads next to `SKILL.md`. Every file in the folder is served, so keep Python modules and other files the model does not need out of a skill folder.
4. Run `uv run pytest tests/test_served_skills.py`.
5. Regenerate the reference with `uv run python scripts/gen_reference.py` and commit `docs/reference/resources.md`. The page lists `skill://<name>/SKILL.md` and `skill://<name>/_manifest` for each skill, so a new, renamed or removed skill makes it stale, and both the `gen-reference` pre-commit hook and the reference check in CI fail until you do.

Skills are read one level down only, from the folders that hold a `SKILL.md`; hidden folders are skipped. A skill folder that is or contains a symlink, a folder named differently from its skill, and a skill name registered twice each make `make_server` raise `ConfigurationError`.

The folder is part of the package, so the wheel and the Docker image carry it.

## Gate a skill on its tools

`requires-tools` sits under `metadata`, as one string of tool names separated by spaces. The Agent Skills specification types every `metadata` value as a string, so a YAML list is rejected. A `requires-tools` or `requires_tools` key anywhere else (at the top level, or underscored under `metadata`) would be ignored and leave the skill always served, so `make_server` raises `ConfigurationError` for it instead.

A skill is served only while every tool it names is exposed to clients: registered, and still visible after tag visibility and the operator's `SCHOLAR_MCP_TOOLS_ALLOW` or `SCHOLAR_MCP_TOOLS_DENY`. A skill without the key is always served. Per-subject authorization does not hide a skill; the check runs once, at `finalize_instructions`. Each skill it leaves out logs one `DEBUG` line, `skill_hidden name=%s hidden=%s not_registered=%s`, naming the required tools that were hidden and those never registered.

An instructions snippet that names a gated skill's URI takes the same tools in its `requires_tools=`, so the snippet goes when the skill does.

## The tests

`tests/test_served_skills.py` is template-owned. It builds the widest server: the environment from the `[tool.docs-reference.env]` table in `pyproject.toml` (the one `scripts/gen_reference.py` reads) and the project's `config_contract_env` fixture when `tests/conftest.py` has one, built for the HTTP transport. Against that server it checks that:

- the served skills are exactly the folders under `skills/`, or, with none, that the server advertises no skills extension;
- every file of each skill reads back over MCP byte for byte;
- each skill fits Claude's scan limits below (the test measures every file, even the types Claude skips);
- every name in a skill's `requires-tools` is a tool that server exposes (`test_required_tools_are_exposed_by_the_widest_server`).

A skill gated on a tool the widest server hides is not served there, so it fails these tests. When a project hides tools by default, such as write tools in a read-only mode, the variables that expose them belong in `[tool.docs-reference.env]`; the reference pages then document those tools too. A fresh render has no such table: create it inside the `PROJECT-DOCS-CHECKS-START` / `PROJECT-DOCS-CHECKS-END` block of `pyproject.toml`, or the `template-conformance` push hook rejects it as drift.

## Claude's limits

Claude Code scans a served skill: at most 100 KB per text file and 400 KB per skill, and a server shows at most 100 skills. PNG, JPEG, GIF, BMP, ICO, SVG and PDF files, font, audio and video files, and dependency lock files are neither scanned nor counted. A skill with an archive, another binary file such as WebP or OTF, or text in a folder such as `dist/` does not load.

Skills over MCP is a public beta in Claude Code v2.1.331 and later. The model gets no served skill in:

- `claude -p`, cloud sessions, `claude remote-control` server mode, GitHub Actions and the Agent SDK;
- servers in the Claude desktop app: its connectors, desktop extensions and `claude_desktop_config.json`;
- connections through a cloud provider, a custom `ANTHROPIC_BASE_URL`, `apiKeyHelper` or `ANTHROPIC_AUTH_TOKEN`;
- organisations with HIPAA or zero data retention compliance settings;
- Team and Enterprise organisations, until an Owner turns on the Skills over MCP setting for connectors, or managed settings set `disableDirectMcpSkills` to `false` for other servers.

Other MCP clients may differ; these limits are Claude Code's. A fact a tool call depends on stays in its description, a parameter or its result, never only in a skill.

## Skills in the Claude Code plugin

The plugin under `.claude-plugin/plugin/` reaches only Claude Code users who install it, while the server reaches every client. Serve a skill from `src/scholar_mcp/skills/`, and keep one in the plugin's `skills/` folder only when the server cannot serve it, such as a skill for getting the server running in the first place. One skill lives in one place: a copy in each drifts.

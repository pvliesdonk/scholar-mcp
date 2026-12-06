# Resources

## Reading a resource

A resource is data this server serves at a URI, for a client to attach to the conversation rather than for the model to call. In Claude Code, mention one as `@<server>:<uri>`, where `<server>` is the name you gave this server when you added it; a resource template takes its parameters in the URI.

## `scholar-workflow/SKILL.md`

`skill://scholar-workflow/SKILL.md` (text/markdown)

Use when the user asks you to search, retrieve, or reason about scholarly sources (papers, patents, books, or standards); guides tool selection, chaining, and cross-domain workflows.

## `scholar-workflow/_manifest`

`skill://scholar-workflow/_manifest` (application/json)

File listing for scholar-workflow

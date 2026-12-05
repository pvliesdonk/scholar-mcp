---
description: "How to point Scholar MCP at a BibTeX file describing documents you obtained yourself, and what the server reports about it."
kind: how-to
---

# Personal library

Some documents never come from an open source: a standard you bought, a paywalled paper your library gave you, a vendor report. If you describe them in a BibTeX file, Scholar MCP can read that file and know each document you hold. The documents stay where you keep them; the server never copies, moves or changes them.

## Set it up

Set two variables:

| Variable | What it names |
|---|---|
| `SCHOLAR_MCP_LIBRARY_BIB` | The BibTeX file. Leave it unset and the library is off. |
| `SCHOLAR_MCP_LIBRARY_ROOT` | The folder that relative paths in the `file` fields start from. Leave it unset when they start from the BibTeX file's own folder. |

A relative value starts from the server's working directory, as `SCHOLAR_MCP_CACHE_DIR` does.

A library kept in a repository often holds the BibTeX file one folder down and writes each path from the repository's top folder. Set the root to that top folder:

```bash
SCHOLAR_MCP_LIBRARY_BIB=/srv/papers/bib/library.bib
SCHOLAR_MCP_LIBRARY_ROOT=/srv/papers
```

The server does not read the file when it starts. It reads it when the first tool that uses the library runs; this release adds the setting, and the tools that use the library come in later releases. After that first read, each use checks the file's modification time and reads the file again when you have changed it, so an edit needs no restart. Whether each document exists is checked at that read too: a document you add or remove later shows up at the next read, after you next change the BibTeX file or restart the server.

## Describe each document

Each entry names its document in a `file` field. Two forms work:

- A plain path, relative to the root or absolute: `file = {docs/smith2020.pdf}`.
- Zotero's `description:path:type` form, which Zotero's BibTeX export writes: `file = {Full Text:docs/smith2020.pdf:application/pdf}`.

When a `file` field lists several files, separated by `;`, the first PDF counts.

From each entry the server keeps the citation key, entry type, title, authors, year, `doi`, the arXiv identifier (`eprint` with `archivePrefix = {arXiv}`, or else a `doi` of the form `10.48550/arXiv.2101.00001`), `isbn`, `number`, `keywords` and `url`. Identifiers match however they are written. Case does not matter for a DOI or an arXiv identifier, nor does a `https://doi.org/` or `arXiv:` prefix, and an arXiv version suffix is ignored. An ISBN-10 matches its ISBN-13.

## Check what was read

Each time the server reads the file, its log says what it found. One line per document the file names that is missing:

```text
library_file_missing citekey=doe2021 path=/srv/papers/docs/doe2021.pdf
```

A document the server's user cannot reach, because its folder or the file itself is closed to that user, gets a line of its own. The rest of the library still loads:

```text
library_file_unreadable citekey=roe2022 path=/srv/papers/private/roe2022.pdf error=PermissionError
```

Then one summary:

```text
library_loaded bib=/srv/papers/bib/library.bib entries=212 files_missing=1 files_not_pdf=0 entries_without_file=0 blocks_failed=0 duplicate_citekeys=0 duplicate_fields=0
```

- `files_missing` counts both kinds above: documents that are absent and documents the server cannot reach.
- `files_not_pdf` counts documents the server could read that carry no PDF marker (`%PDF-`) in their first KiB.
- `blocks_failed` counts entries the parser could not read; a warning before the summary gives the line each one starts on.
- `duplicate_citekeys` counts entries that reuse an earlier citation key. The first entry keeps the key; the later one is skipped.
- `duplicate_fields` counts entries that give a field twice. They are kept with the first value of the field, as BibTeX keeps them.

If the file is missing or cannot be read, the library is empty, the log says `library_unreadable` (or `library_unparseable` when the file was read but could not be parsed), and the rest of the server works as before. Fix the file and the next use reads it.

## Give a container read-only access

A container sees only what you mount into it. Mount the library's folder read-only, so nothing in the container can change your documents, and point the variables at the path inside the container. [Docker](../deploy/docker.md#a-personal-library) shows the mount, and the config wizard writes it when you give it the library folder as the library root.

## Keep a personal licence personal

A document licensed to you alone, such as a standard bought for one reader, belongs on a server only you use. Every caller of a server works with the same library, so on a server several people share, your copy is theirs too. The [security model](../security-model.md) says who can reach the server.

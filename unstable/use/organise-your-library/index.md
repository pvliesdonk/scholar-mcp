# Organise your library for the server

[Personal library](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/index.md) says how to point the server at a BibTeX file and what each tool does with it. This page is about the file and the documents it names: how to keep them so that the server finds every document you hold and attaches it to the right paper, book or standard. It starts with what each entry needs, then sets up Zotero with Better BibTeX, the pair this project recommends, and ends with how to check the result.

## What each entry needs

### A PDF in the `file` field

Only PDFs are served or converted. A document in any other format is still listed by `search_library`, with `is_pdf: false`, but the fetch tools and `get_standard` pass over it and a download link refuses it.

When an entry names several files, the server takes the first one whose type is a PDF or whose name ends in `.pdf`, and otherwise the first file. It decides by the field alone, before it looks at the disk, so a missing first PDF is not replaced by a later one. Keep the PDF you want served first in the list. [Describe each document](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#describe-each-document) lists the forms of `file` the server reads.

### An identifier that ties it to a record

| What the document is                                     | Write                                                                     | It then attaches to                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| A paper                                                  | `doi`, or the arXiv identifier in `eprint` with `archivePrefix = {arXiv}` | the paper in `get_paper`, `batch_resolve`, `fetch_paper_pdf` and `fetch_and_convert` |
| A book, or a whole volume of proceedings or a collection | `isbn`                                                                    | the book in `get_book`                                                               |
| A standard                                               | `number`, holding the identifier as `get_standard` reports it             | the standard in `get_standard`                                                       |

The other forms of each identifier the server accepts are in [Describe each document](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#describe-each-document). An entry without any of these is still found by `search_library`, by its citation key or by words from its title, authors or year, but it never attaches to a record.

A chapter or a paper in proceedings often carries the ISBN of the volume it appears in. That ISBN names the volume, so the entry never attaches to the volume's record: holding one chapter isn't holding the book. An entry counts as a part when its type is `@inbook`, `@incollection`, `@inproceedings`, `@conference`, `@inreference`, `@suppbook` or `@suppcollection`, or when it has a `booktitle`. Keep the `isbn` there for your citations, and find the part with `search_library`. To attach the volume, give it an entry of its own, such as `@book` or `@proceedings`.

For a standard, write the whole identifier and nothing else. Give the edition year where the standard has one, as in `ISO 9001:2015`, and leave off any amendment or version after it. An identifier without a year, such as `RFC 9000`, is written as it stands. [Standards you hold](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#standards-you-hold) gives the full rules.

A national adoption whose text is identical to the international standard is filed under the international number: write `number = {ISO 9001:2015}` and keep the national designation in `note`. [Standards you hold](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#standards-you-hold) shows the entry.

### The keyword `preview` on a preview

A preview, such as the first pages a publisher gives away, is marked with `keywords = {preview}` so that it is never taken for the standard's text. In Zotero, give the item the tag `preview`; Better BibTeX and Zotero's own exporters both write tags to `keywords`. [Previews](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#previews) says how a marked entry is reported.

### A citation key that stays the same

The server caches the Markdown it converts from a library document under a name made from the entry's citation key and the document. Rename the key and the next conversion runs from scratch, while the old Markdown stays in the cache's `md/` folder until you delete it. An agent that noted the old key no longer finds the entry by it.

Keys must also be unique within the file. An entry that reuses an earlier entry's key is skipped, and the log counts it as `duplicate_citekeys`.

## Zotero with Better BibTeX

[Better BibTeX](https://retorque.re/zotero-better-bibtex/) is a Zotero plugin. It suits the server better than Zotero's own BibTeX export:

- Its "Keep updated" export rewrites the BibTeX file a few seconds after you change the library, while Zotero is running, and the server reads the new file at its next use. Zotero's own export is written once and not updated.
- Better BibTeX 8 and later keep a citation key once it is set; it changes only when you refresh it or edit it. Zotero's own exporters compute a key at each export unless the item stores one, so a key can change with the item's title or with what else you export.
- It writes a Standard item's `number`. Zotero's own BibTeX export never does, so standards exported that way attach to nothing.

To set it up:

1. Install Better BibTeX in Zotero.
1. Export your library, or the collection the server should see, in the "Better BibTeX" or "Better BibLaTeX" format, with "Keep updated" ticked. Save the file in a folder of its own, such as `/home/me/bib/library.bib`.
1. Enter each standard as a Zotero Standard item, with its identifier in the Number field.
1. Tag each preview `preview`.

Better BibTeX writes the arXiv identifier of a preprint to `eprint`, with `archiveprefix` or `eprinttype`, and its tags to `keywords`, so papers and previews need nothing more.

### Absolute paths

Zotero and Better BibTeX write the absolute path of each attachment. A file Zotero stores lies inside its `storage` folder:

```
@article{smith2020,
  title = {A Study of Widgets},
  doi = {10.1234/widgets.2020},
  file = {/home/me/Zotero/storage/ABCD1234/smith2020.pdf}
}
```

A linked file, one Zotero points at rather than stores, keeps the absolute path of the folder it lies in. A server on the same computer reads these paths as written. `SCHOLAR_MCP_LIBRARY_ROOT` plays no part in finding them, but it still sets which PDFs a [download link](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#hand-a-document-to-another-machine) may serve. With the BibTeX file outside Zotero's folder, set the root to that folder:

```
SCHOLAR_MCP_LIBRARY_BIB=/home/me/bib/library.bib
SCHOLAR_MCP_LIBRARY_ROOT=/home/me/Zotero
```

A download link can then reach every PDF in Zotero's folder, attachments of items outside the exported collection included. A linked file outside that folder is read but can't be downloaded.

Paths written on Windows, such as `C:\Users\me\Zotero\storage\...`, can't be read by a server on Linux, in a container or not.

### In a container

A container sees only what you mount. Mount Zotero's folder read-only at the same absolute path it has on the host, so the paths in the BibTeX file name the same files inside the container. Each folder outside it that holds linked files needs a mount of its own, at its own path. With `docker run`, add `-v /home/me/Zotero:/home/me/Zotero:ro` and `-v /home/me/bib:/home/me/bib:ro`, and set the two variables as in the Compose example below. In Compose, add both mounts in `compose.override.yml`:

```
services:
  scholar-mcp:
    volumes:
      - /home/me/Zotero:/home/me/Zotero:ro
      - /home/me/bib:/home/me/bib:ro
    environment:
      SCHOLAR_MCP_LIBRARY_BIB: "/home/me/bib/library.bib"
      SCHOLAR_MCP_LIBRARY_ROOT: "/home/me/Zotero"
```

Mount the BibTeX file's folder, not the file alone: a mount of one file keeps showing the old copy when a program saves the file by replacing it. The `:ro` suffix keeps the container from changing your documents, and the server reads them only. The container's user also needs read access to the files; [UID/GID](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/docker/#uidgid) says how to match it to their owner. [Docker](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/docker/#a-personal-library) covers the general mount. The config wizard mounts the library root at `/data/library`, which breaks absolute paths, so write this mount by hand.

### Relative paths

Two exports write paths relative to the BibTeX file's folder instead, so the mount is free of the host's layout:

- Better BibTeX's hidden preference `relativeFilePaths`, off by default, writes each path relative to the export's folder, and a file outside that folder as a `../` path.
- Zotero's own export with "Export Files" ticked writes the BibTeX file into a new folder and copies each attachment beside it, under `files/`. It is a one-off copy: export again after adding documents.

The server resolves a relative path against `SCHOLAR_MCP_LIBRARY_ROOT`, which defaults to the BibTeX file's folder. Leave it unset for these exports, since that is the folder the paths start from. In a container, mount a folder that holds the BibTeX file and every document under the same relative layout. A download link serves only PDFs under the root, so a document reached through `../` can't be downloaded.

## Other reference managers

The server reads a BibTeX file from any manager, but each writes the fields its own way.

| Manager                                       | Status          | What to know                                                                                                                                                                                                                                               |
| --------------------------------------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| JabRef                                        | works           | The server resolves a relative path against `SCHOLAR_MCP_LIBRARY_ROOT` only, while JabRef uses its own file directories. Set the root to the folder JabRef resolves the paths against. Keywords separated by `,` or `;` both work.                         |
| Zotero, own BibLaTeX export                   | works with care | It writes a Standard item's `number`. Keys can change between exports, and the file isn't updated.                                                                                                                                                         |
| Zotero, own BibTeX export                     | works with care | As the BibLaTeX export, but it writes no `number` for a Standard item, so standards attach to nothing.                                                                                                                                                     |
| Mendeley Desktop                              | works with care | The server reads a `file` field such as `{:/home/me/papers/smith2020.pdf:pdf}` with a Linux or macOS path, but not a Windows drive path written as `C$\backslash$:`. Tags in a `mendeley-tags` field are not read, so a preview tagged there isn't marked. |
| KBibTeX                                       | works with care | Its BibLaTeX mode writes `file`, which is read. Its BibTeX mode writes `localfile`, which is not.                                                                                                                                                          |
| calibre                                       | works with care | A book held in one format works, when its path exists on the server. A book held in several formats gets them all in one `file` field separated by `,`, which isn't read. Its `tags` field is not read; `isbn` is.                                         |
| BibDesk                                       | not read        | Its `Bdsk-File-N` link fields are not read, so its entries have no document.                                                                                                                                                                               |
| EndNote                                       | no documents    | Its stock BibTeX Export style has no file field, so its entries have no document.                                                                                                                                                                          |
| Mendeley Reference Manager, Citavi, Paperpile | unknown         | Whether their exports name each file is not established. Check an entry with `search_library` before relying on one.                                                                                                                                       |

An entry with no readable `file` still matches its paper, book or standard by identifier; the record's `library` object then says `file_exists: false`.

### CSL-JSON

The server reads BibTeX only. The CSL-JSON format has no field for a file's location. Zotero's CSL JSON export writes a PDF that has no parent item as an entry of its own, with its title and web address but not where the file is, and leaves out the PDFs attached to items. A CSL-JSON export from Zotero can't tell the server where your documents are. Reading CSL-JSON as well is tracked in [#796](https://github.com/pvliesdonk/scholar-mcp/issues/796).

## Check that it worked

The server reads the BibTeX file when a tool first uses the library, not when it starts, and again at the first use after the file changes. Ask the agent to call `search_library` with one of your citation keys; each read writes a summary to the log:

```
library_loaded bib=/home/me/bib/library.bib entries=212 files_missing=0 files_not_pdf=0 entries_without_file=0 blocks_failed=0 duplicate_citekeys=0 duplicate_fields=0
```

A `library_file_missing` line before it names each document the server couldn't find, with the path it tried. A path from the host that is absent in the container shows up here. A `library_file_unreadable` line names a document it can't open. [Check what was read](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/#check-what-was-read) explains each count.

The `search_library` result for one citation key shows what the server kept from the entry: `doi`, `arxiv_id`, `isbn`, `number` and `keywords`, with `file_path`, `file_exists` and `is_pdf`. A field missing there was not in the export, or not in a form the server reads; a standard without `number` points at Zotero's own BibTeX export.

Last, ask for the record itself: `get_paper` with the DOI, `get_book` with the ISBN, or `get_standard` with the identifier. A record your library holds carries a `library` object with the citation key. When `get_standard` finds an entry whose `number` holds more than the identifier, the log names it:

```
library_number_not_whole citekey=iso9001
```

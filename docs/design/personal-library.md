# Personal library

An operator who obtained documents by hand (licensed standards, paywalled
papers, vendor reports) describes them in one BibTeX file. Scholar MCP reads
that file and knows each entry: its citekey, identifiers, bibliographic
fields and the file it names. The files stay where the operator keeps them;
the server copies nothing and writes nothing there. Epic
[#353](https://github.com/pvliesdonk/scholar-mcp/issues/353) holds the
story; this page is extended by each of its layers.

## The loader (#354)

[#354](https://github.com/pvliesdonk/scholar-mcp/issues/354) reads the
library. Its "Decisions (2026-12-04)" comment settles the behaviour below.

### Configuration

- `SCHOLAR_MCP_LIBRARY_BIB` names the `.bib` file. Unset, the feature is
  inert: `Service.library` is `None` and no tool changes behaviour.
- `SCHOLAR_MCP_LIBRARY_ROOT` names the folder relative `file` paths resolve
  against. Unset, it is the `.bib` file's own folder. Set without a `.bib`,
  it is ignored with a `library_root_ignored` warning, not refused: the
  feature is inert either way, and a server that refuses to start over an
  inert setting helps no one.
- Both are plain `Path` fields, like `SCHOLAR_MCP_CACHE_DIR`: a relative
  value resolves against the process working directory. `PersonalLibrary`
  resolves both to absolute paths when it is built, so a later layer that
  serves only files under the root compares resolved paths.
- The config wizard mounts the root, not the `.bib`. `library_root` carries
  a `dockerVolume` hint (`/data/library`, read-only), so the wizard's Docker
  and Compose output binds the host folder the operator names at
  `/data/library:ro` and sets the variable to that container path.
  `library_bib` has no hint, and the wizard passes its answer through as
  given; the operator gives the `.bib`'s path inside the container. A hint on
  the `.bib` would mount one file, and a single-file bind mount keeps the
  file the container saw at start: an exporter that saves by writing a new
  file and renaming it over the old one leaves the container reading the old
  copy, which defeats reloading on change. With the root unset, it would
  also default to the folder the file is mounted in, which holds no
  documents. A `.bib` kept outside the library folder needs a mount the
  operator adds by hand.

### Reading and reloading

`Service.__init__` binds a `PersonalLibrary` (it exists before `start()`,
so a test's unstarted `Service` has it too); nothing is read then. The first
lookup reads the file. Each later lookup costs one `stat`: the file is parsed
again only when its `(st_mtime_ns, st_size)` differs from the last load.
A failed load is remembered the same way, so a missing, unreadable or
unparseable `.bib` logs once, not on every lookup, and is read as soon as it
appears or changes. A parse that raises (rather than reporting failed
blocks) is caught broadly at the load boundary for that reason: otherwise
the signature would never be recorded and every lookup would parse, and
fail, again. There is no sync command and no table.

Parsing a library of a thousand or so entries takes most of a second, so
every method is synchronous and async callers go through
`asyncio.to_thread`. A reload holds a lock, so concurrent first lookups parse
once.

### Parsing

`bibtexparser` 2.x, a core dependency: it is pure Python and pulls only
`pylatexenc`. The parse stack is fixed in code rather than taken from the
library's default, which its documentation warns may change in a minor
release: `@string` references resolved, enclosing braces and quotes removed,
field keys lower-cased.

- **Display fields only are LaTeX-decoded.** Title and author names go
  through `pylatexenc` (`{\"u}` becomes `ü`, grouping braces go). Identifier,
  URL and file fields do not: LaTeX reads `%` as a comment, so decoding a URL
  would truncate it.
- **Authors are split before decoding**, with bibtexparser's brace-aware
  splitter, so a corporate author written `{Widget and Gadget Consortium}`
  stays one name.
- **Rejected blocks.** A repeated citekey keeps its first entry. An entry
  that repeats a field is kept with the field's first value, as BibTeX
  itself keeps it with a warning; bibtexparser sets such an entry aside
  before any middleware runs, so the loader drops the repeats and runs the
  parse stack over it. Dropping them first also keeps `NormalizeFieldKeys`
  from logging its own unstructured warning beside `library_duplicate_field`.
  (A field repeated only in letter case, `Title` and `title`, is not set
  aside by the parser; there bibtexparser's warning is the only report, and
  its last value wins.) Any other failed block is lost and logged.

### Fields kept per entry

`LibraryEntry` holds the citekey, entry type, title, authors, year (or the
year of a biblatex `date`), DOI, arXiv identifier, ISBN, `number`,
`keywords`, `url`, the resolved file path, whether that file exists, and
whether it is a PDF.

- **arXiv identifier**: `eprint` when `archivePrefix` (or biblatex
  `eprinttype`) is `arXiv`. Without one, a DataCite arXiv DOI
  (`10.48550/arXiv.<id>`, any case) names the identifier: that is arXiv's
  own registration, a fixed mapping rather than a guess, so the entry is
  indexed under both the DOI and the identifier.
- **Normalised identifiers.** A DOI is lower-cased without a `doi:` or
  `https://doi.org/` prefix; an arXiv identifier without prefix, URL or
  version suffix (both identifier schemes); an ISBN as its ISBN-13 when the
  check digit is valid, so an ISBN-10 and its ISBN-13 match. Lookups
  normalise the query the same way.
- **`number`** is kept as written. It is an issue number as often as a
  report or standard number, so it is indexed to every entry that carries
  it. Its lookup key goes through `resolve_identifier_local`, the standards
  client's identifier normalisation, when that recognises a standard, and is
  otherwise the value with whitespace collapsed and case folded.

### The `file` field

A plain relative or absolute path, or Zotero's `description:path:mime` form;
several files are separated by `;`. A part with at least two unescaped
colons is the Zotero form, which keeps a Windows drive letter in a plain
path whole; Zotero's `\:`, `\;` and `\\` escapes are undone. The first file
declared `application/pdf` or named `*.pdf` wins; otherwise the first file.

"Is a PDF" is judged by content: `%PDF-` in the first KiB. The PDF format
lets a header follow some leading bytes, and real producers write such
files, so a byte-0 check would call valid PDFs non-PDF.

Whether a file exists and whether it is a PDF are checked when the `.bib`
is loaded and kept in the snapshot. The loader stats each document itself
and sorts the outcome three ways, the same on every supported Python:

- **absent** (`ENOENT`, `ENOTDIR`, or a path that is not a regular file):
  `library_file_missing`;
- **unreachable** (any other error from `stat` or from opening the file,
  such as a folder the server's user may not search under a read-only bind
  mount): `library_file_unreadable` with the error's name;
- **present**: its first KiB is read for the PDF marker.

Absent and unreachable documents both have `file_exists` false and both
count as `files_missing` in the summary; `files_not_pdf` counts only
documents that were read. Only the document's own entry is affected.
`Path.is_file` cannot make this distinction portably: up to Python 3.13 it
raises a permission error (which would end the whole load), and from 3.14,
where it delegates to `os.path.isfile`, it reports the document as absent.
A path that cannot be resolved (a symlink loop) is kept as written. A document added or removed later is
seen at the next load, after the `.bib` changes or the server restarts, so
a layer that serves a file checks it again at that point.

### What the operator sees

The `.bib` is read only by a lookup, so nothing is logged at start and,
until a tool uses the library, nothing is logged at all. At each load: one
`library_file_missing` warning per entry whose file is absent, one
`library_file_unreadable` warning per file the server cannot reach, one
warning per rejected or recovered block (with its one-based
line), and one `library_loaded` summary at INFO with the counts of entries,
missing files, non-PDF files, entries without a file, failed blocks,
repeated citekeys and entries with a repeated field. Nothing in the
bibliography is a server fault, so nothing logs at ERROR.

### The interface later layers use

`Service.library` is a `PersonalLibrary | None`. Its `index()` returns an
immutable `LibraryIndex` snapshot, after the one-`stat` reload check, and
every lookup is on the snapshot, so a caller whose lookups must agree
queries one snapshot: `get(citekey)` (case-insensitive), `find_by_doi`,
`find_by_arxiv` and `find_by_isbn` (each one `LibraryEntry` or `None`; the
first entry in file order wins a shared identifier), and `find_by_number` (a
tuple). `entries`, or iterating the snapshot, gives every entry in file
order, for search. `bib_path` and `root` are absolute.

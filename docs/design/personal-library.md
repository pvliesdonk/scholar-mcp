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
  indexed under both the DOI and the identifier. Without either, an
  `arxiv.org/abs/<id>` URL in `url` (`http` or `https`, `www.` or not, a
  version, both identifier schemes) names it (#797): Zotero's built-in
  BibTeX export writes no `eprint`, so a preprint since published, carrying
  its journal's DOI, has the identifier only there. The URL comes last
  because it is a link the operator may point anywhere, while `eprint` and
  the DataCite DOI name the identifier by definition; a journal DOI does
  not stop it. Only the abstract page counts: `/pdf/` and listing URLs do
  not. A class suffix after the identifier, as Zotero's BibLaTeX export
  writes it (`eprint = {2101.00001 [cs.CR]}`), is dropped. An old-scheme
  identifier keeps its subject class (`math.gt/0309136`), so it does not
  match `math/0309136`: arXiv's identifier help says the class is optional
  but not that the canonical form drops it (see the reference page).
- **Normalised identifiers.** A DOI is lower-cased without a `doi:` or
  `https://doi.org/` prefix; an arXiv identifier without prefix, URL or
  version suffix (both identifier schemes); an ISBN as its ISBN-13 when the
  check digit is valid, so an ISBN-10 and its ISBN-13 match. Lookups
  normalise the query the same way.
- **One ISBN per entry**: the first valid ISBN of an `isbn` field split on
  `,` and `;`. A Zotero ISBN field can hold several separated by spaces
  (#797), yet one ISBN may itself be written with spaces between its parts,
  so a plain whitespace split would break it: an item is read whole first,
  spaces and hyphens removed, and only when that is not a valid ISBN is it
  split on whitespace. When no ISBN in the field is valid, the first item
  is kept, normalised, so it still matches the same text. The other ISBNs
  are not indexed. Limit: an ISBN written in space-separated groups and
  followed by another book's ISBN in the same item
  (`0 306 40615 2 9781861972712`) indexes the second book's, because the
  groups are not valid tokens on their own. Joining leading groups to 10 or
  13 characters would fix it; it is left documented, since how Zotero
  separates ISBNs was not read in its code (see the reference page).
- **A part of a volume is not indexed by ISBN** (#817). biblatex gives
  `@incollection` an optional `isbn`, the collection's
  (`reference/chapter-citation-entry-types.md`), and in one operator's
  library of about 1,360 entries, 5 parts (4 `@inproceedings`, 1
  `@incollection`) carry their volume's ISBN (#817). Such an entry marked
  the volume's `get_book` record as held. An entry counts as a part when its type is `inbook`,
  `incollection`, `inproceedings`, `conference`, `inreference`, `suppbook`
  or `suppcollection`, or when it has a `booktitle` whatever its type
  (`LibraryEntry.is_part`). It keeps its `isbn`, which `search_library`
  shows, but `find_by_isbn` never returns it. A whole volume (`@book`,
  `@proceedings`, `@collection`) and a report with its own ISBN still
  match. A part's record pointing at its book ("the library holds a
  chapter of this book") is not built; `search_library` finds the part.
- **`number`** is kept as written, less its grouping braces: Zotero's
  BibLaTeX export protects a word with an inner capital, writing
  `{ISO} 9001:2015`, and a brace inside the identifier keeps it from
  resolving (#797). Only unescaped `{` and `}` go; the text between them
  stays. Removing them where the entry is built means the index key and the
  standards match (`_names_standard`) both see `ISO 9001:2015`, and so does
  the `number` a tool reports. It is an issue number as often as a
  report or standard number, so it is indexed to every entry that carries
  it. Its lookup key goes through `resolve_identifier_in_text`, the standards
  client's identifier normalisation (Matching, point 5), when that
  recognises a standard, and is otherwise the value with whitespace
  collapsed and case folded.

### The `file` field

A plain relative or absolute path, or the `description:path:type` record
Zotero, JabRef and Mendeley write; several files are separated by `;`.

Escapes are undone by form (#797). In every path, a backslash before `:`,
`;`, `\`, `{` or `}` is undone: Better BibTeX escapes all five when it
lists several bare paths, and a record writer that escapes only some
(JabRef: `;`, `:`, `\`) writes a literal backslash as `\\`, so `\\{` still
reads as `\{`. `\$` is undone in a record only, where Zotero writes it. No
exporter escapes `$` in a bare path, and Better BibTeX writes a lone path
unescaped, so there `\$` stays a backslash and a dollar sign (a Windows
`C:\Users\me\$data\a.pdf` keeps its separator).

A part with fewer than two unescaped colons is a plain path, which keeps a
Windows drive letter whole. A part with two or more is a record only when
its ends say so (#797): the description is empty (JabRef, Mendeley,
calibre: `:path:PDF`), or the last piece is empty, a MIME type (Zotero:
`application/pdf`) or a type name (JabRef: `PDF`). A MIME type here has a
top level IANA registers (`application`, `audio`, `example`, `font`,
`haptics`, `image`, `message`, `model`, `multipart`, `text`, `video`; the
registry as of 2025-03-18) or one desktop MIME databases add (`chemical`,
`inode`, `x-...`). A type name is any text with no `.`, `/` or `\`.
Otherwise the part is one bare path: Better BibTeX writes a lone
attachment unescaped, so `/home/me/Smith: A study: part 2.pdf` reaches the
loader with its colons, and the last piece of a file name normally has an
extension. The description cannot decide it, since Mendeley's is empty and
Zotero's is any title.

Two limits follow, because no exporter's output separates the cases:

- A bare path with two or more colons whose last colon precedes a name with
  no extension or folder (`/a/Smith: notes: draft`), or a folder named like
  a MIME top-level type (`/a/Show: S1: x-files/ep.pdf`), reads as a record,
  naming the middle piece.
- A described record whose type name holds a `.` (a JabRef custom type
  `custom.type`) reads as one bare path. Rejecting dotted names is what
  keeps a file name's end, such as ` part 2.pdf`, from passing as a type.
  An undescribed record (`:path:custom.type`) is still read, by its empty
  description.

The first file declared `application/pdf` or named `*.pdf` wins; otherwise
the first file.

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
first entry in file order wins a shared identifier, and a part of a volume
is never returned by ISBN), and `find_by_number` (a
tuple). `entries`, or iterating the snapshot, gives every entry in file
order, for search. `bib_path` and `root` are absolute.

### Export forms (#797)

The `.bib` usually comes from a reference manager, and each writes these
fields its own way. How each one writes them, with the evidence, is in the
reference page [Bibliography manager BibTeX exports](reference/bibliography-manager-exports.md).
[#797](https://github.com/pvliesdonk/scholar-mcp/issues/797) made the loader
read the forms Zotero's built-in exporters and Better BibTeX write, the pair
the operator guide (#795) recommends; each is described above where the
field is:

- `\$` in a `file` path ("The `file` field");
- a bare path with two or more colons ("The `file` field");
- `{ISO} 9001:2015` in `number` ("Fields kept per entry");
- a class suffix in `eprint`, and an arXiv identifier given only in an
  `arxiv.org/abs/` `url` ("Fields kept per entry");
- several ISBNs in one `isbn` field ("Fields kept per entry").

Deliberately not read, with no fix planned (see the reference page's
departures):

- KBibTeX's `localfile`, which its BibTeX mode writes; its BibLaTeX mode
  writes `file`, which is read.
- calibre's list of formats joined with `, `, and its `tags` field. A
  single format reads as the `:path:EXT` record.
- Mendeley Desktop's Windows drive form `C$\backslash$:/...`; its POSIX
  paths are read.
- BibDesk's `Bdsk-File-N` fields, plain or Base64-encoded.
- CSL-JSON, whose schema has no file field. Zotero's CSL JSON export writes
  a standalone attachment as an entry of its own, with a title and URL but
  no file path, and writes no child attachment; Better CSL JSON was not
  found to write attachments. #796 tracks reading it.

[#783](https://github.com/pvliesdonk/scholar-mcp/issues/783) makes
`fetch_paper_pdf` and `fetch_and_convert` serve the library's copy of a
paper. Its "Decisions (2026-12-04)" comment settles the behaviour below.

### Order and the two lookups

The decisions fix the order as cache, then library, then every network
source, and require a library lookup by the caller's identifier before any
Semantic Scholar resolution. The PDF cache is keyed by the S2 `paperId`, so
"cache first" needs the paper resolved, while "library before Semantic
Scholar" needs no resolution at all. `_locate_paper_pdf` composes the two:

1. One `LibraryCopies` per call takes one snapshot (`index()` through
   `asyncio.to_thread`), so every lookup in the call agrees.
2. **Pre-resolution lookup**: the caller's identifier, as a DOI and as an
   arXiv identifier. The library's own normalisers already strip every
   form the tools accept (`DOI:`/`doi:`, `https://doi.org/`, `ARXIV:`, an
   `arxiv.org` URL, a version suffix, a bare identifier), so no new
   identifier parser was written; S2's client passes identifiers through
   unnormalised, so it had none to reuse. A DataCite arXiv DOI
   (`10.48550/arXiv.<id>`) is also looked up as the arXiv identifier it
   names, through the loader's own mapping (`arxiv_id_from_doi`), so it
   finds an entry known only by its `eprint`. A Semantic Scholar ID, a
   `CorpusId:` or `PMID:` matches nothing and costs two dictionary lookups.
3. **On a usable pre-match**, the record lookup is bounded
   (`_bounded_record`): `resolve_paper`, so the 30-day paper cache still
   answers first, with Semantic Scholar asked at most once
   (`get_paper(..., retry=False)`). A record continues to step 4. A 404, a
   429 (`RateLimitedError`), any `httpx.HTTPError` (transport errors
   included), a body that is not JSON (`ValueError`, such as a proxy's HTML
   page) or the time bound ends the call with the library copy and no
   record. Without a pre-match, resolution is unchanged: retried under
   throttling, and a 404 or upstream error is returned as before.
4. **With a record**, `_ensure_paper_pdf` checks the PDF cache, then looks
   the library up by the caller's identifier, the record's
   `externalIds.DOI` and `externalIds.ArXiv` (post-resolution lookup), then
   downloads.

So a cached PDF wins over the library copy whenever the paper resolves,
from the paper cache or from Semantic Scholar; when it does not, the PDF
cache cannot be keyed and the library copy answers.

### Bounding the record lookup

The decisions say a library hit answers even when Semantic Scholar cannot be
reached, and throttling is the usual way it cannot. Asking once is not
enough on its own: until #940, `with_s2_try_once` acquired the shared
limiter like any call, and `RateLimiter.acquire` re-reads the cooldown after
every sleep with no deadline, so a call arriving during a cooldown would wait
until no caller's 429 renewed it, without bound. Since #940 a try-once
refuses instead of waiting out a cooldown, which the measures below predate
and still hold to. Under `register_s2_tool` that wait would also
be reported as throttling and turn the call into a background job. Three
measures keep the library answer prompt:

- **No request during a cooldown.** When `RateLimiter.cooling_down()` is
  true, the lookup reads the paper cache only and treats a miss as
  throttled; the call answers from the library without touching the
  limiter.
- **A time bound.** The lookup as a whole is cut off after
  `_LIBRARY_RECORD_TIMEOUT_S` (5 s), and a timeout counts as "not reached".
  This covers the limiter's spacing wait, a cooldown that starts mid-wait
  and a slow response.
- **No throttle signal.** The lookup runs in a task whose context has
  `S2_RETRY_CONTEXT` cleared, so a limiter wait inside it never signals the
  tool wrapper to defer; the bound alone limits it.

A library answer without a record therefore arrives within the bound, inline
for any client. A 404 is not cached, so every call for a library paper
Semantic Scholar does not know spends one request of the shared budget,
outside a cooldown.

A failed lookup logs `library_record_lookup_failed` at WARNING (Semantic
Scholar is degraded; it heals itself) with the reason (`throttled`,
`timeout`, `http_<status>` or the exception class), and every answer without
a record logs `pdf_from_library_without_record` at INFO, `not_found`
included. Two events, each logged once, rather than one event at two levels.

### Re-checking the document

A snapshot records `file_exists` and `is_pdf` as they were when the `.bib`
was read. Whether a copy is served is decided by checking the document again,
not by those flags: `LibraryCopies` checks it with the loader's own probe: `read_document_head` (an explicit `stat`, so a
permission error is "unreadable" rather than "missing" on Python 3.14 too)
and `is_pdf_head` (`%PDF-` in the first KiB), both factored out of
`_read_head` and `_file_state` so the two cannot drift; the PDF cache's
byte-0 check would refuse PDFs the library accepts. A document that has gone,
is no longer a PDF or cannot be read is logged once per call as
`library_copy_unusable` at WARNING (the operator has to fix the library; the
call carries on) and the lookup moves on to the next match, then to the
network sources, as if the library had no copy. A document added, or
replaced with a PDF, since the load is served at once, with no change to the
`.bib`; requiring the snapshot's `is_pdf` as well was dropped in the
whole-stack review, because it made the fetch tools refuse a document the
call-time probe finds usable. An entry that had no PDF
when the `.bib` was read and still has none is passed over without a log
line: the load reported it already. Each entry is checked at most once per call, so a
caller DOI and a record DOI naming the same entry yield one check and one
log line.

### Result shapes

The success shapes stay as they were, and a library copy adds to them:

- `fetch_paper_pdf`: `{"path", "source": "library", "citekey"}`.
- `fetch_and_convert`: the usual `metadata`, `markdown`, `pdf_path`,
  `md_path`, `pdf_source` (`"library"`), `vlm_used`, plus `citekey`.

When no Semantic Scholar record was had, `library_entry` carries the
entry's own fields (citekey, entry type, title, authors, year, DOI, arXiv
identifier, ISBN, number, URL; empty ones left out), and `fetch_and_convert`
has no `metadata`. The decisions chose the entry's fields over a minimal
record. They live under their own key rather than being dressed as an S2
record: BibTeX authors are strings, S2's are objects, and a caller reading
`metadata` should not get two shapes. A library answer is outcome 1 (a
result), so nothing about it is a `ToolError`; the `docling_not_configured`
and `conversion_failed` payloads carry `citekey` and `library_entry` too.

### Read in place, Markdown keyed by citekey and document

The returned path is the library file itself; nothing is copied into the
PDF cache. The decisions first accepted the file's stem as the Markdown
cache key; a ruling of the task review replaced that with the citekey, after
a real library turned out to hold two different documents under one file
name, so a stem key would silently serve one paper's Markdown for the other.
The maintainer accepted this departure from the decision on 2026-12-05
([#783](https://github.com/pvliesdonk/scholar-mcp/issues/783#issuecomment-7439606882)).
Citekeys are unique within the library. `markdown_stem(citekey, path)` gives
`library_<citekey made safe>_<12 hex digits of a SHA-256>`: the safe form
keeps path separators out of the name, and the prefix keeps the name apart
from the paper ids cache and network PDFs are keyed by, which are unchanged.

The digest covers the citekey as written, the document's resolved path, and
its size and `st_mtime_ns`, taken when the name is made. The citekey keeps
citekeys that differ only in unsafe characters or letter case apart (on a
case-insensitive file system too). The rest is the whole-stack review's
fix: keyed by citekey alone, a cached conversion was served for whatever
the entry named later, so a document replaced under the same citekey (a
corrected scan, the full text in place of an excerpt), or a `file` field
pointed elsewhere, kept returning the old text. Now a changed document gets a new name and is
converted again, and every tool that converts the same unchanged file
derives the same name from the entry's `file_path`, so they share one
conversion. Size and modification time are a cheap stand-in for the bytes;
hashing the file would read the whole document on every call. A copy that
keeps both (`cp -p` of an equal-sized file) would be missed, which is
accepted. The superseded conversion stays in `md/`, unused, until the
operator deletes it. A document that cannot be statted gets a name of its
own, and its conversion then fails as it would have anyway, as
`conversion_failed`. The Markdown is written only when the document is
unchanged since it was read (`_cache_markdown`'s identity check), as for any
other PDF.

## Finding an entry (#784)

[#784](https://github.com/pvliesdonk/scholar-mcp/issues/784) adds one
read-only tool, `search_library`, in `_tools_library.py`. Its "Decisions
(2026-12-04)" comment settles the behaviour below.

### Name and registration

The name follows the other searches (`search_papers`, `search_books`,
`search_standards`); its group, `group:personal-library`, gives it a
reference page of its own, because the full-text page opens by saying its
tools write to the cache and are hidden in read-only mode, which this one is
not. It reads one snapshot and at most a KiB of each document it returns, so
it cannot run long and is registered with `mcp.tool(...)(tool_boundary(fn))`.
It carries no `write` tag: a read-only server offers it. No tool here has an
icon, and neither does this one.

### Matching

1. **Citekey.** `LibraryIndex.get(query)`, which compares case-insensitively.
   A hit returns that entry alone, `matched_by: "citekey"`.
2. **Words.** Otherwise the query is split on whitespace and an entry matches
   when every word is a substring of its title, author names and year joined
   together. Both sides are case-folded and stripped of combining marks
   (NFKD), so `muller` finds `Müller`. Plain substrings, no regular
   expression and no ranking: matches keep file order, `total` counts them
   all and `limit` (default 10, clamped to 1..50, as `recommend_books`
   clamps) cuts the list. Identifiers are not searched: a DOI or arXiv
   identifier already reaches the library copy through `fetch_paper_pdf`.

Both the reload check and the match run through `asyncio.to_thread`, since a
first load parses the whole file.

### Each result

`entry_fields` (the fields layer 2 returns as `library_entry`), plus
`keywords`, `file_path` (`null` without a file), `file_exists` and `is_pdf`.
The two flags are not the snapshot's: each returned entry's document is
checked again with `document_problem`, the probe `LibraryCopies` uses before
it serves a copy (made public for this), so a document added, removed or
replaced since the `.bib` was read is reported as it is now. The probe is
shared, and since the whole-stack review so is the decision: the fetch
tools serve a copy on the probe's answer alone, so a PDF added or put in
place of a non-PDF since the load shows `is_pdf: true` here and is served
by them too. An unreachable document counts as absent, as at load. Only the
returned entries are checked, concurrently. A changed
document is not logged here: the result reports it, and nothing is served.

A non-PDF document is reported with `is_pdf: false`; the tool converts
nothing. The description names no other tool: it says only that
`file_path` is the document's absolute path on the server. The sequence
(pass the `file_path` of an entry whose `is_pdf` is true to
`convert_pdf_to_markdown`, which has no PDF check of its own and would send
any file to docling-serve; a paper with a DOI or arXiv ID goes through
`fetch_paper_pdf` or `fetch_and_convert`) is a WORKFLOWS
instructions snippet in `server.py`'s `DOMAIN-WIRING`, added only when
`SCHOLAR_MCP_LIBRARY_BIB` is set and with `requires_tools` naming those
tools. They are write-tagged, so a read-only server, the default, keeps
`search_library` and drops the snippet, and the model never reads about a
tool it does not have.

### Outcomes

| Case | Outcome | Log |
|---|---|---|
| Matches, or none | result; `entries` empty for none | the middleware's completion line |
| No library configured | `ToolError`: the server has no library, use `search_papers` | INFO: an opt-in feature left off |
| Query with no words | `ToolError`: call again with a citekey or words | INFO |
| `.bib` missing, unreadable or unparseable | `ToolError`: the library cannot be read, tell the user | ERROR |

An empty snapshot is ambiguous: an empty `.bib` and a failed load both give
one. So that a failure never reads as "no match", `LibraryIndex` carries
`load_failed`, set on each of the loader's failure paths. The refusal is
outcome 4 at ERROR: the operator named a `.bib` and the server cannot load
it, so only the operator can act, and the message tells the model to tell
the user rather than change strategy. The loader's own `library_unreadable`
line stays at WARNING, once per change of the file; the tool's ERROR is the
call that found the library unusable.

### `convert_pdf_to_markdown` keys library documents by citekey (#789)

`convert_pdf_to_markdown` cached Markdown under the PDF's file stem and
served an existing `md/<stem>.md` without checking which file produced it,
so two library documents with one file name, or a library file named like a
cached paper id, shared a conversion: the path `search_library` hands out
led straight to it. `_local_markdown_stem` now looks the given path up in
the library (`LibraryCopies.entry_at`, resolved paths compared, one
snapshot) and, for a library document, uses `markdown_stem(citekey, path)`
on the resolved path, which is the entry's `file_path`: the key
`fetch_and_convert` uses, so the two tools share one conversion of an
unchanged document, whatever spelling of the path the caller passed, and a
document replaced under the citekey is converted again. Any
other path keeps its file stem, so existing cache files stay valid. A path
that cannot be resolved is compared made absolute, as the loader keeps it.
When two entries name one document, the first in file order gives the key,
while `fetch_and_convert` uses the entry its identifier matched; the cost is
at most one extra conversion of that document.

## Records report a library copy (#355)

[#355](https://github.com/pvliesdonk/scholar-mcp/issues/355) marks the paper
and book records `get_paper`, `batch_resolve` and `get_book` return when the
library holds them. Its "Decisions (2026-12-04)" comment settles the
behaviour below.

### The marker

A matching record gains `library`: `{"citekey", "file_exists"}`, the two
things the decisions name. `is_pdf` was considered and left out: it would
read as "the fetch tools can serve this", which it does not promise, since
`LibraryCopies.find` passes over an entry whose snapshot says non-PDF
before it probes. `file_exists` means what it means in `search_library`:
both come from `document_state`, which maps `document_problem` the way
`search_library` did (an unreachable document counts as absent) and is now
shared by both. A document present but not a PDF has `file_exists: true`.
An entry that names no file is still reported, with `file_exists: false`:
the library holds the entry, not a document.

The flag is live, so it can run ahead of the fetch tools: a document added
after the `.bib` was read shows `file_exists: true` here while
`fetch_paper_pdf` still passes it over until the next load, as for
`search_library`.

A record that matches nothing is returned as the same object, so its
result is byte-for-byte what a server without a library sends; that is
tested against the same call with `Service.library` unset.

### Matching keys

- **Papers**: the record's `externalIds.DOI`, then `externalIds.ArXiv`,
  through `LibraryCopies._matches`, the lookup the fetch tools use (DOI and
  arXiv index both, a DataCite arXiv DOI mapped to its identifier). Only the
  record's own identifiers count, as the task ruling says; the caller's
  identifier is not consulted. `get_paper` always fetches `externalIds`
  (`PAPER_RECORD_FIELDS` includes the `full` preset), and so does
  `batch_resolve` with `standard` (its default) or `full`; its `compact`
  preset does not, so compact records are never marked. The tool description
  says so. OpenAlex fallback records carry `externalIds.DOI` in S2's casing
  and match too; OpenAlex gives no arXiv identifier.
- **Books**: `isbn_13`, then `isbn_10`, through `LibraryIndex.find_by_isbn`,
  which normalises both to ISBN-13, so an entry written with an ISBN-10
  matches. `batch_resolve`'s `ISBN:` entries are book records too and are
  marked the same way.

No new normaliser: every key goes through the loader's.

### Read-time only

Cached records are never written. Neither the enrichment pipeline nor
`resolve_paper` is the place: both write the record they handle to the cache
(`resolve_book_by_isbn(enrich=True)`, `_resolve_work`, the paper cache), so
a marker added there would be cached with a probe result that goes stale.
The annotation is the last step of each tool instead: `mark_record` returns
the record itself when nothing matches and a copy carrying `library`
otherwise, and `batch_resolve` replaces each matched `paper` or `book` value
with such a copy (the value may be the cache's own object; the entry around
it was built by the call). So `search_papers`, the citation-graph tools and
the other record-returning tools do not pick the marker up; only the three
tools the decisions name carry it.

### Cost

One `LibraryCopies` per call: one `index()` through `asyncio.to_thread`, so
the one-`stat` reload check (or a first parse) never blocks the loop, and one
snapshot serves a whole batch. Only matched entries are probed, each distinct
citekey once, concurrently (`LibraryCopies.holdings`), whatever their
snapshot says. Without a library the
call costs nothing: `LibraryCopies.open(None)` takes no snapshot. A `.bib`
that cannot be loaded gives an empty snapshot, so records are returned
unmarked; the loader logged why, and refusing a metadata lookup over an
optional annotation would help no one. The cost is the ambiguity
`load_failed` exists to prevent: a record without `library` reads as "not
held" while the library is in fact unreadable. `search_library` still
refuses in that state, so a caller that asks it learns the truth. Nothing new is logged: the result
reports the document's state, and nothing is served.

## Download links (#356)

[#356](https://github.com/pvliesdonk/scholar-mcp/issues/356) lets a client
on another machine fetch a PDF the server holds. Its "Decisions
(2026-12-04)" comment settles the behaviour: links on request, never on
every result; only files inside the cache's `pdfs` folder or the library
root; the identifier or citekey stays the stable pointer and a link is
minted each time it is needed. Library paths sit outside the cache, which is
why this builds on the fetch tools (#783).

### Name, gating and registration

`create_download_link(path, ttl_s=None)` in `_tools_download.py`, the name
the rest of the fleet and pvl-core's generic pair use. It is a path-2 tool
(`build_transfer_links` plus a domain tool), because pvl-core's generic
`create_download_link` takes an opaque `ref` and could not say which paths
this server accepts.

pvl-core mounts one `/transfer/{token}` route with one sink per server, so
upload and download share it: `PdfTransferSink` delegates `write` to the
existing `PdfUploadSink` and implements `read` itself. The token store
matches a link's kind on claim, so `read` only sees download handles and
`write` only upload handles; the two handle forms (a resolved path, a file
stem) never meet. `PdfUploadSink.read`, which refused every download, is
gone.

The tool is registered with the upload tool, under the same condition: an
HTTP transport with `SCHOLAR_MCP_BASE_URL` set. `wire_transfer_links` in
`_tools_download.py` holds that gate and the whole transfer wiring, and
`server.py`'s `DOMAIN-WIRING` calls it in one statement, which keeps
`make_server` under ruff's statement limit (PLR0915). It carries the `write` tag,
so read-only mode hides it with the upload tool. That follows the task's
ruling to gate it as the upload tool is gated; its annotation is still
`readOnlyHint: true`, as pvl-core's generic download tool's is, since it
changes no file. Minting checks one file, so it cannot run long and is
registered directly through `tool_boundary`, not the jobs layer.

The two tools share one `add_transfer_workflow` snippet, added by
`wire_transfer_links` after both are registered. They are shown and hidden together,
and the joint wording is shorter than two single-tool snippets: with a
library configured, two snippets pushed the generated instructions past
pvl-core's 1,536-unit budget warning. An operator who denies one of the two
through `SCHOLAR_MCP_TOOLS_DENY` loses the snippet for both.

### What is served

`served_roots(config)` returns the resolved cache `pdfs` folder and, when
`SCHOLAR_MCP_LIBRARY_BIB` is set, `PersonalLibrary(bib, root).root`, so the
library's default (the `.bib`'s folder) comes from the class that defines
it. The wiring computes the tuple once and hands the same one to the tool
and the sink, so the check at minting and the one at download cannot
disagree. Resolving the roots matters: a cache folder on a symlinked volume
would otherwise refuse every path in it.

A path is served when all of these hold:

- `Path(path).resolve()` lies inside a root (`is_relative_to`). Symlinks and
  `..` are resolved first, so neither can lead out; a symlink from one root
  into another stays allowed.
- It is a regular file with the PDF marker in its first KiB
  (`document_problem`, the library's one call-time probe). The library root
  may be a whole working tree with the `.bib` and notes beside the
  documents, so a regular file is not enough; only PDFs leave the server.

The library's own index plays no part: any PDF under the root is servable,
including one no entry names, and an entry whose `file` points outside the
root is not. Containment is the decisions' rule; matching entries would
make the tool depend on a `.bib` that loaded.

### Checked again at download

The file may change between minting and the `GET`. The sink resolves the
stored path again against the same roots, opens it once with `O_NOFOLLOW`
and `O_NONBLOCK`, checks `fstat` for a regular file on the descriptor, and
tests the PDF marker on the bytes it is about to return, so what is checked
is what is served. A path that now resolves outside the roots answers `403`
(`TransferForbiddenError`); a file that is gone, is no longer a regular
file, or is no longer a PDF answers `410` (`TransferResourceGoneError`).
A file the open or read fails on otherwise also answers `403`: `ELOOP`,
a final symbolic link swapped in after the resolve that `O_NOFOLLOW`
refuses, logs `reason=symlink` at INFO; any other `OSError` (a permission
or I/O error) logs `reason=unreadable` with the error's class at WARNING,
as the mint-time check does, since only the operator can fix it. Without
this mapping such an error reached pvl-core's generic failure path.
pvl-core releases the link on every refusal and logs only the status and
class, so the sink logs its own `pdf_download_refused reason=… path=…`
line, at INFO unless stated above.
`O_NONBLOCK` keeps a FIFO swapped in from blocking the open.

A swap of an intermediate folder between the resolve and the open is not
caught; only someone who can already write inside the served folders can
make one.

### Outcomes

| Case | Outcome |
|---|---|
| A PDF inside a root | `{url, expires_in_s, filename}` |
| Outside both roots, by `..`, a symlink or an unusable path | `ToolError` at INFO naming the path, pointing at `path` / `pdf_path` / `file_path` |
| No file there (or a folder) | `ToolError` at INFO: call the returning tool again |
| Not a PDF | `ToolError` at INFO: tell the user |
| `ttl_s` not above 0 | `ToolError` at INFO naming `ttl_s` |
| Unreadable (permissions) | WARNING log with the path, then a `ToolError` at ERROR: the operator fixes it |

The refusal for a path outside the roots does not say whether the file
exists, so the tool is no oracle for the rest of the disk.

### Memory

pvl-core's sink contract is byte-oriented: `read` holds the whole PDF in
memory and pvl-core has no download size cap. Library documents are the
largest files the server serves; no cap is added here.

## Standards (#785)

[#785](https://github.com/pvliesdonk/scholar-mcp/issues/785) lets a
standard record use the operator's copy of its text. The maintainer's
decisions comment (2026-12-04) settles the behaviour: an entry names its
standard in `number`, matched through the existing standard-identifier
normalisation, titles never parsed, an entry without `number` never
attaches; `keywords` containing `preview` marks a preview, reported as one
and never converted; a national adoption whose `number` names the
international standard attaches to the international record.

### Matching

`LibraryCopies.standard_entry(identifier)` matches a record's `identifier`
against entries' `number` fields, both through `resolve_whole_identifier`,
a stricter form of `resolve_identifier_local` added to the standards client:

1. **Whole identifiers only.** `resolve_identifier_local` runs each rule
   with `re.search` and keeps nothing outside the match, so
   `IEC 62304:2006/AMD1:2015`, `IEEE Std 1588-2008/Cor 1-2010`,
   `ISO/IEC/IEEE 60559:2011/Amd 1:2020` and `ETSI EN 303 645 V2.1.1` all
   resolve to the base identifier, and so do `see RFC 9000` and
   `NEN-EN-IEC 62443-4-1:2018`. The synced catalogue holds amendment,
   corrigendum and consolidated records under such identifiers (the Relaton
   fixtures carry `IEC 60335-2-91:1997/COR1:2000` and
   `IEC 62841-4-4:2020+AMD1:2024`), so resolving alone would serve a base
   edition's text as an amendment's. `resolve_whole_identifier` takes the
   same first-matching rule (`_first_local_match`, which
   `resolve_identifier_local` now uses too, so the two cannot disagree on
   rule order) and accepts it only when no letter or digit lies outside the
   match: whitespace and punctuation around it are allowed. When the Tier 1
   match is not whole, or there is none, it tries the deliverable forms of
   point 5 under the same condition. Within the
   match, the rule's own rewrites still apply (`rfc9000`, `IEEE Std`,
   `NIST SP 800-53r5`). Both sides must pass: a record whose identifier has
   a suffix gets no copy, and an entry whose `number` has one attaches to
   nothing. A first version compared compacted text with a substring search
   of the canonical form; a rewrite inside the identifier hid the suffix
   from it (`IEEE Std 1588-2008/Cor 1-2010` passed), which the task review
   found.
2. `LibraryIndex.find_by_number(identifier)` gives the candidates: the loader
   keys `number` by `resolve_identifier_in_text`'s canonical form, which is
   `resolve_identifier_local`'s plus the deliverable forms of point 5, so a
   number with an amendment after it shares its base identifier's bucket.
   Each candidate's
   own `number` must resolve wholly to the record's canonical form, case
   aside, so a raw text that happens to equal the key, or a suffixed number
   in the same bucket, is dropped. A journal issue number (`4`) never
   attaches. Each dropped candidate is logged as `library_number_not_whole`
   with its citekey at INFO, once per lookup: added in the whole-stack
   review, because the operator can fix the `.bib` and nothing else says
   why such an entry never attaches. Only the citekey is logged, as the
   loader logs it. An issue number never shares a standard's bucket, so it
   is not logged.
3. **Editions.** ISO, IEC, IEEE and EN identifiers keep their year, so
   `IEC 62304:2006` and `IEC 62304:2015` are different keys. An ISO or IEC
   number without a year does not resolve at all, so it never attaches.
4. **Adoptions.** Following the decisions, an adoption attaches when its
   `number` names the international standard. A `number` written with the
   national designation (`NEN-EN-IEC ...`) attaches to nothing.
5. **Deliverable types and joint bodies
   ([#812](https://github.com/pvliesdonk/scholar-mcp/issues/812)).** The
   catalogue names technical reports and specifications, PAS, International
   Standardized Profiles, guides, IEC Systems Reference Deliverables, ISO
   Technology Trends Assessments and the older ISO Recommendations with
   their type (`ISO/IEC TR 27016:2014`, `IEC TS 62443-1-1:2009`,
   `ISO/TS 11633-1:2019`, `ISO/IEC ISP 10607-1:1990`, `ISO Guide 73:2009`,
   `IEC SRD 62559-4:2020`, `ISO/TTA 1:1994`, `ISO/R 1001:1969`), and some
   joint publications with a second body (`ISO/SAE 21434:2021`, `ISO/ASTM`,
   `ISO/ASME`, `ISO/IEEE`, `ISO/CIE`, `IEC/ASTM 62885-6:2018`). The list
   follows a count of the dated identifiers in a synced catalogue
   (2026-12-05). Left out: series that name no deliverable type, each a
   handful of records (`ISO/DATA`, `IEC HANDB`, `IEC ACEE`, `IEC CA`,
   `IEC WT`), and co-publishers seen once (`ISO/OECD`, `ISO/UNDP`). No Tier 1 rule
   matched these, so the record's own identifier
   failed the whole-identifier check and no entry could attach, however its
   `number` was written: thousands of synced records were out of reach.
   `_DELIVERABLE_RE` recognises them, in both of the catalogue's spellings
   (`IEC TR` and `IEC/TR`, `ISO/TS` and `ISO TS`), and
   `_deliverable_identifier` spells the one canonical form: `ISO/` before the
   type when ISO stands alone, a space otherwise. The rule serves only
   `resolve_whole_identifier` and `resolve_identifier_in_text`, tried after
   the Tier 1 rules; `resolve_identifier_local` is unchanged, so
   `get_standard`, `resolve_standard_identifier` and citation enrichment
   still find these records through the catalogue, as they did. A type is
   part of the identifier: `ISO/IEC 27016:2014`, `ISO/IEC TR 27016:2014` and
   `ISO/IEC TS 27016:2014` are three keys. Drafts (`DIS`, `FDIS`, `PRF`,
   `CDV`) are not among the types, so they stay unmatched even when an
   identifier gives a year; most draft records in the catalogue carry none.

The whole-identifier rule narrows the maintainer's decision, which said
only "matched through the existing normalisation". It was posted on #785
as a proposal, and the maintainer accepted it on 2026-12-05
([#785](https://github.com/pvliesdonk/scholar-mcp/issues/785#issuecomment-7439607155)).
Its cost: an entry written with a
version or amendment suffix (`ETSI EN 303 645 V2.1.1` against the
unversioned ETSI record), with a national prefix, or with surrounding words
does not attach; the operator docs tell operators to write the base
international identifier.

Of several matching entries, the first non-preview entry in file order wins,
then the first preview (`min(matches, key=is_preview)`, which keeps the
first of equal keys). One entry is chosen per call, and the marker, the
`full_text_available` flag and the conversion all use it; a second
non-preview entry is not tried when the chosen one's document is unusable.

A preview is an entry with a keyword equal to `preview`, case-folded; a
keyword merely containing the word does not count.

### The marker and `full_text_available`

`get_standard` adds `library: {"citekey", "file_exists"}`, the shape paper
and book records carry, plus `"preview": true` for a preview.
`StandardHolding` holds the entry and one `document_problem` probe, so the
marker's `file_exists` (mapped as `document_state` maps it) and whether the
copy can be converted come from the same check.

`full_text_available` is set to `true` in the returned copy when the copy is
convertible: not a preview, and a readable PDF now (the test
`LibraryCopies.find` applies before it serves a copy). The snapshot's
`is_pdf` was part of the test until the whole-stack review dropped it, so
the record, `search_library` and the fetch tools agree on a document fixed
since the load. Adding only the marker was considered and rejected: the flag is what a
caller reads to decide whether asking for the text is worthwhile, and a
paywalled record says `false`, which for the operator is no longer true.
The flag is never lowered (a preview leaves the record's value as it is),
and it is a read-time change: neither the standards row nor the alias is
written with it.

### Where it is applied

In `_standard_payload`, the one point both `get_standard` paths (cache hit,
as-given row, fresh fetch) pass through after their cache writes; the dict
it marks is always a new one. `search_standards` and
`resolve_standard_identifier` are not marked, as #355 marked only the tools
its decisions named: `search_standards` caches its result list, and marking
it would add a library snapshot and a probe per result to every search.
Without a library, `LibraryCopies.open(None)` takes no snapshot and a record
nothing matches is returned byte for byte as before (tested).

### Converting the copy

With `fetch_full_text=True` and a convertible copy, `_library_full_text`
converts the library file through `_tools_pdf._paper_markdown`, the helper
`fetch_and_convert` uses, into `md/<markdown_stem(citekey, path)>.md`. The
three library paths share one conversion of an unchanged document, and
`_cache_markdown`'s identity check applies. A document replaced under the
citekey, such as a preview swapped for the bought standard with its
`preview` keyword dropped, gets a new name and is converted again; keyed by
citekey alone, the preview's cached text was returned as the standard's,
which the whole-stack review found. The copy wins over `full_text_url`, even for an open standard, and
nothing is written to the URL-keyed full-text table. A failed conversion
returns the record with `full_text_error` (the helper logs
`docling_convert_failed` with its traceback, as it does for papers).

A non-preview entry whose document was a PDF at load but is unusable now is
logged as `library_copy_unusable` (the fetch tools' event, shared through
`_log_unusable`) and the existing path runs: the cached URL text, a
download, or the record alone. Without docling the existing path runs too,
so a library copy is not converted; the record still carries the marker and
`full_text_available: true`, as an open standard's does without docling.
Paging (`page_text`) and job promotion are unchanged: the work runs inside
the same registered tool.

## Operator guide (#795)

[#795](https://github.com/pvliesdonk/scholar-mcp/issues/795) adds
`docs/use/organise-your-library.md`, a how-to on keeping the `.bib` and its
documents so that every document is found and matched. It restates no rule
from `docs/use/personal-library.md`: each rule is one sentence of what to
write in the manager, with a link to the section that holds it. Every claim
about a manager comes from the reference page
[Bibliography manager BibTeX exports](reference/bibliography-manager-exports.md);
claims it marks `[unverified]` are not made. The maintainer's decisions of
2026-12-05 shape it:

- It leads with Zotero plus Better BibTeX: "Keep updated", keys kept once set
  (Better BibTeX 8 and later), `number` written for a Standard item, tags in
  `keywords`.
- Absolute host paths, Zotero's and Better BibTeX's default, are handled in
  documentation: mount the folder read-only at the same absolute path in the
  container, one mount per folder of linked files outside Zotero's. There is
  no path-remapping setting, and the config wizard's `/data/library` mount
  breaks absolute paths, so the guide says to write this mount by hand. Better BibTeX's
  `relativeFilePaths` and Zotero's "Export Files" are the relative
  alternatives, with the root left at the `.bib`'s folder.
- `served_roots` serves only PDFs under the library root, and the root does
  not affect absolute paths, so the guide sets the root to Zotero's
  folder when the `.bib` lies outside it, so download links reach the
  documents, and says that every PDF under that folder becomes servable.
- Other managers are graded "works", "works with care", "not read", "no
  documents" (EndNote's stock style has no file field) or "unknown"
  (Mendeley Reference Manager, Citavi, Paperpile).
- CSL-JSON is not read; the page links #796.

Configuration blocks on the page are untagged: `library_bib` and
`library_root` are `Path`s, which no `data-expect` literal can equal, so a
`.config` tag could only assert an unrelated field.

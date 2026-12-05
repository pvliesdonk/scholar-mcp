---
type: Reference
title: Bibliography manager BibTeX exports
description: How common reference managers write the file, keywords, number, arXiv, DOI, URL, ISBN and citation-key fields of a .bib file, and what CSL-JSON carries.
subject_version: "Zotero translators master as of 2026-12-05 (Zotero 7.0.31 to 10.0.10); Better BibTeX a43de52 (after v9.0.77); JabRef, KBibTeX, BibDesk, calibre default branches 2026-12-05"
valid_for: "Zotero 7.0.31+ and 8.x to 10.x, Better BibTeX 9.x, JabRef 6.x development line; other managers as of December 2026"
generated:
  by: process:researching-references
  at: 2026-12-05T13:20:00+01:00
stale_after: 2027-06-05T13:20:00+01:00
verified:
  - by: process:researching-references-refute
    at: 2026-12-05T13:31:00+01:00
status: stable
sources:
  - id: zotero-translators
    title: "Zotero translators, master: BibTeX.js (2026-08-03), BibLaTeX.js (2026-04-01), arXiv.org.js, CSL JSON.js"
    resource: https://github.com/zotero/translators/tree/master
    accessed: 2026-12-05
  - id: zotero-client
    title: Zotero client, main (xpcom/translation/translate_item.js, xpcom/data/item.js)
    resource: https://github.com/zotero/zotero/tree/main/chrome/content/zotero/xpcom
    accessed: 2026-12-05
  - id: zotero-utilities
    title: Zotero utilities, itemToCSLJSON (utilities_item.js)
    resource: https://github.com/zotero/utilities/blob/master/utilities_item.js
    accessed: 2026-12-05
  - id: zotero-schema
    title: Zotero schema.json, master (schema version 45)
    resource: https://github.com/zotero/zotero-schema/blob/master/schema.json
    accessed: 2026-12-05
  - id: zotero-schema-7030
    title: Zotero schema.json bundled with Zotero 7.0.0 and 7.0.30 (v31 at 6fa0db36, v33 at adce0a84)
    resource: https://github.com/zotero/zotero-schema/blob/adce0a84/schema.json
    accessed: 2026-12-05
  - id: zotero-schema-7031
    title: Zotero schema.json bundled with Zotero 7.0.31 (v39)
    resource: https://github.com/zotero/zotero-schema/blob/d7d72cec3ccf205c038ea4f0fb63105720a85150/schema.json
    accessed: 2026-12-05
  - id: zotero-schema-citationkey
    title: zotero-schema commit 55a13120, "Add citationKey to all item types" (2025-12-19)
    resource: https://github.com/zotero/zotero-schema/commit/55a13120ba
    accessed: 2026-12-05
  - id: zotero-kb-exporting
    title: Zotero documentation, Exporting
    resource: https://www.zotero.org/support/kb/exporting
    accessed: 2026-12-05
  - id: bbt-source
    title: "Better BibTeX at a43de52: translators/bibtex, content/Preferences/preferences.yaml, site/content docs, CHANGELOG.md, fixtures"
    resource: https://github.com/retorquere/zotero-better-bibtex/tree/a43de5246abae08ede6da6bc409323f18d8f0723
    accessed: 2026-12-05
  - id: bbt-release-v8
    title: Better BibTeX release v8.0.0
    resource: https://github.com/retorquere/zotero-better-bibtex/releases/tag/v8.0.0
    accessed: 2026-12-05
  - id: jabref-source
    title: "JabRef main: FileFieldWriter, FileFieldParser, BibDatabaseContext, StandardEntryType"
    resource: https://github.com/JabRef/jabref/tree/main/jablib/src/main/java/org/jabref
    accessed: 2026-12-05
  - id: jabref-docs
    title: JabRef user documentation (File links, Library properties, Keywords, Citation key patterns)
    resource: https://github.com/JabRef/user-documentation/tree/main/en
    accessed: 2026-12-05
  - id: mendeley-export
    title: Mendeley Support Center, How can I export my library? (updated 2022-04-06)
    resource: https://www.elsevier.support/mendeley/answer/how-can-i-export-my-library
    accessed: 2026-12-05
  - id: mendeley-rm-export
    title: Mendeley Support Center, export from Mendeley Reference Manager (2019-04-08)
    resource: https://www.elsevier.support/mendeley/answer/can-i-export-my-references-from-the-mendeley-reference-manager
    accessed: 2026-12-05
  - id: mendeley-blog-2011
    title: Mendeley blog, citations with LaTeX and BibTeX (2011-10-25)
    resource: https://blog.mendeley.com/2011/10/25/howto-use-mendeley-to-create-citations-using-latex-and-bibtex/
    accessed: 2026-12-05
  - id: bibdesk-faq
    title: BibDesk FAQ (SourceForge wiki)
    resource: https://sourceforge.net/p/bibdesk/wiki/FAQ/
    accessed: 2026-12-05
  - id: bibdesk-source
    title: "BibDesk svn trunk: BDSKLinkedFile.m, BibItem.m, BibDocument.m"
    resource: https://sourceforge.net/p/bibdesk/svn/HEAD/tree/trunk/bibdesk/
    accessed: 2026-12-05
  - id: kbibtex-source
    title: "KBibTeX master: io/fileexporterbibtex.cpp, io/fileimporterbibtex.cpp, gui/element/elementwidgets.cpp"
    resource: https://github.com/KDE/kbibtex/tree/master/src
    accessed: 2026-12-05
  - id: calibre-bibtex
    title: calibre BibTeX catalog generator (library/catalogs/bibtex.py), master
    resource: https://github.com/kovidgoyal/calibre/blob/master/src/calibre/library/catalogs/bibtex.py
    accessed: 2026-12-05
  - id: endnote-style
    title: EndNote output style BibTeX Export.ens (071521), Wayback capture 2025-02-14
    resource: https://web.archive.org/web/20250214211211id_/https://endnote.com/wp-content/uploads/plugins/styles/BibTeX%20Export.ens
    accessed: 2026-12-05
  - id: citavi-export
    title: Citavi 5 manual, Exporting to BibTeX
    resource: https://www1.citavi.com/sub/manual5/en/exporting_to_bibtex.html
    accessed: 2026-12-05
  - id: paperpile-bibtex
    title: Paperpile help, Customize your BibTeX output
    resource: https://paperpile.com/h/customize-bibtex-output/
    accessed: 2026-12-05
  - id: z2csl-typemap
    title: "z2csl: Zotero to CSL type and field map (typeMap.xml, Zotero 6.0.10, 2022-07-14)"
    resource: https://aurimasv.github.io/z2csl/typeMap.xml
    accessed: 2026-12-05
  - id: csl-data-schema
    title: CSL-JSON input schema (csl-data.json), master
    resource: https://raw.githubusercontent.com/citation-style-language/schema/master/schemas/input/csl-data.json
    accessed: 2026-12-05
  - id: biblatex-manual
    title: biblatex manual v3.23 (CTAN, 2026-11-29)
    resource: https://mirrors.ctan.org/macros/latex/contrib/biblatex/doc/biblatex.pdf
    accessed: 2026-12-05
  - id: arxiv-identifier
    title: arXiv help, Understanding the arXiv identifier
    resource: https://info.arxiv.org/help/arxiv_identifier.html
    accessed: 2026-12-05
  - id: iana-top-level-media-types
    title: IANA Top-Level Media Types registry (last updated 2025-03-18)
    resource: https://www.iana.org/assignments/top-level-media-types/top-level-media-types.xhtml
    accessed: 2026-12-05
---

# Bibliography manager BibTeX exports

How each common reference manager writes the `.bib` fields the personal
library reads, and whether the file stays current by itself. Most claims come
from the exporter's own code at the cited revision; no manager was run. The
loader's behaviour was observed by loading synthetic entries shaped like each
output into `PersonalLibrary` (bibtexparser 2.1.0, Python 3.13), on
2026-12-05, twice. "Loader probe after #797" is the loader as of the commit
`fix(library): unescape a file path as its exporter escaped it, and read
every MIME type`, the last of #797's loader changes; "loader probe before
#797" is the loader as of `test(library): type-check the standards-copy
tests under the strict test settings`, the top of the #785 layer, which the
"Before #797" notes record. Commits are named by subject because a hash does
not survive the stack's restacks. Only the forms #797 changed differ
between the two: the six the issue names (a Windows path with colons in
its file name among the bare paths), `\{` and `\}` in Better BibTeX's path
list, and a described record whose type name holds a `.`, which is now read
as a bare path.

## Scope

- Covers: `file` and its relatives (`localfile`, `Bdsk-File-N`, calibre's
  `file`), `keywords`/`tags`, `number` for standards, `eprint` with
  `archiveprefix`/`eprinttype`/`primaryclass`, `doi`, `url`, `isbn`, citation
  keys, absolute and relative paths, escaping, and auto-export. CSL-JSON as an
  alternative format.
- Does not cover: RIS, EndNote XML, Citavi XML, ReadCube Papers, entry-type
  mapping beyond Standard items, title case protection except where it lands
  in `number`, and `@comment` metadata blocks (the parser sets those aside).
- Depended on by: `src/scholar_mcp/_library.py` (`_resolve_file`,
  `_file_candidates`, `_is_record`, `_unescape`, `_to_entry`'s `number`,
  `_arxiv_id`, `_arxiv_id_from_url`, `normalize_arxiv_id`, `_first_isbn`,
  `_isbn_key`, `_split_list`, `normalize_number`);
  [personal library design](../personal-library.md), sections "The `file`
  field", "Fields kept per entry", "Export forms (#797)" and "Standards
  (#785)"; the operator guide (#795).

## Summary by manager

"Works" means the loader finds the document and identifiers in the default
output. "Care" means it works under a condition named in the claims below.
"Not read" means this project does not read that output.

| Manager | `file` | identifiers and keywords |
| --- | --- | --- |
| Zotero built-in BibTeX | works, `\$` included (#797) | `keywords` works; a Standard's `number` is never written; a published paper's arXiv id is read from an `arxiv.org/abs/` `url` (#797); of several ISBNs in `isbn`, the first valid one is read (#797) |
| Zotero built-in BibLaTeX | works, `\$` included (#797) | `number = {{ISO} ...}` matches and `eprint`'s ` [class]` is dropped (#797) |
| Better BibTeX (default) | one or several bare paths work, a lone path with colons and escaped braces in a `;` list included (#797) | `eprint` + `archiveprefix`/`eprinttype` work; `keywords` works; Standard `number` written, brace handling unverified but braces are dropped either way |
| JabRef | works (care: relative paths) | `keywords` works with `,` or `;` |
| Mendeley Desktop | POSIX paths work; Windows form not read | `mendeley-tags` not read |
| Mendeley Reference Manager | unresolved whether a path is written | unverified |
| BibDesk | not read (`Bdsk-File-N`) | capitalised field names work |
| KBibTeX | BibLaTeX mode works; BibTeX mode `localfile` not read | `keywords` works |
| calibre | one format works (care); several formats not read | `tags` not read; `isbn` works |
| EndNote (stock style) | no file field written | `keywords` separator unverified |
| Citavi, Paperpile | unverified | unverified |
| CSL-JSON (any) | not read (#796) | not read |

## Claims

### `file`: Zotero built-in exporters

- Both built-in translators write one `file` field whose records are
  `title:path:mimeType`, joined by `;` with no space (BibTeX.js lines
  1539-1566). [source: zotero-translators]
  [pins: tests/test_library.py::test_zotero_form_first_pdf_wins]
- Each part gets a backslash before `\`, `:`, `;` and `$` (BibTeX.js line
  1192); BibLaTeX.js line 478 also lists `{` and `}`, but braces were
  already replaced by spaces. [source: zotero-translators]
  - The loader undoes `\:`, `\;`, `\\`, `\{` and `\}` in every path, and
    `\$` in a record only: no exporter here escapes `$` in a bare path, so
    there `C:\Users\me\$data\a.pdf` keeps its backslash. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_absolute_and_escaped_zotero_paths, tests/test_library.py::test_zotero_dollar_escape_is_undone, tests/test_library.py::test_better_bibtex_escaped_bare_paths, tests/test_library.py::test_dollar_escape_is_kept_in_a_bare_path]
- A path containing `$` is therefore written with `\$`.
  [source: zotero-translators] [pins: tests/test_library.py::test_zotero_dollar_escape_is_undone]
  - The loader unescapes it, so `docs/price\$list.pdf` names
    `docs/price$list.pdf`. [observed: loader probe after #797, synthetic entries, 2026-12-05] Before #797 it kept the
    `\$` and reported the document missing. [observed: loader probe before #797, synthetic entries, 2026-12-05]
- By default the path is `getFilePath()`, the absolute path, for stored and
  linked files alike; link-only attachments are left out.
  [source: zotero-client]
- With "Export Files" on, Zotero writes the `.bib` into a new folder, copies
  each file to `files/<attachment item id>/<name>` beside it and writes that
  relative path; a missing source file keeps its absolute path. [source: zotero-client]
  [source: zotero-translators]
- The loader resolves a relative path against `SCHOLAR_MCP_LIBRARY_ROOT`,
  which defaults to the `.bib` file's folder, so the Export Files layout works
  with the root unset. [observed: loader probe after #797, synthetic entries, 2026-12-05]
  [pins: tests/test_library.py::test_root_defaults_to_the_bib_folder]
- `file`, `url` and `doi` are exempt from LaTeX escaping, so `%`, `&`, `_`
  and `#` stay raw. [source: zotero-translators]
- A Windows path is written `C\:\\Users\\me\\a.pdf`; the loader unescapes it
  to `C:\Users\me\a.pdf`, which is not absolute on a POSIX host, so it is
  joined to the root and reported missing.
  [source: zotero-translators]
  [observed: loader probe after #797, synthetic entries, 2026-12-05]

### `file`: Better BibTeX

- Both Better BibTeX translators write one `file` field through one encoder
  (`enc_attachments` in entry.ts). [source: bbt-source]
- With the default (`jabrefFormat` 0), one attachment is written as its bare
  path, passed only through `enc_verbatim`, which removes unbalanced braces
  and escapes nothing. [source: bbt-source]
  [pins: tests/test_library.py::test_relative_file_resolves_against_root]
- Several attachments are written as bare paths with `\`, `{`, `}`, `:` and
  `;` backslash-escaped, joined by `;`. [source: bbt-source]
  - The loader undoes all five, so `docs/\{draft\} x.pdf;docs/a\:b\;c.pdf`
    names `docs/{draft} x.pdf` and `docs/a:b;c.pdf`. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_better_bibtex_escaped_bare_paths]
    Before #797 `\{` and `\}` stayed, and a file name with braces was
    reported missing. [observed: loader probe before #797, synthetic entries, 2026-12-05]
- With "Include JabRef-specific metadata" on, every attachment becomes
  `title:path:mimetype` with the same escapes, joined by `;`.
  [source: bbt-source]
- Because a single path is not escaped, a lone path with two or more colons
  has the shape of `description:path:mime`. [source: bbt-source]
  - The loader reads a part as a record only when its description is empty
    or its last piece is empty, a MIME type, or a type name with no `.`,
    `/` or `\`, so `/home/me/Zotero/storage/ABCD1234/Smith: A study: part 2.pdf`
    is one path and is found. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_bare_path_with_colons_is_one_path, tests/test_library.py::test_three_part_file_forms_name_their_middle_part]
    Before #797 any part with two or more colons was a record, and that
    path resolved to `<root>/A study`. [observed: loader probe before #797, synthetic entries, 2026-12-05]
  - A bare path with two or more colons whose last colon precedes a name
    with no extension or folder (`/home/me/Smith: notes: draft`) still
    reads as a record, naming `notes`; so does one whose last colon
    precedes a folder named like a MIME top-level type
    (`/home/me/Show: S1: x-files/ep.pdf`). No exporter's output tells the
    two apart. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_bare_path_ending_in_a_type_like_name_reads_as_a_record]
  - A MIME type counts when its top level is one IANA registers
    (`application`, `audio`, `example`, `font`, `haptics`, `image`,
    `message`, `model`, `multipart`, `text`, `video`)
    [source: iana-top-level-media-types], or `chemical`, `inode` or an
    `x-` type, which desktop MIME databases use; that use was not checked
    against a source here. [unverified]
    [pins: tests/test_library.py::test_three_part_file_forms_name_their_middle_part]
  - A described record whose type name holds a `.` (a JabRef custom type
    `custom.type`) reads as one bare path: rejecting dotted names is what
    keeps a file name's end from passing as a type. An undescribed
    `:path:custom.type` is still read as a record. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_a_dotted_type_name_is_not_a_record_type]
    Before #797 every part with two or more colons was a record, this one
    included. [observed: loader probe before #797, synthetic entries, 2026-12-05]
  - A Windows drive path, also one whose file name holds colons
    (`C:\Users\me\Smith: A study.pdf`), stays one plain path. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_windows_paths_stay_one_plain_path]
    Before #797 the second read as a record naming `\Users\me\Smith`.
    [observed: loader probe before #797, synthetic entries, 2026-12-05]
- Paths are Zotero's absolute `localPath` by default. The hidden preference
  `relativeFilePaths` (default off) writes them relative to the export
  folder, and the code also writes `../` paths for files outside it, except
  across Windows drives. [source: bbt-source]
- A `../` path resolves against the library root, so it reaches the file only
  when the root is the `.bib` file's folder.
  [observed: loader probe after #797, synthetic entries, 2026-12-05]
- No setting rewrites a path prefix; the documented route is a postscript.
  [source: bbt-source]

### `file`: other managers

- JabRef writes `description:path:type` records joined by `;`, escaping
  `;`, `:` and `\`; the type is a name such as `PDF`. [source: jabref-source]
  - A literal backslash is written `\\`, so a path with `\{` reaches the
    loader as `\\{`, which reads back as `\{`, while a raw `{` is never
    escaped. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_an_escaped_backslash_before_a_brace_keeps_the_brace]
- JabRef resolves a relative path against a user-specific directory, the
  library's `fileDirectory` in the `.bib`, then the `.bib` folder or a main
  file directory that is not stored in the `.bib`. [source: jabref-source]
  [source: jabref-docs]
  - The loader resolves `:papers/c.pdf:PDF` against its own root only, so
    it agrees with JabRef when the two directories are the same. [observed: loader probe after #797, synthetic entries, 2026-12-05]
- Mendeley Desktop wrote `file = {:<path>:pdf}`, and on Windows wrote the
  drive as `C$\backslash$:/Users/...`. [unverified] The only sample is one
  user's export in discourse.jabref.org thread 3470.
  - Zotero's escape set ("$ for Mendeley"), JabRef's FileFieldParser and
    KBibTeX's importer each special-case that form.
    [source: zotero-translators] [source: jabref-source] [source: kbibtex-source]
  - The POSIX form is read; the Windows form is not read by this project.
    [observed: loader probe after #797, synthetic entries, 2026-12-05]
- Whether Mendeley Reference Manager writes a file path is unresolved: its
  help says "does not currently include your PDFs" (2019) and "PDFs are
  referenced, but not directly exported" (2022). [source: mendeley-rm-export]
  [source: mendeley-export] [unverified] A sample export would settle it.
- BibDesk stores links in `bdsk-file-N` fields holding a Base64 binary
  property list with a macOS bookmark and a `relativePath` relative to the
  `.bib` folder; a value without that encoding is a plain relative path. [source: bibdesk-source]
  [source: bibdesk-faq]
  - These fields are not read by this project, plain or encoded.
    [observed: loader probe after #797, synthetic entries, 2026-12-05]
- KBibTeX writes a local file to `file` in BibLaTeX mode and `localfile` in
  BibTeX mode, joining several with `; `, unescaped. [source: kbibtex-source]
  - `file` joined with `; ` is read; `localfile` is not read by this
    project. [observed: loader probe after #797, synthetic entries, 2026-12-05]
- calibre's catalog writes `file = ":<format path>:<EXT>"` per format, joined
  with `, `, when `formats` is selected and `--add-files-path` is on (the
  default). [source: calibre-bibtex]
  - One format reads as the JabRef form; a `, `-joined list is read as one
    missing path, and that separator is not read by this project. [observed: loader probe after #797, synthetic entries, 2026-12-05]
  - Whether calibre's format paths are absolute was not traced. [unverified]
- EndNote's stock "BibTeX Export" style has no file, PDF or link label;
  this holds for its labels only, as the field behind each was not decoded. [source: endnote-style]
- Citavi's manual does not mention attachments in BibTeX export
  [source: citavi-export]; a forum sample shows the JabRef form. [unverified]
- Paperpile's BibTeX options name no file field [source: paperpile-bibtex];
  that it writes none is forum-only. [unverified]

### `keywords` and tags

- Zotero's built-in exporters write every tag, manual and automatic alike,
  as `keywords` joined by `, `; a tag containing a comma is not escaped.
  [source: zotero-translators]
- Better BibTeX joins tags with a bare `,`, sorted, with `#`, `%`, and by
  default commas and braces removed from each tag; automatic tags are
  included unless `automaticTags` is off.
  [source: bbt-source]
- JabRef's separator is a preference with a per-library override, and an
  existing `;` is kept, so `;` occurs; a separator can be escaped `\,`.
  [source: jabref-docs] KBibTeX writes `;`. [source: kbibtex-source]
- The loader splits `keywords` on both `,` and `;`, and a JabRef keyword
  with an escaped `\,` is split at it.
  [observed: loader probe after #797, synthetic entries, 2026-12-05]
  [pins: tests/test_library.py::test_display_fields_are_decoded, tests/test_library.py::test_jabref_escaped_comma_in_keywords_is_split]
- A Zotero tag `preview` reaches `keywords` as one whole item in both the
  built-in and the Better BibTeX output, which marks a preview here.
  [source: zotero-translators] [source: bbt-source]
  [pins: tests/test_library_standards.py::test_preview_is_a_whole_keyword]
- Mendeley Desktop wrote user tags to a separate `mendeley-tags` field.
  [unverified] JabRef forum thread 2112 is the only report. calibre writes
  `tags`, not `keywords`. [source: calibre-bibtex] Neither field is read by
  this project. [observed: loader probe after #797, synthetic entries, 2026-12-05]
- BibTeX field names are case-insensitive; the loader lower-cases keys, so
  `Keywords`, `Doi` and `Isbn` are read.
  [observed: loader probe after #797, synthetic entries, 2026-12-05]

### `number` for standards

- Zotero has a Standard item type with `number`, `organization`, `committee`,
  `ISBN`, `DOI` and others. [source: zotero-schema]
- Zotero's built-in BibTeX exporter writes `number` only from report number,
  issue, series number or patent number, so a Standard's `number` is lost;
  both built-in exporters write a Standard as `@misc`. [source: zotero-translators]
- Zotero's built-in BibLaTeX exporter writes the Standard's `number`, and its
  case-protection rule braces any word with an inner capital, giving
  `number = {{ISO} 9001:2015}`; that brace result comes from running the one
  regex, not from a Zotero export. [source: zotero-translators]
  [pins: tests/test_library.py::test_braces_in_number_are_grouping_only, tests/test_library_standards.py::test_a_number_braced_by_zotero_attaches]
  - The loader drops unescaped grouping braces from `number`, so
    `{ISO} 9001:2015` is kept as `ISO 9001:2015` and matches its standard
    like the unbraced form. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_braces_in_number_are_grouping_only, tests/test_library_standards.py::test_a_number_braced_by_zotero_attaches]
    Before #797 the braces stayed, and the number resolved to no standard.
    [observed: loader probe before #797, synthetic entries, 2026-12-05]
- Better BibTeX maps Standard to `@standard` in both translators and writes
  `number` (fixture `number = {xxxxx}`); whether it braces `ISO` in `number`
  was not established. [source: bbt-source] [unverified] A Better BibTeX
  export of a Standard numbered `ISO 9001:2015` would settle it.
- biblatex has `@standard` as a non-standard type that falls back to the
  `@misc` driver, and does not say which field holds a standard's
  designation. [source: biblatex-manual]
- JabRef has no Standard entry type. [source: jabref-source]

### arXiv identifier

- Better BibTeX writes `eprint`, plus `archiveprefix` and `primaryclass` in
  "Better BibTeX" or `eprinttype` and `eprintclass` in "Better BibLaTeX"; the
  id may carry a version suffix. [source: bbt-source]
  [pins: tests/test_library.py::test_arxiv_lookup_drops_prefix_and_version, tests/test_library.py::test_biblatex_date_and_eprinttype]
- Better BibTeX does not derive an arXiv id from `url` or from a 10.48550
  DOI. [source: bbt-source]
- biblatex defines `eprinttype`; `archiveprefix` and `primaryclass` are
  aliases "provided for arXiv compatibility". [source: biblatex-manual]
- An identifier up to March 2007 is an archive, optionally a period and a
  two-letter subject class, a slash and seven digits (`YYMM` then a number
  unique within that archive and month), so `math.GT/0309136` and
  `math/0309136` name the same paper. Some physics archives have no
  subject classes, and cond-mat and physics keep theirs in the metadata
  only. The page does not say whether the class belongs in the canonical
  form. [source: arxiv-identifier]
  - The loader keeps the class as written, lower-cased, on the index and
    the query side, so `math.GT/0309136` and `math/0309136` do not match
    each other. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_arxiv_id_is_read_from_an_arxiv_url]
    Dropping the class would make them match; it is left until a source
    says which form Semantic Scholar and others report.
- Zotero's arXiv translator sets the DOI `10.48550/arXiv.<id>` only when
  arXiv lists no publisher DOI. [source: zotero-translators]
  [pins: tests/test_library.py::test_datacite_arxiv_doi_names_the_arxiv_id]
- It always sets `url` to `http://arxiv.org/abs/<id>` and Extra to
  `arXiv:<id>` followed by the bracketed category; this covers items saved
  by that translator only. [source: zotero-translators]
- Zotero's built-in BibTeX exporter writes no `eprint`; the Extra line goes
  to `note`. [source: zotero-translators] For a published paper the arXiv id
  is then only in `url` and `note`.
  - The loader reads it from an `arxiv.org/abs/<id>` `url` (`http` or
    `https`, `www.` or not, a version, both identifier schemes), but only
    when neither `eprint` nor a 10.48550 DOI names one; a journal DOI does
    not stop it. `note` is not read. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_arxiv_id_is_read_from_an_arxiv_url, tests/test_library.py::test_eprint_and_datacite_doi_win_over_an_arxiv_url, tests/test_library.py::test_other_urls_name_no_arxiv_id]
    Before #797 such an entry had no arXiv id. [observed: loader probe before #797, synthetic entries, 2026-12-05]
- Zotero's built-in BibLaTeX exporter writes `eprinttype = {arxiv}` and
  `eprint` from the whole Extra line after `arXiv:`, so the bracketed class
  stays after the id. [source: zotero-translators]
  - The loader drops a bracketed class after the id, before the version.
    [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_eprint_class_suffix_is_dropped]
    Before #797 the id kept the lower-cased class and matched no lookup.
    [observed: loader probe before #797, synthetic entries, 2026-12-05]
- EndNote's stock style has no `eprint` label. [source: endnote-style]

### DOI, URL and ISBN

- Zotero's built-in exporters and Better BibTeX write `doi`, `url` and `isbn`
  as stored, without normalising an ISBN. [source: zotero-translators]
  [source: bbt-source]
  [pins: tests/test_library.py::test_isbn_lookup_matches_isbn10_and_isbn13]
- A Zotero ISBN field can hold several ISBNs: `itemToCSLJSON` keeps "only
  the first ISBN". [source: zotero-utilities] The separator Zotero uses
  between them, commonly a space, was not read in code. [unverified]
  - The loader keeps one ISBN per entry, the first valid one. Each `,`- or
    `;`-separated item is read whole first, spaces and hyphens removed, so
    `978 0 306 40615 7` stays one ISBN; only an item that is not then a
    valid ISBN is split on whitespace, so `9780306406157 0306406152` (one
    book's ISBN-13 and ISBN-10) gives `9780306406157`. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    Of two different books' ISBNs, only the first is indexed, so the
    second finds nothing.
    [pins: tests/test_library.py::test_isbn_field_with_several_isbns, tests/test_library.py::test_only_the_first_of_two_books_isbns_is_indexed]
    One exception to "first": an ISBN written in space-separated groups and
    followed by another book's ISBN in the same item
    (`0 306 40615 2 9781861972712`) gives the second book's, because the
    groups are not valid ISBNs on their own. [observed: loader probe after #797, synthetic entries, 2026-12-05]
    [pins: tests/test_library.py::test_isbn_field_with_several_isbns]
    Before #797 the item was never split on whitespace, so
    `9780306406157 0306406152` became one invalid key and neither ISBN
    found the entry. [observed: loader probe before #797, synthetic entries, 2026-12-05]
- "Better BibTeX" writes no `url` by default (`bibtexURL` is `off`), while
  "Better BibLaTeX" always writes it. [source: bbt-source]
- None of these fields is LaTeX-decoded by the loader.
  [pins: tests/test_library.py::test_identifier_and_url_fields_are_not_latex_decoded]

### Citation keys

- Zotero's built-in exporters recompute the key at every export: an Extra
  `Citation Key:` line, else the `citationKey` field, else `%a_%t_%y` with
  `-1`, `-2` on clashes, so a key moves with metadata or the exported set. [source: zotero-translators]
- The native `citationKey` field is version-dependent: Zotero 7.0.0 to 7.0.30
  have it only on dataset, preprint and standard; 7.0.31 and 8.0 have it on
  every type except annotation, attachment and note.
  [source: zotero-schema-7030] [source: zotero-schema-7031] [source: zotero-schema-citationkey]
- Better BibTeX 8.0 and later store keys in that native field, always pinned,
  so keys survive export and change only on refresh or a hand edit; Better
  BibTeX 9 requires Zotero 8. [source: bbt-source] [source: bbt-release-v8]
- Better BibTeX checks uniqueness case-insensitively within one library by
  default; keys from separate libraries can repeat. [source: bbt-source]
- JabRef keeps existing keys unless regenerated, appending a letter on a
  clash. [source: jabref-docs] EndNote's stock style emits `RN` plus the
  record number. [source: endnote-style]

### Paths and staying current

- Zotero and Better BibTeX write absolute host paths by default.
  [source: zotero-client] [source: bbt-source] JabRef, KBibTeX and BibDesk
  can keep paths relative to the `.bib` or a library directory.
  [source: jabref-source] [source: kbibtex-source] [source: bibdesk-source]
- The loader keeps an absolute path as written and joins only a relative
  path to the root, so an absolute host path resolves in a container only
  where the same path exists. [observed: loader probe after #797, synthetic entries, 2026-12-05]
  [pins: tests/test_library.py::test_absolute_and_escaped_zotero_paths]
- Zotero's own export is one-shot; its documentation describes no automatic
  update. [source: zotero-kb-exporting]
- Better BibTeX's "Keep updated" rewrites the file on change, after a 5 s
  delay by default, while Zotero runs. [source: bbt-source]
- JabRef, BibDesk and KBibTeX edit the `.bib` itself, so saving is the
  update. [source: jabref-docs] [source: bibdesk-source] [source: kbibtex-source]
- Mendeley Desktop's BibTeX syncing rewrote `.bib` files automatically,
  optionally one per collection. [source: mendeley-blog-2011] Mendeley
  Reference Manager exports by hand. [source: mendeley-export]

### CSL-JSON

- CSL-JSON has `DOI`, `ISBN`, `URL`, `number`, `keyword`, `citation-key` and
  type `standard`, no file, path or arXiv field, and forbids extra top-level
  keys, so a file path could only go in `custom`. [source: csl-data-schema]
- Zotero's CSL JSON export writes no attachments, no tags and only the first
  ISBN; Better CSL JSON was not found to write attachments or tags either.
  [source: zotero-translators] [source: zotero-utilities] [source: bbt-source]
- Zotero's CSL JSON export, unlike its BibTeX export, does not skip
  attachment or note items: `doExport` passes every item to
  `itemToCSLJSON`, while `BibTeX.js` skips `attachment` and `note` items.
  [source: zotero-translators] A standalone attachment, one with no parent
  item, is written as a CSL item of its own, type `document`, carrying its
  title, URL and accessed date and no file path. A child attachment is not
  written. [source: zotero-utilities] [source: z2csl-typemap]
  [unverified: read from the source and the type map, not observed in an
  export]
- Whether any other tool writes a document's file path into CSL-JSON, under
  a key outside the schema, is not established. [unverified: a sample file
  or the tool's documentation would settle it]

## Where this project departs from the subject

Decided 2026-12-05:

- The loader is fixed for Zotero and Better BibTeX forms only: `\$`, braces
  in `number`, the class suffix in `eprint`, the arXiv id from an
  `arxiv.org/abs/` URL, a bare path with two or more colons, and several
  ISBNs in one field (#797). The URL is the last source of an arXiv id,
  after `eprint` and a 10.48550 DOI, and only the first valid ISBN is
  indexed; see the [personal library design](../personal-library.md),
  section "Export forms (#797)".
- Absolute host paths are handled in documentation: mount the folder
  read-only at the same absolute path in the container; there is no
  path-remapping setting.
- The operator guide (#795) leads with Zotero plus Better BibTeX.
- CSL-JSON is not read; #796 tracks it.
- Not read by this project, with no fix planned: KBibTeX `localfile`,
  calibre's `, ` separator and `tags`, Mendeley's `$\backslash$` and
  `mendeley-tags`, and BibDesk's `Bdsk-File-N`.

## Not covered

- No manager was run; real exports from Zotero BibLaTeX, Better BibTeX
  (Standard), Mendeley Reference Manager, Citavi and Paperpile would replace
  the code-read and forum claims.
- Zotero 6 behaviour, and Better BibTeX before 8.0, were not checked.
- Whether JabRef writes new links relative or absolute, and its arXiv
  field form, were not traced.
- EndNote's keyword separator and the field behind each style label.

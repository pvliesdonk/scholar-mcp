# Personal library

Some documents never come from an open source: a standard you bought, a paywalled paper your library gave you, a vendor report. If you describe them in a BibTeX file, Scholar MCP can read that file and know each document you hold. The documents stay where you keep them; the server never copies, moves or changes them.

## Set it up

Set two variables:

| Variable                   | What it names                                                                                                                     |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `SCHOLAR_MCP_LIBRARY_BIB`  | The BibTeX file. Leave it unset and the library is off.                                                                           |
| `SCHOLAR_MCP_LIBRARY_ROOT` | The folder that relative paths in the `file` fields start from. Leave it unset when they start from the BibTeX file's own folder. |

A relative value starts from the server's working directory, as `SCHOLAR_MCP_CACHE_DIR` does.

A library kept in a repository often holds the BibTeX file one folder down and writes each path from the repository's top folder. Set the root to that top folder:

```
SCHOLAR_MCP_LIBRARY_BIB=/srv/papers/bib/library.bib
SCHOLAR_MCP_LIBRARY_ROOT=/srv/papers
```

The server does not read the file when it starts. It reads it when a tool first uses the library: `search_library` (see [Find an entry](#find-an-entry)), `fetch_paper_pdf` or `fetch_and_convert` (see [Fetch a paper you hold](#fetch-a-paper-you-hold)), `get_paper`, `batch_resolve` and `get_book` (see [See what you hold](#see-what-you-hold)), or `get_standard` (see [Standards you hold](#standards-you-hold)). After that first read, each use checks the file's modification time and reads the file again when you have changed it, so an edit needs no restart. Whether each document exists is checked at that read too, and the log says what was found (see [Check what was read](#check-what-was-read)).

Before a tool returns a document, it looks at the file once more, so a document you removed is never reported as there, and one you added or turned into a PDF since that read is reported and served without a change to the BibTeX file.

## Describe each document

[Organise your library for the server](https://pvliesdonk.github.io/scholar-mcp/unstable/use/organise-your-library/index.md) says how to keep the file from Zotero or another reference manager so that every document is found and matched. Each entry names its document in a `file` field. Two forms work:

- A plain path, relative to the root or absolute: `file = {docs/smith2020.pdf}`. Better BibTeX writes a single attachment this way, and a file name with colons in it, such as `Smith: A study: part 2.pdf`, still works. When Better BibTeX lists several attachments, separated by `;`, it puts a backslash before each `\`, `{`, `}`, `:` and `;` in a path, and the server reads them back.
- The `description:path:type` form, which Zotero's own BibTeX export, JabRef and Mendeley write: `file = {Full Text:docs/smith2020.pdf:application/pdf}` or `file = {:docs/smith2020.pdf:PDF}`. A `\:`, `\;`, `\\`, `\{`, `\}` or `\$` in the path stands for the character after the backslash. The last part is a MIME type or a type name such as `PDF`; a type name with a full stop in it, such as `custom.type`, makes the whole value read as one plain path unless the description is empty.

When a `file` field lists several files, separated by `;`, the first PDF counts.

From each entry the server keeps the citation key, entry type, title, authors, year, `doi`, the arXiv identifier (`eprint` with `archivePrefix = {arXiv}`, or else a `doi` of the form `10.48550/arXiv.2101.00001`, or else a `url` of the form `https://arxiv.org/abs/2101.00001`), `isbn`, `number`, `keywords` and `url`. Identifiers match however they are written. Case does not matter for a DOI or an arXiv identifier, nor does a `https://doi.org/` or `arXiv:` prefix, and an arXiv version suffix is ignored, as is a subject class after the identifier (`2101.00001 [cs.CR]`). An ISBN-10 matches its ISBN-13. When `isbn` lists several ISBNs, separated by commas, semicolons or spaces, the first valid one counts, and the others don't find the entry. One exception: when the first ISBN has spaces between its groups of digits and another follows it, the second one counts. Put a comma between such ISBNs.

## Find an entry

`search_library` finds entries by citation key or by words. A query that is an entry's citation key, in any letter case, returns that entry alone. Otherwise every word of the query has to appear in the entry's title, author names or year, in any letter case and with or without accents: `widget 2019` finds an entry titled "The Widget Handbook" from 2019, and `muller` finds one by Müller. Matches come in the order of the BibTeX file, ten by default and at most fifty, and `total` counts all of them.

Each result gives the entry's fields, the document's `file_path` on the server, and whether that file exists and is a PDF. Both are checked at the moment the agent asks, so a document you added or removed since the server read the BibTeX file shows as it is now. To read an entry whose `is_pdf` is true, the agent passes its `file_path` to `convert_pdf_to_markdown`, which needs `SCHOLAR_MCP_READ_ONLY=false` and [PDF conversion](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/index.md) set up. `search_library` converts nothing itself, and `convert_pdf_to_markdown` doesn't check that the file is a PDF: the server tells the agent to pass on only entries whose `is_pdf` is true. `convert_pdf_to_markdown` caches a library document's Markdown under the name `fetch_and_convert` uses, made from its citation key and the document as it is now, so two documents that share a file name keep separate conversions there too, and a document you replace is converted again.

`search_library` writes nothing, so it works on a read-only server too. Without `SCHOLAR_MCP_LIBRARY_BIB` it tells the agent the server has no library. When the BibTeX file can't be read, it tells the agent the library needs fixing rather than reporting no match.

## Fetch a paper you hold

`fetch_paper_pdf` and `fetch_and_convert` look in the library before they try any network source. Both write to the server's cache, so they're available only with `SCHOLAR_MCP_READ_ONLY=false`, and `fetch_and_convert` also needs [PDF conversion](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/index.md) set up. A paper matches an entry when its DOI or arXiv identifier is the entry's. The identifier the agent passes is tried first, in any form the tools accept: `DOI:10.1234/abc`, `10.1234/abc`, `https://doi.org/10.1234/abc`, `ARXIV:2101.00001`, a bare `2101.00001` or arXiv's own DOI, `10.48550/arXiv.2101.00001`. When that doesn't match, as with a Semantic Scholar paper ID, the server asks Semantic Scholar for the paper and tries the DOI and arXiv identifier it reports.

The order is:

1. A PDF of the paper already in the server's cache, downloaded or uploaded earlier.
1. Your copy, from the library.
1. The open-access sources: Semantic Scholar, arXiv, PubMed Central and Unpaywall.

Your copy is served in place. The result's `path` (or `pdf_path`) is the file the entry names; the server keeps no copy of it. The result says `"source": "library"` (`"pdf_source"` for `fetch_and_convert`) and gives the entry's `citekey`.

`fetch_and_convert` caches the Markdown it makes under a name made from the entry's citation key, such as `md/library_smith2020_<digest>.md` in the cache folder. Two documents that share a file name never share a conversion. The digest also covers the document's path, size and modification time, so a document you replace or edit under the same citation key is converted again instead of being served the old text. The old conversion stays in `md/` until you delete it.

A match on the identifier the agent passed works even when Semantic Scholar doesn't know the paper, is throttling requests or can't be reached. The server gives Semantic Scholar one request and a few seconds to answer it. While Semantic Scholar has asked the server to slow down, it skips that request. If no record comes back, the result describes the paper with your entry's own fields under `library_entry`: citation key, entry type, title, authors, year and identifiers. Otherwise `fetch_and_convert` returns Semantic Scholar's record under `metadata`, as it does for any paper.

The server checks the document again before it serves it. A document you deleted, or overwrote with something that isn't a PDF, since the server last read the BibTeX file is skipped: the tools carry on as if the library didn't hold the paper. The log names it:

```
library_copy_unusable citekey=smith2020 path=/srv/papers/docs/smith2020.pdf reason=missing
```

## Hand a document to another machine

The `file_path` that `search_library` returns, and the `path` of a library copy that `fetch_paper_pdf` returns, name a file on the server. For an agent on another machine, `create_download_link` turns that path into a one-time download link; see [Download a PDF the server holds](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/#download-a-pdf-the-server-holds). It serves PDFs under `SCHOLAR_MCP_LIBRARY_ROOT` (or the BibTeX file's folder when that's unset) and nothing else there: the BibTeX file and any other file beside the documents stay on the server. An entry whose `file` names a document outside that folder can't be downloaded this way.

## See what you hold

`get_paper`, `batch_resolve` and `get_book` mark each record your library holds, so the agent sees that you have a copy before it looks for one. A paper matches an entry by the DOI or arXiv identifier in its record, from Semantic Scholar or, for a DOI, arXiv ID, PMID or PMCID Semantic Scholar lacks or cannot answer at the moment, from OpenAlex, and a book by its ISBN. A chapter or a paper in proceedings doesn't match the book it appears in, even when it carries the book's ISBN; [Organise your library](https://pvliesdonk.github.io/scholar-mcp/unstable/use/organise-your-library/#an-identifier-that-ties-it-to-a-record) says which entries count as parts. The record then carries a `library` object:

```
{"citekey": "smith2020", "file_exists": true}
```

`file_exists` is checked when the agent asks, as in `search_library`. An entry that names no file, or whose document is gone, shows `file_exists: false`. A record that matches no entry comes back exactly as it would without a library, and the cached record never carries the mark. Whether the document is a PDF is for `search_library` to say: give it the citation key.

`batch_resolve` matches papers only when it returns their identifiers: its `compact` field set leaves them out, so papers resolved with it carry no mark. `search_papers` and the other tools that list papers carry none either.

## Standards you hold

A standard you bought, such as an IEC or ISO standard, shows up in `get_standard` with `full_text_available: false`, because its publisher offers no free download. Name the standard in the entry's `number` field and `get_standard` reports that you hold it:

```
@techreport{iec99001-2,
  title = {Widget Safety, Part 2},
  number = {IEC 99001-2:2019},
  file = {standards/iec99001-2.pdf}
}
```

Write the identifier the way `get_standard` reports the standard, edition year included: `IEC 99001-2:2019`, `ISO/IEC 27001:2022`, `RFC 9000`, `NIST SP 800-53 Rev. 5`. Letter case, spacing and BibTeX's grouping braces don't matter, so `{ISO} 9001:2015`, as Zotero's BibLaTeX export writes it, reads as `ISO 9001:2015`. The usual variants of an identifier match too: `rfc9000` matches `RFC 9000`, and `IEC/ISO 27001:2022` matches `ISO/IEC 27001:2022`. A technical report, technical specification, PAS, profile (`ISP`), guide or other deliverable keeps its type, and a joint publication its second body, as in `ISO/IEC TR 99020:2014`, `ISO/TS 99022-1:2019`, `IEC SRD 99028-4:2020` or `ISO/SAE 99023:2021`; the catalogue's other spelling of a type, such as `IEC/TR` for `IEC TR`, matches too. The title is never read, and an entry without `number` never attaches to a standard. The `number` has to be the identifier and nothing else; brackets or a full stop around it don't matter. A `number` that isn't a standard identifier, such as a journal's issue number, is ignored here, and so is one with other words or designations before or after the identifier, such as `see RFC 9000` or `NEN-EN-IEC 99001-2:2019`. When `get_standard` looks up a standard, the log names each entry it ignored for such additions, so you can correct its `number`:

```
library_number_not_whole citekey=sprocket2015
```

The edition counts:

- An ISO or IEC number without its year, such as `ISO 9001`, attaches to nothing. Add the year of the edition you hold.
- A copy of one edition never attaches to another: `IEC 99004:2006` and `IEC 99004:2015` are different records.
- A number with an amendment, corrigendum or version after it, such as `IEC 99004:2006+AMD1:2015`, `IEEE Std 1588-2008/Cor 1-2010` or `ETSI EN 303 645 V2.1.1`, attaches to nothing, and a standard whose own identifier carries such a suffix gets no copy from the library. A base edition's copy is never offered as an amendment's text. To attach a copy to the base record, write the base identifier, `IEC 99004:2006` or `ETSI EN 303 645`.
- A national adoption whose text is the international standard's attaches to the international record when `number` names the international standard. Keep the adoption's own designation in the entry's `note`:

```
@techreport{adoption99001-2,
  title = {Widget Safety, Part 2},
  number = {IEC 99001-2:2019},
  note = {National adoption of IEC 99001-2:2019, identical text.},
  file = {standards/national-99001-2.pdf}
}
```

The record then carries a `library` object, as a paper does:

```
{"citekey": "iec99001-2", "file_exists": true}
```

and `full_text_available` is `true` when the document is a PDF the server can read. The cached record never carries either. With `fetch_full_text=true`, and [PDF conversion](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/index.md) set up, `get_standard` converts your copy rather than downloading anything, even when the publisher offers a download. The Markdown is cached under the name `convert_pdf_to_markdown` and `fetch_and_convert` use, made from the entry's citation key and the document as it is now, so an unchanged document is converted once across the three tools. When you put the bought standard in place of a preview and drop the `preview` keyword, under the same citation key, the new document is converted rather than served the preview's text. If the document has gone or is no longer a PDF, the log says `library_copy_unusable` and `get_standard` carries on as if you held no copy. A conversion that fails returns the record with the reason in `full_text_error`.

### Previews

A preview, such as the first pages a publisher gives away, is not the standard's text. Mark its entry with the keyword `preview`:

```
@techreport{iec99002-preview,
  title = {Gadget Interfaces},
  number = {IEC 99002:2020},
  keywords = {preview},
  file = {standards/iec99002-preview.pdf}
}
```

`preview` has to be one whole keyword, in any letter case; a keyword such as `previews of things` doesn't count. The record then says `"preview": true` in its `library` object, keeps `full_text_available` as the publisher has it, and `fetch_full_text=true` never converts the preview.

When several entries name one standard, the first entry in the BibTeX file that isn't a preview is the one reported and converted; a preview is reported only when every matching entry is one. `search_standards` and `resolve_standard_identifier` don't mark records; ask `get_standard`.

## Check what was read

Each time the server reads the file, its log says what it found. One line per document the file names that is missing:

```
library_file_missing citekey=doe2021 path=/srv/papers/docs/doe2021.pdf
```

A document the server's user cannot reach, because its folder or the file itself is closed to that user, gets a line of its own. The rest of the library still loads:

```
library_file_unreadable citekey=roe2022 path=/srv/papers/private/roe2022.pdf error=PermissionError
```

Then one summary:

```
library_loaded bib=/srv/papers/bib/library.bib entries=212 files_missing=1 files_not_pdf=0 entries_without_file=0 blocks_failed=0 duplicate_citekeys=0 duplicate_fields=0
```

- `files_missing` counts both kinds above: documents that are absent and documents the server cannot reach.
- `files_not_pdf` counts documents the server could read that carry no PDF marker (`%PDF-`) in their first KiB.
- `blocks_failed` counts entries the parser could not read; a warning before the summary gives the line each one starts on.
- `duplicate_citekeys` counts entries that reuse an earlier citation key. The first entry keeps the key; the later one is skipped.
- `duplicate_fields` counts entries that give a field twice. They are kept with the first value of the field, as BibTeX keeps them.

If the file is missing or cannot be read, the library is empty, the log says `library_unreadable` (or `library_unparseable` when the file was read but could not be parsed), and the rest of the server works as before. Fix the file and the next use reads it.

## Give a container read-only access

A container sees only what you mount into it. Mount the library's folder read-only, so nothing in the container can change your documents, and point the variables at the path inside the container. [Docker](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/docker/#a-personal-library) shows the mount, and the config wizard writes it when you give it the library folder as the library root.

## Keep a personal licence personal

A document licensed to you alone, such as a standard bought for one reader, belongs on a server only you use. Every caller of a server works with the same library, so on a server several people share, your copy is theirs too. Where download links are on, it also reaches whoever a caller hands a link to. The [security model](https://pvliesdonk.github.io/scholar-mcp/unstable/security-model/index.md) says who can reach the server.

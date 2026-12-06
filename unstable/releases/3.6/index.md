# 3.6

Scholar MCP can use the documents you obtained yourself. Point it at a BibTeX file that names each document's file: the paper fetch tools then serve your copy before trying the network, `get_standard` reads your licensed copy of a standard, paper and book records say when you hold the item, and a new `search_library` tool finds an entry by citekey or by words. A new guide explains how to keep that file, with Zotero and Better BibTeX as the recommended setup. A second new tool, `create_download_link`, hands a PDF the server holds to a client on another machine through a one-time link. PDF conversion now works with a docling-serve that requires an API key. The book tools say when Open Library did not answer, and `search_papers` says when a query may have been too long to match. See Upgrading.

## Upgrading

No step is needed. The personal library stays off until you set `SCHOLAR_MCP_LIBRARY_BIB`, and without it every tool behaves as before. Four cases call for a look:

- If your server offered `create_upload_link` (HTTP, `SCHOLAR_MCP_BASE_URL` set, `SCHOLAR_MCP_READ_ONLY=false`), it now also offers `create_download_link`, with no new setting. See Security posture below.
- If you pull a release-candidate tag (`vX.Y.Z-rc.N`) or an `edge` image by digest from the GitHub container registry: a weekly cleanup now deletes the release-candidate tags of the newest stable version and older, and the untagged images built before that release. Pin a stable tag or its digest instead ([Superseded images](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/docker/#superseded-images)).
- If you install from a source checkout with `uv sync` on Python 3.11.0 to 3.11.4: the lock now covers Python 3.11.5 and later only, so `uv sync` refuses those patch releases. pip installs from PyPI and the Docker image are unaffected ([#799](https://github.com/pvliesdonk/scholar-mcp/pull/799)).
- If you run a proxy that adds an `X-Api-Key` header in front of a docling-serve that requires a key, you can set `SCHOLAR_MCP_DOCLING_API_KEY` instead and remove the proxy ([#811](https://github.com/pvliesdonk/scholar-mcp/pull/811)).

**Clients:** nothing beyond reconnecting. The new tools are `search_library` and `create_download_link`. With a library configured, the paper fetch tools add `source: "library"` and a `citekey` to a result served from it, and `get_paper`, `batch_resolve`, `get_book` and `get_standard` add a `library` object to a record you hold. When Open Library does not answer, `get_book`, `search_books`, `recommend_books` and each `ISBN:` entry of `batch_resolve` return `{"error": "upstream_error", "retryable": true}`, and `search_papers` may add a `hint` to a result.

**State:** the cache keeps everything. Library documents are read where they lie and never copied into the cache; the Markdown converted from them is cached like any other conversion. A `search_books` result that an earlier release cached as empty because Open Library answered with a server error is still served until it expires, at most 7 days after it was cached.

**Security posture:** four changes.

- The `/transfer/{token}` route sits outside authentication and used to accept uploads only. It can now also serve a PDF out: `create_download_link` mints a one-time link for a PDF under the cache's `pdfs` folder or the library root, and whoever holds the link can fetch that file until it is used or expires (one hour by default, at most 24). This reaches the cache's PDFs with no library configured ([transfer links](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/transfer-links/index.md)).
- With a library configured, `search_library` returns entries and the paths of their files on the server to any caller, on a read-only server too. The BibTeX file decides which files the fetch and convert tools read, and an entry may name a file outside the library root; a download link serves only files under it ([security model](https://pvliesdonk.github.io/scholar-mcp/unstable/security-model/index.md)).
- An unexpected exception in a resource or prompt now reaches the client as a generic error, without the exception's text; the server log keeps the traceback ([fastmcp-server-template#646](https://github.com/pvliesdonk/fastmcp-server-template/issues/646)). The [configuration generator](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration-generator/index.md) now mounts the bearer-tokens file read-only ([fastmcp-server-template#909](https://github.com/pvliesdonk/fastmcp-server-template/pull/909)).
- `SCHOLAR_MCP_DOCLING_API_KEY` is a new secret. When set, it is sent only to docling-serve, and the startup log line reports `api_key=set` or `api_key=unset`, never the value ([security model](https://pvliesdonk.github.io/scholar-mcp/unstable/security-model/index.md)).

## Your own documents as one more source

Standards bought under licence, papers behind a paywall, vendor reports: an operator who obtained such documents by hand and listed them in a BibTeX file "has no way to tell Scholar MCP that those copies exist" ([#354](https://github.com/pvliesdonk/scholar-mcp/issues/354)). Scholar MCP now reads that file and treats the documents it names as one more cache tier ([#786](https://github.com/pvliesdonk/scholar-mcp/pull/786)). The files stay where they are; the server never copies or changes them. In the words of the epic: "Downloaded by hand once, available from then on." ([#353](https://github.com/pvliesdonk/scholar-mcp/issues/353))

To turn it on, set two variables:

- `SCHOLAR_MCP_LIBRARY_BIB`: the path of the BibTeX file. Unset, the library is off.
- `SCHOLAR_MCP_LIBRARY_ROOT`: the folder that relative `file` paths start from. Unset, it is the BibTeX file's own folder.

The server reads the file when a tool first needs it and reads it again whenever its modification time changes, so an edited library needs no restart. In a container, mount the folder read-only:

```
services:
  scholar-mcp:
    volumes:
      - /srv/papers:/data/library:ro
    environment:
      SCHOLAR_MCP_LIBRARY_BIB: "/data/library/bib/library.bib"
      SCHOLAR_MCP_LIBRARY_ROOT: "/data/library"
```

The setup, and the `library_loaded` log line that reports what was read, are in [Personal library](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/index.md).

In this release the library matches on identifiers, not on titles. Matching a paper entry that has no DOI or arXiv identifier is tracked in [#814](https://github.com/pvliesdonk/scholar-mcp/issues/814). Each tool uses the library this way:

- `fetch_paper_pdf` and `fetch_and_convert` look in the PDF cache, then the library, then the network. They match the identifier you pass before asking Semantic Scholar, because before this release "a DOI that Semantic Scholar does not know returns `not_found` and a throttled lookup fails, even when the library holds the file" ([#783](https://github.com/pvliesdonk/scholar-mcp/issues/783)). A result served from the library says `source: "library"` and names the entry's citekey ([#787](https://github.com/pvliesdonk/scholar-mcp/pull/787)).
- `search_library` is new. It finds an entry by its exact citekey or by words from the entry, and returns it with its file's path, saying whether the file exists and is a PDF. To read the document, pass the path to `convert_pdf_to_markdown` ([#790](https://github.com/pvliesdonk/scholar-mcp/pull/790)). This is also the way to the text of a book you hold.
- `get_paper`, `batch_resolve` and `get_book` add `library: {"citekey": ..., "file_exists": ...}` to a record you hold, so an agent no longer learns it "only by trying to fetch it" ([#355](https://github.com/pvliesdonk/scholar-mcp/issues/355), [#791](https://github.com/pvliesdonk/scholar-mcp/pull/791)). Papers that `batch_resolve` returns with its `compact` field set carry no mark, as that set leaves the identifiers out. An entry for part of a volume, a chapter or a proceedings paper (an entry type such as `@inbook`, `@incollection` or `@inproceedings`, or any entry with a `booktitle`), never marks the volume, even when it carries the volume's ISBN: holding one chapter is not holding the book ([#817](https://github.com/pvliesdonk/scholar-mcp/issues/817), [#830](https://github.com/pvliesdonk/scholar-mcp/pull/830)).
- `get_standard` used to report a standard "with `full_text_available: false` and no full text, because the text is paywalled, even when the operator holds a licensed copy" ([#785](https://github.com/pvliesdonk/scholar-mcp/issues/785)). An entry whose `number` field holds the standard's whole identifier, year included (`ISO 9001:2015`), now attaches to the record: `full_text_available` is true, and `fetch_full_text=true` converts your copy instead of downloading ([#794](https://github.com/pvliesdonk/scholar-mcp/pull/794)). This covers technical reports, specifications, PAS and guides (`ISO/IEC TR 27016:2014`, `IEC TS 62443-1-1:2009`) and publications joint with another body (`ISO/SAE 21434:2021`), in either of the catalogue's spellings (`IEC TR` or `IEC/TR`) ([#813](https://github.com/pvliesdonk/scholar-mcp/pull/813)). The number must match the record's identifier in full, so a copy of a base edition never stands in for the text of an amendment. File a national adoption under the international number. Mark a preview with `keywords = {preview}`: it is reported with `library.preview: true` and never converted as the standard's text.

The server reads the BibTeX that reference managers write: Zotero's and JabRef's `description:path:type` file records, Better BibTeX's plain paths, several files to an entry (the first PDF counts), braces in a standard's number, arXiv identifiers given as `eprint`, as an arXiv DOI or as an `arxiv.org/abs/` URL, and a field listing several ISBNs ([#801](https://github.com/pvliesdonk/scholar-mcp/pull/801)). It reads BibTeX only; reading CSL-JSON is tracked in [#796](https://github.com/pvliesdonk/scholar-mcp/issues/796). [Organise your library](https://pvliesdonk.github.io/scholar-mcp/unstable/use/organise-your-library/index.md) says what each entry needs and recommends Zotero with Better BibTeX, including the setup in a container. Its table says what other reference managers write ([#802](https://github.com/pvliesdonk/scholar-mcp/pull/802)).

## Download links for PDFs the server holds

The PDF tools return a path on the server's own disk. "A client on another machine, which is the usual case for a server reached over HTTP, cannot open that path." ([#356](https://github.com/pvliesdonk/scholar-mcp/issues/356))

`create_download_link` takes a path that a PDF tool returned (`path` from `fetch_paper_pdf`; `pdf_path` from `fetch_and_convert`, `fetch_pdf_by_url` or `create_upload_link`; `file_path` from `search_library`) and returns a one-time URL with its expiry. One GET of that URL fetches the PDF, and the file never passes through the conversation ([#793](https://github.com/pvliesdonk/scholar-mcp/pull/793)). The tool serves PDFs under the cache's `pdfs` folder and under the library root, and refuses any other path, including one that leaves those folders through `..` or a symbolic link. It checks the file again when the link is fetched.

The tool appears on any server that offers upload links, under the same conditions. A link lives for `SCHOLAR_MCP_TRANSFER_TTL_DEFAULT_S` (3600 seconds) unless the caller asks for less, and never longer than `SCHOLAR_MCP_TRANSFER_TTL_MAX_S` (86400 seconds). [Transfer links](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/transfer-links/index.md) covers the route and its answers, and [PDF conversion](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/#download-a-pdf-the-server-holds) the tool.

## PDF conversion with a docling-serve that requires a key

A docling-serve started with `DOCLING_SERVE_API_KEY` rejects any request without an `X-Api-Key` header. Scholar MCP had no setting for that key, so reaching such an instance took a proxy that added the header. The contributor who asked for this runs one shared with other clients: "Turning the key off on docling-serve isn't an option for me because other clients share it." ([#809](https://github.com/pvliesdonk/scholar-mcp/issues/809), reported and implemented by [@salmonumbrella](https://github.com/salmonumbrella) in [#811](https://github.com/pvliesdonk/scholar-mcp/pull/811))

Set `SCHOLAR_MCP_DOCLING_API_KEY` to the same value as the instance's `DOCLING_SERVE_API_KEY`. Scholar MCP sends it as `X-Api-Key` on every request to docling-serve. Unset, no header is sent, as before. The `docling_configured` line at startup reports `api_key=set` or `api_key=unset`. See [PDF conversion](https://pvliesdonk.github.io/scholar-mcp/unstable/use/pdf-conversion/index.md).

## Answers that say what went wrong

In each of these cases a tool misled a model about what had happened or where to look. The tools now say it, so the model retries, rephrases or searches in the right place instead of giving up.

- **Open Library not answering.** When Open Library could not be reached, `get_book` "failed with the generic server-fault message" ([#815](https://github.com/pvliesdonk/scholar-mcp/issues/815)). When it answered with a server error, `get_book` and `batch_resolve` reported `not_found`, `recommend_books` returned an empty list, and `search_books` cached the empty list ([#835](https://github.com/pvliesdonk/scholar-mcp/issues/835)). In all of these cases the book tools now return `{"error": "upstream_error", "source": "openlibrary", "retryable": true}` and cache nothing. A 429 is treated the same way. A book Open Library does not hold is still reported as `not_found` or an empty result ([#836](https://github.com/pvliesdonk/scholar-mcp/pull/836), [#839](https://github.com/pvliesdonk/scholar-mcp/pull/839)).
- **Long `search_papers` queries.** A natural-language question returned `{"total": 0}` "while four of its keywords return thousands of papers" ([#822](https://github.com/pvliesdonk/scholar-mcp/issues/822)). The `query` parameter now asks for a few distinctive keywords ([#833](https://github.com/pvliesdonk/scholar-mcp/pull/833)). When a query of six or more words matches fewer than ten papers, the result adds a `hint` to retry with 3 to 5 keywords ([#840](https://github.com/pvliesdonk/scholar-mcp/pull/840)). A paper's full title can match that paper alone, so a correct title search may carry the hint too.
- **arXiv DOIs.** `get_paper` given an arXiv DOI (`10.48550/arXiv.<id>`) "returns `not_found` whenever Semantic Scholar's record does not happen to hold that DOI" ([#816](https://github.com/pvliesdonk/scholar-mcp/issues/816)). The S2 tools now look such a DOI up by its arXiv identifier: `get_paper`, `get_citations`, `get_references` and `batch_resolve` ([#834](https://github.com/pvliesdonk/scholar-mcp/pull/834)).
- **Standards bodies.** `search_standards`' description named NIST, IETF, W3C and ETSI, so "a model reading the description has no reason to search for an ISO or IEC standard there" ([#821](https://github.com/pvliesdonk/scholar-mcp/issues/821)). It now names every body it searches, ISO, IEC, IEEE, Common Criteria and CEN/CENELEC included, and says that those come from the server's local catalogue ([#829](https://github.com/pvliesdonk/scholar-mcp/pull/829)).

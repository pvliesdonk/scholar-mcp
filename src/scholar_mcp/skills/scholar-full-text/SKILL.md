---
name: scholar-full-text
description: Use when a paper has to be read in full rather than judged by its abstract; covers which fetch tool to use, reading paged Markdown to the end, library copies, checking that a copy is the right work, and what to do when no copy can be fetched.
metadata:
  requires-tools: fetch_paper_pdf fetch_and_convert fetch_pdf_by_url convert_pdf_to_markdown search_library
---

# Reading papers in full

A hit that may contradict or narrow a claim is read in full. A title, an
abstract, a search snippet or a tool's summary is not a read, and a claim
that rests on one is not checked.

Three rules first, because each fetch can end without a document:

- **Unfinished is not empty.** Downloads and conversions usually come back as
  a job handle. Poll it to `completed`; a job you stopped polling has no
  document, and the paper has not been read.
- **A failure is not "no copy exists".** A fetch that ends in `no_oa_pdf`,
  `download_failed` or `not_pdf` lists the sources it tried under
  `attempts` (none for `no_oa_pdf`, which found no source to try). Record
  the paper as a copy to request, not as unavailable.
- **One shared budget.** fetch_paper_pdf and fetch_and_convert resolve the
  paper through Semantic Scholar, on the budget every client of this server
  shares. Fetch papers one after another, not in a parallel burst.

## Choose the tool

- **A known paper, to read:** fetch_and_convert with its identifier. It
  looks in this server's cache and the operator's library first, then the
  open-access sources, and returns the Markdown.
- **A known paper, file only:** fetch_paper_pdf, when you need the PDF's
  path rather than its text.
- **A PDF link you found yourself** (an author's page, a repository, a
  preprint server): fetch_pdf_by_url. Give each paper its own `filename`:
  the download is cached by that name, so reusing one returns the earlier
  file.
- **A PDF already on the server**, such as an entry of the operator's
  library: convert_pdf_to_markdown with its absolute path. Find a library
  entry with search_library and pass its `file_path` when its `is_pdf` is
  true.

A paper the library holds is served from the operator's file, reported as
source `library` with its `citekey`. When Semantic Scholar has no record of
the paper, `library_entry` describes it in place of the metadata.

## Read to the end

Markdown comes in pages. While a result carries `next_offset`, call the same
tool again with that value as `text_offset`; the conversion is cached, so
later pages are cheap. Read every page of the parts that bear on the claim
before you summarise the paper, and say which parts you read if you stopped
early.

Retry with `use_vlm=true` only when formulas come out garbled or figure
descriptions are missing; the standard conversion is kept alongside. A
`vlm_skip_reason` means the standard conversion was used.

## Check the copy

- Compare the first page's title and authors with the work you meant to
  read. An open-access source, a guessed URL or a mislabelled file can
  serve another paper.
- Check which version you hold. A preprint may differ from the version of
  record, and a later version may correct a figure.
- Name the source of the copy (`pdf_source` or `source`) when you cite what
  it says.
- When a passage you expect is missing from a conversion, read the
  conversion where it should be before concluding that the source lacks
  it. Record "not in the conversion" only where the text there is broken,
  cut off or missing a table; where it reads intact, the source does not
  hold the passage.

## When no copy can be fetched

List the paper under "copies to request", with its identifier and the
sources tried, separately from searches not run. Someone can usually supply
it: ask the user for a copy, or for a link the server can fetch. When a
result carries `access_links`, those are routes the user can open with their
own access. Do not drop the paper from the analysis because its text was out
of reach, and do not skip requesting it because it is not yet cited.

# Automatic enrichment

Paper and book results are filled in from more sources than the one that answered the call. Enrichment runs in two phases:

- **Phase 0** (primary): OpenAlex (open-access status, affiliations, funders, concepts) and CrossRef (publisher, page ranges, container titles).
- **Phase 1** (secondary): from Open Library (book metadata for papers with an ISBN), Google Books (preview links, excerpts, snippets) and the CrossRef chapter mapping (`chapter_info` for book chapters).

## Books cited as papers

When `get_paper`, `get_citations`, `get_references` or `get_citation_graph` returns a paper whose `externalIds.ISBN` is present and not empty, Open Library metadata is fetched and attached to the record as `book_metadata`:

| Field                 | Description                                                    |
| --------------------- | -------------------------------------------------------------- |
| `publisher`           | Publisher name                                                 |
| `edition`             | Edition string (such as `"2nd ed."`)                           |
| `isbn_13`             | ISBN-13                                                        |
| `cover_url`           | Cover image URL (from Open Library covers)                     |
| `openlibrary_work_id` | Open Library work ID (such as `OL17953442W`)                   |
| `description`         | Work description, if available                                 |
| `subjects`            | List of subject strings                                        |
| `page_count`          | Page count, if known                                           |
| `authors`             | List of author names, resolved from Open Library work metadata |

## Book chapters

When a paper's DOI names a book chapter in CrossRef, the paper result gets a `chapter_info` dict with `citation_source: "crossref"`. scholar-mcp also fetches the book the chapter belongs to, because CrossRef keeps a book's editors on the book's record rather than the chapter's. Each field is left out when CrossRef doesn't have it:

| Field                                        | Description                                                           |
| -------------------------------------------- | --------------------------------------------------------------------- |
| `chapter_title`                              | Title of the chapter                                                  |
| `parent_title`                               | Title of the book, with its subtitle; never the series title          |
| `parent_doi`                                 | DOI of the book                                                       |
| `editors`                                    | Editor names, from the chapter or else from the book                  |
| `pages`                                      | Page range as CrossRef gives it, such as `"15-32"` or `"xiii-xiii"`   |
| `page_start`, `page_end`                     | First and last page, only when both are plain numbers                 |
| `publisher`, `publisher_location`, `edition` | Publisher name, place and edition number                              |
| `isbn`                                       | The print ISBN when CrossRef marks one, otherwise the electronic ISBN |

CrossRef has no chapter number, so `chapter_info` from CrossRef never has one. A chapter that doesn't link to its book is described from its own record alone. If the book lookup fails, the chapter is still described, without the book's editors. Book records are cached like any CrossRef lookup, so a later lookup of a chapter from the same book reads the book from the cache.

`batch_resolve` can also attach a `chapter_info` with `citation_source: "parsed"` to an entry, read from the identifier string itself. That one sits beside `paper`, not inside it.

## Other sources

CrossRef adds publisher metadata, page ranges and container titles to a paper result that has a DOI. CrossRef lookups run one at a time, at most five a second, the limits CrossRef's public service sets, so a batch with many DOIs takes longer than it would without them. When CrossRef still answers that it is busy, that result goes without its CrossRef fields and the log shows `crossref_rate_limited` at WARNING; a DOI CrossRef doesn't know logs `crossref_not_found` at DEBUG instead. Google Books adds `google_books_url` and `snippet` to a book record that has an ISBN.

## An OpenAlex API key

OpenAlex answers without a key, at 10 requests a second and a small daily budget. A free key raises both: 30 requests a second and a budget ten times larger. The lookups scholar-mcp makes fetch one work by its DOI, PMID, PMCID or OpenAlex ID. OpenAlex documents a single-work lookup as free, and a DOI lookup cost nothing with a key or without one. OpenAlex bills its own arXiv lookup, so an arXiv ID is looked up by the DOI arXiv registers for it instead.

To use a key:

1. Create an account at [openalex.org/signup](https://openalex.org/signup).
1. Copy the key from [openalex.org/settings/api-key](https://openalex.org/settings/api-key).
1. Click the activation link OpenAlex emails you. Until then OpenAlex refuses every request made with the key.
1. Set `SCHOLAR_MCP_OPENALEX_API_KEY` to the key and restart the server.

scholar-mcp sends the key to OpenAlex only, in an `Authorization` header, so it never appears in a URL or a request log.

## When a source doesn't answer

Enrichment is best effort. If a source is unreachable or has no data, the record comes back without that layer. At most 10 enrichment requests run at once in each phase.

An OpenAlex refusal is never reported as a missing DOI. When OpenAlex throttles a lookup, `enrich_paper` and the OpenAlex lookups in `batch_resolve` answer `rate_limited` with `retryable: true`. When it rejects the key, they answer `openalex_unavailable` with `retryable: false`, and the server logs `openalex_key_rejected` at ERROR for the operator. The usual cause is a key that is not yet activated, or one that was revoked.

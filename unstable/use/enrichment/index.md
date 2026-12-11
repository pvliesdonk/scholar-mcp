# Automatic enrichment

Paper and book results are filled in from more sources than the one that answered the call. Enrichment runs in two phases:

- **Phase 0** (primary): OpenAlex (open-access status, affiliations, funders, concepts) and CrossRef (publisher, page ranges, container titles).
- **Phase 1** (secondary): from Open Library (book metadata for papers with an ISBN), Google Books (preview links, excerpts, snippets) and the CrossRef chapter mapping (`chapter_info` for book chapters).

## Semantic Scholar fields on an OpenAlex record

A paper OpenAlex served, marked `source: "openalex"`, lacks three fields only Semantic Scholar has: `paperId`, `tldr` and `fieldsOfStudy`. When the call did not already ask Semantic Scholar for that paper, scholar-mcp asks it once, by DOI, and fills in those of the requested fields the record leaves empty. One request covers every such paper in a `get_paper`, `batch_resolve` or `generate_citations` call. It waits at most five seconds and never retries, and it is skipped while Semantic Scholar is throttled or failing, so the fields stay null then and the record is returned without delay. Semantic Scholar's answer is kept for 30 days, and its answer that it does not know a DOI for 7, so a repeated lookup of the same paper fills the fields without asking again, even while Semantic Scholar is throttled. The same request names the cached PDF of a paper `fetch_paper_pdf`, `fetch_and_convert` or `create_upload_link` looks up. Leaving `s2` out of `SCHOLAR_MCP_ROUTES` does not stop this request: it depends only on whether the call already asked Semantic Scholar for that paper.

## Choosing which source answers

OpenAlex answers a paper lookup first, and Semantic Scholar answers what it cannot, such as a Semantic Scholar paper ID or a paper OpenAlex lacks. Looking up one paper by identifier costs OpenAlex nothing, with a key or without one; a batch of DOIs costs one credit for each hundred. The one exception is a deployment with a Semantic Scholar key and no OpenAlex key, where Semantic Scholar goes first. A paper Semantic Scholar served before is answered from its cache, marked `source: "s2"`, without asking either source.

While Semantic Scholar is throttled, an OpenAlex record comes back with `paperId`, `tldr` and `fieldsOfStudy` null; see [Semantic Scholar fields on an OpenAlex record](#semantic-scholar-fields-on-an-openalex-record).

A source that is throttled is skipped without a request while another source can answer. When the source at the end of a route is OpenAlex and its budget holds the lookup back, the source before it answers the lookup instead, waiting out a Semantic Scholar throttle as a lookup only Semantic Scholar serves does, rather than the call ending `rate_limited` at once.

To change the order, or to leave a source out, set `SCHOLAR_MCP_ROUTES` to one or more `capability=provider,provider` entries separated by semicolons. `paper.lookup` is the route for one paper, as `get_paper` looks it up, and `paper.lookup.batch` the route for many, as `batch_resolve` and `generate_citations` look them up. `paper.search.known_item` is the route that matches a cited title to a paper, as `get_patent` does for a citation without a DOI, `paper.search.topical` the route of a relevance search, as `search_papers` runs it, and `paper.search.filtered` the route of a listing by citations or date, as `search_papers_bulk` runs it. The providers are `s2`, `openalex` and `crossref`; `crossref` serves only `paper.search.known_item`.

A title match asks Semantic Scholar first when it has a key, then CrossRef, which spends no credits, then OpenAlex when it has a key, at ten credits a title. Each source is asked once: a throttled one is skipped, so a title is matched even while Semantic Scholar is throttled. The match is unconfirmed whichever source made it, and its `source` names that source. To ask Semantic Scholar first, as earlier releases did:

```
SCHOLAR_MCP_ROUTES="paper.lookup=s2,openalex;paper.lookup.batch=s2,openalex"
```

A relevance search asks Semantic Scholar, then OpenAlex when it has a key, at ten credits a search. OpenAlex answers only while Semantic Scholar is throttled or failing, so a result is marked `source: "s2"` in normal use and `source: "openalex"` otherwise. An OpenAlex result has no Semantic Scholar `paperId`; each paper carries its DOI and OpenAlex ID in `externalIds`, which `get_paper` accepts. A search OpenAlex is not asked to run waits for Semantic Scholar instead: one filtered by `venue` or `fields_of_study`, and a page that reaches past the first 100 results. Without an OpenAlex key, a relevance search waits for Semantic Scholar as before. The long-query `hint` comes only with a Semantic Scholar result, because it describes how Semantic Scholar matches a query.

`search_papers_bulk` follows the same route rule on `paper.search.filtered`, at ten credits a listing. OpenAlex looks for the query in titles and abstracts, as Semantic Scholar does. Works it dates after today are left out. It reads no further than its first 100 matches and returns no `token`.

Some listings always wait for Semantic Scholar:

- a call with a `token`
- a page beyond the first 100 matches
- a query with `|`, `*`, `~` or `+`, or with a word starting with `-`
- a query with the words `AND`, `OR` or `NOT`, which OpenAlex reads as operators

Quoted phrases and parentheses go to either source.

Each route you name replaces the automatic one; the others stay as they are. An identifier only Semantic Scholar resolves, such as its own paper ID, is found only on a route that includes `s2`. The server refuses to start when the value names a capability or provider it does not know.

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

### How scholar-mcp spends the budget

OpenAlex reports with each answer how many credits are left today, and with a key how much prepaid balance follows them. scholar-mcp counts both as one budget, so funding the key buys more use with no setting to change. `get_server_info` shows what is left under `providers.health.openalex`.

When OpenAlex refuses a request, scholar-mcp holds back only the kind of call the refusal covers, until OpenAlex's wait is over:

- A refusal of a search limit holds back searches only.
- A spent daily budget holds back list and search calls until the budget resets at midnight UTC. Lookups of one work cost nothing, so they go on.
- Too many requests a second holds back every call for the second or so OpenAlex asks for.

A held-back call is answered `rate_limited` with `retryable: true` and `retry_after_s`, without a request to OpenAlex. Searches also stop while less than a tenth of the daily credits remain, so they cannot spend what batch lookups need.

## When a source doesn't answer

Enrichment is best effort. If a source is unreachable or has no data, the record comes back without that layer. At most 10 enrichment requests run at once in each phase.

`enrich_paper` needs the paper's DOI. A DOI is used as given; any other identifier is looked up first, along the same route as `get_paper`. When no source can look the paper up, `enrich_paper` answers with that source's error, such as `rate_limited` with `retryable: true`, never with `not_found`.

An OpenAlex refusal is never reported as a missing DOI. When OpenAlex throttles a lookup, `enrich_paper` and the OpenAlex lookups in `batch_resolve` answer `rate_limited` with `retryable: true`. When it rejects the key, they answer `openalex_unavailable` with `retryable: false`, and the server logs `openalex_key_rejected` at ERROR for the operator. The usual cause is a key that is not yet activated, or one that was revoked.

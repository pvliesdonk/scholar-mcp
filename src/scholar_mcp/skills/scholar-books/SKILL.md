---
name: scholar-books
description: Use when finding or identifying books and book chapters through Open Library and Google Books; covers ISBNs and Open Library IDs, title and author search, what an excerpt is and is not, and an upstream error against a book that does not exist.
metadata:
  requires-tools: search_books get_book get_book_excerpt recommend_books batch_resolve
---

# Books

Books hold the syntheses, textbooks and monographs a field cites, and many
standard works of a field never appear as papers. Search them when a
question needs established background or a field's reference works.

Three rules first:

- **An upstream error is not "no such book".** `{"error": "upstream_error",
  "retryable": true}` or `rate_limited` means Open Library or Google Books
  did not answer: retry later. Only `not_found` says the service has no
  such record.
- **A zero needs a control.** Before recording that search_books found
  nothing, search the title alone, or the author alone, or a book by the
  same author you know exists.
- **Unfinished is not empty.** Open Library is rate-limited, so a call may
  come back as a job handle: poll it to `completed`.

## Identify the book

- get_book takes an ISBN-10 or ISBN-13 (hyphens are fine), an Open Library
  work ID (`OL…W`, the work across its editions) or an edition ID (`OL…M`,
  one printing).
- Editions differ in pages and content. Cite the edition you read, and look
  for a newer edition before relying on an old one.
- For many identifiers, one batch_resolve call takes ISBNs prefixed `ISBN:`
  alongside paper and patent identifiers.
- Compare the returned title, authors and year with what you expected.

## Search

- search_books works best with `title` and `author`, which use dedicated
  indexes; use `query` only when neither is known.
- `title` accepts a partial title.
- recommend_books lists popular books for a subject, ranked by number of
  editions. Treat them as well-known starting points, not as a search of
  the subject: an empty list means Open Library has no subject by that
  name, so try a broader or differently worded one.

## Chapters

A chapter in an edited volume often has its own DOI, and then it is a
paper record: look it up as a paper, by DOI. The book is then the venue
the chapter appears in, and a citation names both.

## What an excerpt is

get_book_excerpt returns Google Books' description, a text snippet and a
preview link. That is a publisher's summary, not the book's text: it can
tell you what a book is about, never what it says on a point. A claim about
a book's content needs the book itself; list it as a copy to request.
`not_found` there means Google Books has no such volume.

## Copies the operator holds

A book record that carries `library` is one the operator holds a copy of,
matched by ISBN.

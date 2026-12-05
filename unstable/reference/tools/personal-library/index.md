# Personal library

These tools read the BibTeX file named by `SCHOLAR_MCP_LIBRARY_BIB` and write nothing, so they stay available when `SCHOLAR_MCP_READ_ONLY=true`. [Personal library](https://pvliesdonk.github.io/scholar-mcp/unstable/use/personal-library/index.md) says how to set the file up.

## `search_library`

**Search Personal Library.** Read-only.

Find documents in this server's personal library by citekey or words.

Returns each matching entry's bibliographic fields, `file_path` (the document's absolute path on the server), and whether that file exists and is a PDF now. The library lists documents the operator obtained by hand, such as bought standards and paywalled papers. Entries come in the library's own order, at most `limit` of them, with `total` counting every match; `entries` is empty when nothing matches.

**Parameters**

| Name    | Type      | Default  | Description                                                                                                                                                         |
| ------- | --------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `query` | `string`  | required | A citekey, matched whole in any letter case; otherwise words that must all appear in an entry's title, author names or year. Letter case and accents do not matter. |
| `limit` | `integer` | `10`     | Maximum entries to return, 1 to 50.                                                                                                                                 |

**Returns**

`{"matched_by", "total", "entries"}`. `matched_by` is `citekey` when the query named an entry's citekey and `terms` otherwise; `total` counts every match, `entries` holds the first `limit` in file order and is empty when nothing matches. Each entry carries its citekey, entry type, title, authors, year, DOI, arXiv identifier, ISBN, number, keywords and URL (empty ones left out), plus `file_path` (`null` when the entry names no file), `file_exists` and `is_pdf`, both checked when the call is made.

**Outcomes and errors**

- ToolError: The server has no personal library, `query` holds no words, or the library's BibTeX file cannot be read.

`search_library(query="widget field")` against a library holding one matching entry returns:

```
{
  "matched_by": "terms",
  "total": 1,
  "entries": [
    {
      "citekey": "Smith2020",
      "entry_type": "article",
      "title": "Secure Widgets: A Field Study",
      "authors": ["Smith, Jane", "Müller, André"],
      "year": "2020",
      "doi": "10.1234/synth.2020.001",
      "keywords": ["widgets", "field study"],
      "file_path": "/srv/papers/docs/smith2020.pdf",
      "file_exists": true,
      "is_pdf": true
    }
  ]
}
```

`search_library(query="smith2020")` returns the same entry with `"matched_by": "citekey"`.

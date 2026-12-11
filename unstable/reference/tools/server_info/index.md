# Server info

## `get_server_info`

**Server Info.** Read-only.

Report the version information of scholar-mcp; returns `server_name`, `server_version`, `core_version`, the MCP protocol revisions supported and the revision and client of this connection, what this deployment exposes (whether it is read-only, and which tags and tools are hidden), and, when configured, the upstream service's version. Use it when asked which version or build is running, which protocol revision is in use, or why a tool is unavailable.

**Parameters**

None.

**Returns**

`object`

Besides the version fields, the response carries four blocks about this deployment. On the default deployment (read-only, no EPO credentials, no personal library) they read:

```
{
  "deployment": {
    "read_only": true,
    "hidden_tags": ["group:full-text", "group:patents", "patent", "write"],
    "hidden_tools": [
      "convert_pdf_to_markdown",
      "fetch_and_convert",
      "fetch_paper_pdf",
      "fetch_patent_pdf",
      "fetch_pdf_by_url",
      "get_citing_patents",
      "get_patent",
      "search_patents"
    ],
    "operator_hidden_tools": []
  },
  "semantic_scholar": {
    "key_configured": false,
    "key_status": "not_configured",
    "last_accepted": null,
    "last_rejected": null
  },
  "sources": {
    "papers": {"search": true, "full_text": false},
    "patents": {"search": false, "full_text": false},
    "standards": {"search": true, "full_text": true},
    "books": {"search": true, "full_text": false},
    "library": {"configured": false, "entries": null}
  },
  "providers": {
    "routes": {
      "paper.lookup": ["s2", "openalex"],
      "paper.lookup.batch": ["s2", "openalex"]
    },
    "health": {
      "s2": {"keyed": false, "cooling_down_s": 0.0, "failing_s": 0.0},
      "openalex": {"keyed": false}
    }
  }
}
```

- `deployment` says whether the server is read-only and which tags and tools a client cannot see. `operator_hidden_tools` lists the ones `SCHOLAR_MCP_TOOLS_ALLOW` or `SCHOLAR_MCP_TOOLS_DENY` removes.

- `semantic_scholar` reports the health of the Semantic Scholar key; [Semantic Scholar key health](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration/#semantic-scholar-key-health) explains each field.

- `sources` says, per kind of source, whether a search tool is exposed (`search`) and whether a tool that returns the document's text is (`full_text`):

  - papers: `search_papers`; full text through `fetch_and_convert` or `convert_pdf_to_markdown`, which need `SCHOLAR_MCP_READ_ONLY=false`.
  - patents: `search_patents`; full text through `get_patent`. Both need EPO credentials.
  - standards: `search_standards`; full text through `get_standard`. A standard's text is returned only where its body publishes it or the personal library holds a copy.
  - books: `search_books`; `full_text` is always false, because `get_book_excerpt` returns a publisher's summary, not the book.
  - library: `configured` is true when `SCHOLAR_MCP_LIBRARY_BIB` is set. `entries` counts the entries the server last read from the `.bib` file. It is `null` until a tool first reads the library, because the report never loads the file itself, and 0 when the file could not be read.

- `providers` says which sources answer a paper lookup, and how healthy each is:

  - `routes` lists, per capability, the sources asked in order: `paper.lookup` for one paper, `paper.lookup.batch` for many. `SCHOLAR_MCP_ROUTES` changes them; see [Choosing which source answers](https://pvliesdonk.github.io/scholar-mcp/unstable/use/enrichment/#choosing-which-source-answers).
  - `health` says whether each source has a key (`keyed`). For Semantic Scholar it also gives the seconds it is still skipped after throttling (`cooling_down_s`) or after failing to answer (`failing_s`); 0 means it is asked. The two are `null` until the server has started serving. A paper with `source: "openalex"` came from OpenAlex because it is first in the route, or because Semantic Scholar was skipped, refused or lacked the paper.

`sources` is computed on each call from the tools a client can see, the same listing `deployment` and the served skills' gating read, so a tool removed by `SCHOLAR_MCP_TOOLS_DENY` shows up here as well.

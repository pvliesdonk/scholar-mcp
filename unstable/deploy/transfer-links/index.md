# Transfer links

This server has transfer links when `create_download_link` and `create_upload_link` appear in the [tools reference](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/tools/index.md). A transfer link is a one-time URL for one file. The bytes travel over plain HTTP between the server and whoever holds the link; the conversation carries only the URL and its expiry, so a large file never passes through the model. The link route sits outside authentication, which makes the URL itself the credential: the [security model](https://pvliesdonk.github.io/scholar-mcp/unstable/security-model/index.md) says what the tools behind it reach.

## For the person holding a link

A tool call returns `url` and `expires_in_s`. A download link answers one `GET`; the response carries the file as an attachment, so a browser saves it rather than showing it:

```
curl -o report.pdf "https://mcp.example.com/transfer/<token>"
```

An upload link takes the file's bytes as the request body of one `POST` (or `PUT`), raw, not as a form:

```
curl -X POST --data-binary @diagram.png "https://mcp.example.com/transfer/<token>"
```

What the answers mean:

| Status | Meaning                                                                                                                                                           |
| ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `200`  | The transfer happened. For a short grace window the same link still answers, so a download that stalled part-way can be fetched again; after it the link is gone. |
| `404`  | No such link: unknown, expired, already used, or minted for the other direction. The server does not say which.                                                   |
| `409`  | Another request is using this link at this moment; retry shortly.                                                                                                 |
| `413`  | The upload is larger than the server accepts; the link stays usable for a smaller one.                                                                            |

Where the file goes on an upload is fixed when the link is minted; whoever uploads cannot change it.

## For the operator

- **The route.** `/transfer/{token}` is registered beside the MCP endpoint and outside the authentication middleware. No bearer token or sign-in is asked for; the token in the URL is the authorization. It is 256 bits of randomness. A used or expired link answers like one that never existed.
- **The public URL.** Links are built from `SCHOLAR_MCP_BASE_URL`, which the server requires before it registers the route at all; under a path prefix the link carries the prefix, so the [reverse proxy](https://pvliesdonk.github.io/scholar-mcp/unstable/deploy/reverse-proxy/#a-path-prefix) must route `/transfer/` to the server the same way it routes the MCP path. Stdio has no route: the tools are absent there, not failing.
- **The store.** Tokens live in the server's key-value store (`SCHOLAR_MCP_KV_STORE_URL`), so replicas that share the store share the links.
- **The variables.** The five settings below are read from the environment under this server's prefix; the [configuration reference](https://pvliesdonk.github.io/scholar-mcp/unstable/reference/configuration/index.md) carries the authoritative list for this server, and the defaults here are fastmcp-pvl-core 10.1's.

| Variable                                | Default     | Meaning                                                                             |
| --------------------------------------- | ----------- | ----------------------------------------------------------------------------------- |
| `SCHOLAR_MCP_TRANSFER_TTL_DEFAULT_S`    | `3600`      | Link lifetime when the caller gives none.                                           |
| `SCHOLAR_MCP_TRANSFER_TTL_MAX_S`        | `86400`     | Ceiling; a longer requested lifetime is capped to it.                               |
| `SCHOLAR_MCP_TRANSFER_GRACE_TTL_S`      | `60`        | How long a used link stays valid for a retry of a stalled transfer.                 |
| `SCHOLAR_MCP_TRANSFER_LEASE_S`          | `60`        | How long a transfer may hold the link before a crashed handler's claim is released. |
| `SCHOLAR_MCP_TRANSFER_MAX_UPLOAD_BYTES` | `104857600` | The per-upload size cap (100 MiB).                                                  |

A link pasted into a chat or written to a log is a live credential until it is used or expires, since nothing else guards the route. A shorter default lifetime narrows that window; the model can still ask for less with the tool's `ttl_s` argument, never for more than the ceiling.

Scholar MCP mints links through its own two tools in place of the generic pair: `create_upload_link` and `create_download_link`. Both exist only when `SCHOLAR_MCP_BASE_URL` is set and `SCHOLAR_MCP_READ_ONLY` is `false`. Without the base URL the server starts as before, with neither tool and no route.

`create_download_link` takes a PDF path one of the server's tools returned: the `path` from `fetch_paper_pdf`, the `pdf_path` from `fetch_and_convert`, `fetch_pdf_by_url`, `fetch_patent_pdf` or `create_upload_link`, or the `file_path` from `search_library`. The `path` that `convert_pdf_to_markdown` returns names a Markdown file and is refused. It serves PDFs in the cache's `pdfs` folder and under the personal library's root only; any other path, including one that leads out through `..` or a symbolic link, is refused when the link is minted. The server checks the file again when the link is fetched. A file now reached through a link out of those folders answers `403`, and one that is gone or no longer a PDF answers `410`; the link stays usable on either, until it expires. A permission problem on a served file also means `403`, with a `pdf_download_refused reason=unreadable` WARNING naming the file. Converted text comes back from the conversion tools in pages, so there is no download link for Markdown.

`create_upload_link` takes a paper identifier, or nothing. With an identifier, the upload lands where the PDF cache keeps that paper, so `fetch_and_convert` finds it. Without one, the server picks a fresh file name and returns its `pdf_path`. An upload whose bytes do not begin with `%PDF-` answers `415`, and the link stays usable for the right file. One sent to a paper that already has a valid stored PDF answers `409`, and keeps answering it until `create_upload_link` with `replace` removes the stored file.

---
description: "What the server protects, what it can reach, and what stays the operator's responsibility."
kind: explanation
---

# Security model

This page states what scholar-mcp protects and what it leaves to the operator. [Authentication](deploy/authentication.md) covers how to configure each mode, and `SECURITY.md` in the repository covers how to report a vulnerability.

## Authentication is the boundary

Over HTTP, authentication is the only access control: a bearer token, a mapped bearer token file, or OIDC. A request without a valid credential is refused before it reaches a tool. It is the same model as any other MCP server reached over HTTP.

With OIDC, which credentials the server accepts depends on the [mode](deploy/oidc.md#auth-modes):

- **`oidc-proxy`:** the server is the OAuth client registered with the identity provider and runs the sign-in itself. Anyone the provider lets sign in to that client gets through.
- **`remote`:** the server is a resource server. MCP clients get tokens from the provider on their own, and the server accepts any unexpired token the provider's issuer signed, unless `SCHOLAR_MCP_OIDC_AUDIENCE` or `SCHOLAR_MCP_OIDC_REQUIRED_SCOPES` narrows that down.

The server keeps no list of allowed users, so every caller it accepts has the full tool surface. Limit who can get a credential at the provider, and in `remote` mode set the audience.

## Running without authentication

With no authentication variables set, the server starts in mode `none` and logs `auth_mode_resolved` at warning level with `mode=none`. Every client that can open a connection to the port then has the full tool surface. Turning authentication off is a decision to trust everything that can reach the port.

The bind address decides which machines reach the port, and nothing more. Binding to `127.0.0.1` keeps other machines out. It does not keep out other processes on the host, nor a web page in a browser on the host that uses DNS rebinding. Without authentication, run the server only where everything that reaches the port is trusted, such as a single-user workstation or a private network you control.

## stdio

Over stdio there is no network listener and no authentication. The MCP client starts the server as a child process, and the server trusts that client. Authentication variables have no effect there, and the server logs `auth_configured_but_stdio_skips_enforcement` when they are set.

## What an authenticated caller can reach

An authenticated caller has every tool the instance exposes. Each tool runs with the server's own privileges: its filesystem and network access, and any credential in its configuration. `SCHOLAR_MCP_TOOLS_ALLOW` and `SCHOLAR_MCP_TOOLS_DENY` trim that set for an instance; see [Configuration](reference/configuration.md).

<!-- DOMAIN-SECURITY-MODEL-SURFACE-START — what THIS server's tools reach; kept across copier update -->
This server's tools make outbound HTTPS requests on the caller's behalf and
keep what they fetch in a local cache.

- **Outbound requests.** Paper, citation and author tools call Semantic
  Scholar, OpenAlex, Crossref and Unpaywall. PDF lookups also try arXiv and
  PubMed Central. Book tools call Open Library and the Google Books API.
  Patent tools call EPO Open Patent Services. Standards tools call the IETF
  (`datatracker.ietf.org`), the RFC Editor, W3C, ETSI, the Common Criteria portal, the
  European Commission's harmonised-standards pages and GitHub (the Relaton
  datasets and the NIST catalogue releases). Every request carries the
  caller's query terms to that service.
- **PDF download URLs.** `fetch_pdf_by_url` downloads the URL the caller
  passes, and `fetch_paper_pdf` and `fetch_and_convert` download URLs taken
  from paper metadata; all three follow redirects. They refuse a URL, or a
  redirect, whose host resolves to a loopback, private, link-local or other
  non-public address, so neither a caller nor an upstream record can use them
  to reach the server's own network or a cloud metadata endpoint. The check
  runs on the address the host resolves to just before each request; a host
  whose DNS answer changes between that check and the connection is not
  caught. `SCHOLAR_MCP_PDF_FETCH_ALLOW_PRIVATE=true` turns the check off for
  a deployment that fetches from an intranet repository; the tools can then
  reach anything the server's network can reach. They are write tools:
  `SCHOLAR_MCP_READ_ONLY=true`, the default, hides them along with the other
  conversion tools.
- **PDF conversion.** When `SCHOLAR_MCP_DOCLING_URL` is set, conversion tools
  send downloaded PDFs to that docling-serve instance, with
  `SCHOLAR_MCP_DOCLING_API_KEY` as an `X-Api-Key` header when that is set;
  the key goes to no other host. When
  `SCHOLAR_MCP_VLM_API_URL` is set, the server passes that URL and
  `SCHOLAR_MCP_VLM_API_KEY` to docling-serve, which sends page images to the
  VLM endpoint.
- **Upload links.** On an HTTP deployment with `SCHOLAR_MCP_BASE_URL` set,
  `create_upload_link` mints a one-time URL under `/transfer/`, outside
  authentication. Whoever holds it can write one PDF into the cache's `pdfs`
  directory, under the name fixed when the link was minted. The server
  accepts only bytes that begin with `%PDF-` and never overwrites a valid
  stored PDF. `replace` on the tool deletes a paper's stored PDF and
  converted Markdown before minting. The tool is a write tool, hidden in
  read-only mode. An uploaded PDF is trusted as-is. It joins the shared
  cache and is served to every client that asks for the paper, with
  `pdf_source` `"cache"` and nothing to mark it as an upload.
- **Download links.** Where upload links exist, `create_download_link`
  mints a one-time URL under `/transfer/` for a PDF the server holds.
  Whoever holds the URL can fetch that one file without authentication until
  it is used or expires. The tool serves any PDF under the cache's `pdfs`
  folder or `SCHOLAR_MCP_LIBRARY_ROOT` (the BibTeX file's folder when that
  is unset), including one no library entry names; files there that are not
  PDFs, such as the BibTeX file itself, are refused. Paths are resolved,
  symbolic links and `..` included, before the check, both when the link is
  minted and when it is fetched. A library document outside that folder
  cannot be downloaded this way. The tool is hidden in read-only mode.
- **Local data.** Tools read and write the SQLite cache, downloaded PDFs,
  converted Markdown and book covers under `SCHOLAR_MCP_CACHE_DIR`, and write
  nothing outside it. When `SCHOLAR_MCP_LIBRARY_BIB` is set, the server also
  reads that BibTeX file and the first KiB of each document it names, to
  check the document exists and is a PDF; it writes nothing there.
  `fetch_paper_pdf` and `fetch_and_convert` return a matching document's
  path and entry to any caller. `search_library` returns any entry and its
  document's path to any caller, on a read-only server too, and reads the
  first KiB of each document it returns. `get_paper`, `batch_resolve` and
  `get_book` return the citekey of an entry a record matches, and read the
  first KiB of that entry's document; `get_standard` does the same for an
  entry whose `number` names the standard. `fetch_and_convert`,
  `convert_pdf_to_markdown` given a `file_path` that `search_library`
  returned, and `get_standard` with `fetch_full_text=true`, on a read-only
  server too, read the whole document, send it to docling-serve and cache
  its Markdown with the rest of the cache. A download link reads the whole file
  and serves it to whoever holds the link (see Download links above). An
  entry's `file` may name a path outside `SCHOLAR_MCP_LIBRARY_ROOT`, so the
  `.bib` decides which PDFs on the server these tools can return.
- **Credentials.** Upstream calls use the server's own keys, never the
  caller's: `SCHOLAR_MCP_S2_API_KEY`, `SCHOLAR_MCP_EPO_CONSUMER_KEY` and
  `SCHOLAR_MCP_EPO_CONSUMER_SECRET`, `SCHOLAR_MCP_GOOGLE_BOOKS_API_KEY`,
  `SCHOLAR_GITHUB_TOKEN`, and the VLM key above. `SCHOLAR_MCP_CONTACT_EMAIL`
  is sent to OpenAlex and Unpaywall as the polite-pool contact.
<!-- DOMAIN-SECURITY-MODEL-SURFACE-END -->

## What answers without a credential

Some routes answer anyone who can reach the port, with authentication on or off:

- `/health` and `/health/ready`. `SCHOLAR_MCP_HEALTH_DETAIL` decides how much they say; see [Health](deploy/docker.md#health).
- In the OIDC modes, the OAuth metadata and sign-in routes a client uses before it holds a token.
- On a server with transfer links, `/transfer/{token}`. The token in the URL is the credential, good for one transfer of one file before it expires; [Transfer links](deploy/transfer-links.md) says what the server accepts on it.

## What the operator is responsible for

- **TLS.** The server speaks plain HTTP. Terminate TLS at a reverse proxy in front of it.
- **Exposure.** Which interfaces and networks can reach the port. [Ports](deploy/docker.md#ports) covers the published port of the Docker deployment.
- **Secrets.** Bearer tokens, OIDC client secrets and the credentials the tools use live in the environment or in files you control. Anyone who can read them can act as the server.
- **Token lifetimes.** Under OIDC, a leaked access or ID token stays usable until it expires, because the server checks expiry and signature but not revocation; a refresh token stays usable until it expires or you revoke it at the provider. The lifetimes you set on the provider are that exposure window; [Authentication](deploy/authentication.md#what-works-today) gives the trade-off.
- **The debugger port.** A debug build's debugger port grants code execution to anyone who reaches it; see [Remote debugging](deploy/docker.md#remote-debugging).

## Host and Origin validation

FastMCP can refuse requests whose `Host` or `Origin` header does not name the server, which blocks DNS rebinding against a server running without authentication. It is off by default, and the model above does not depend on it. To turn it on, set `FASTMCP_HTTP_HOST_ORIGIN_PROTECTION` to `auto`, which checks requests that reach the server on a local address, or to `true`, which checks every request against `FASTMCP_HTTP_ALLOWED_HOSTS` (a JSON list of host names). Behind a reverse proxy, test it before relying on it: a request whose headers do not match is refused.

## Reporting a vulnerability

Read this page before reporting. A finding that depends on authentication being off describes the configuration above rather than a flaw in the server. `SECURITY.md` covers the reporting channel, scope and response targets.

<!-- DOMAIN-SECURITY-MODEL-EXTRA-START -->
<!-- Project-specific security notes go here; kept across copier update. -->
<!-- DOMAIN-SECURITY-MODEL-EXTRA-END -->

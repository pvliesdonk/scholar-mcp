# Standards

Tier 1 bodies (NIST, IETF, W3C, ETSI) come with full metadata and optional full-text conversion. Tier 2 bodies (ISO, IEC and IEEE from Relaton data, plus Common Criteria and CEN/CENELEC) are synced into a local catalogue by `scholar-mcp sync-standards`, which the [standards guide](https://pvliesdonk.github.io/scholar-mcp/unstable/use/standards/index.md) covers.

## `resolve_standard_identifier`

**Resolve Standard Identifier.** Read-only.

Normalise a messy standard citation string to its canonical form.

Tries local patterns first, which is fast and offline. Falls back to querying source APIs when local patterns don't match. Returns all candidates when the input is ambiguous.

A cold catalogue makes this slow: the first call after a fresh install or a cleared cache downloads and parses each body's index, which runs well past the soft deadline. Such a call returns a job handle to poll with `get_job_result` rather than the result itself.

A `warning` beside a null `record` means the source never answered, so the standard may well exist and the canonical form is still usable. Only a null `record` with no `warning` means the sources looked and found nothing.

**Parameters**

| Name  | Type     | Default  | Description                                             |
| ----- | -------- | -------- | ------------------------------------------------------- |
| `raw` | `string` | required | Raw citation string as it appears in a paper reference. |

**Returns**

A mapping with `canonical`, `body`, and `record` when unambiguous; `{"ambiguous": true, "candidates": [...]}` when multiple matches; `{"canonical": null, "body": null, "record": null}` when unresolvable.

## `search_standards`

**Search Standards.** Read-only. Reaches outside the server.

Search technical standards by identifier, title, or free text.

Covers NIST, IETF, W3C and ETSI, asked live, and ISO, IEC, IEEE, Common Criteria (CC) and CEN/CENELEC, read from the server's local catalogue, which may not hold every one of their standards. `get_standard` fetches an ISO, IEC or IEEE standard by its identifier even when the catalogue lacks it.

Results come ranked with the current edition first. An identifier equal to the query leads. The standard's own editions precede other documents whose number contains the query. Title-only matches come last.

A cold catalogue makes this slow: the first call after a fresh install or a cleared cache downloads and parses each body's index, which runs well past the soft deadline. Such a call returns a job handle to poll with `get_job_result` rather than the result itself.

Every answer states its own completeness. `partial` is always present, and when it is true `failed_bodies` names each source that did not answer and `warning` describes it. A partial answer is deliberately not an `error`: the results that did arrive are usable, and the bodies in `failed_bodies` may still hold matches worth asking for again.

**Parameters**

| Name    | Type             | Default  | Description                                                                                                                   |
| ------- | ---------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `query` | `string`         | required | Identifier, title, or free text. For the catalogue bodies, each word must occur in the identifier or the title, in any order. |
| `body`  | `string \| null` | `null`   | One body to search: `NIST`, `IETF`, `W3C`, `ETSI`, `ISO`, `IEC`, `IEEE`, `CC` or `CEN`. Omit to search all of them.           |
| `limit` | `integer`        | `10`     | Maximum results (max 50).                                                                                                     |

**Returns**

`{"results": [...]}`, the matching `StandardRecord` entries.

NIST, ETSI and the synced bodies (ISO, IEC, IEEE, CC, CEN) rank every match before `limit` applies. IETF and W3C rank only the first `limit` matches their source returns, so a larger `limit` can bring up a current edition they list further down.

`warning` gives each failed source's HTTP status and what went wrong, such as `ETSI (HTTP 200: answered with a non-JSON body, content-type: text/html)`: a 200 alone would read as success.

Partial answers are never cached. A later call reaches the failing source again.

## `get_standard`

**Get Standard.** Read-only. Reaches outside the server.

Retrieve a standard by identifier (canonical or fuzzy).

Resolves fuzzy inputs (such as `rfc9000` or `nist 800-53 rev 5`) to their canonical form before fetching. With `fetch_full_text=True` and docling configured, converts the full text: the operator's library copy when there is one, otherwise the download at `full_text_url`.

With `fetch_full_text=True` the docling conversion takes minutes, so such a call returns a job handle to poll with `get_job_result` rather than the record itself. Without it, and on a cache hit, the record comes back directly.

A conversion that fails still returns the record, with the reason in `full_text_error`; a `full_text_url`, when present, can be fetched by hand. No `full_text` and no `full_text_error` means none was on offer, or docling is not configured. Neither is worth retrying.

A `library` object means the operator's personal library holds this standard: its `citekey` and whether the document is on the server (`file_exists`). When that copy can be converted, `full_text_available` is true even if `full_text_url` is null, and `fetch_full_text=True` converts it. `preview: true` marks a preview, which is not the standard's text and is never converted.

`not_found` means the source answered and holds no such standard: stop asking about that identifier. A lookup that never got an answer says so instead, as `rate_limited` (with `retryable`) or `upstream_error` with the status and what went wrong. Both are worth retrying: the standard may well exist.

Full text is returned in pages of at most 20,000 characters. When `next_offset` is present, call this tool again with that value as `text_offset`. The cached conversion makes later pages inexpensive. Set `max_chars` to null only when the client can accept the complete document in one response.

**Parameters**

| Name              | Type              | Default  | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ----------------- | ----------------- | -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `identifier`      | `string`          | required | Canonical or fuzzy standard identifier. NIST SP and NISTIR publications are catalogued per revision, so include it, as in `NIST SP 800-53 Rev. 5`. `search_standards` lists the published revisions.                                                                                                                                                                                                                                                                                                           |
| `fetch_full_text` | `boolean`         | `false`  | If True and docling is configured, convert the full text: the library copy, or the PDF/HTML download.                                                                                                                                                                                                                                                                                                                                                                                                          |
| `text_offset`     | `integer`         | `0`      | Character offset at which the full-text page starts.                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `max_chars`       | `integer \| null` | `20000`  | Maximum full-text characters to return, capped at 20,000. Pass `null` for the complete text.                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `find`            | `string \| null`  | `null`   | Word or phrase to look for in the full text, such as a quotation to check. The page then starts just before the first match at or after `text_offset`, and `find_matches` lists up to 20 matches with their `offset` and `end`; pass the last one's `end` as `text_offset` for the rest. Matching ignores case, extra spaces and line breaks, quote and dash style, soft hyphens, and hyphens and dashes between letters; `exact` marks a verbatim match. `find_total` 0 means no match from `text_offset` on. |

**Returns**

The `StandardRecord`, or `{"error": "not_found"}` if unresolvable. With `fetch_full_text=True`, either `full_text` or `full_text_error` is present. A standard the personal library holds carries `library` (`citekey`, `file_exists`, and `preview: true` for a preview); for a copy that is not a preview and is a readable PDF, `full_text_available` is true and the full text is converted from that copy, whether or not `full_text_url` is set. With `find` and `full_text`, `find_total` counts the matches and `find_matches` lists up to 20, each with `field`, `offset`, `end`, `exact` and `context`.

The converted text is cached, so a later request for it is not converted again, but a call without `fetch_full_text=true` returns the metadata record alone, whoever fetched the text before.

When `full_text` is present, the response also reports `text_offset`, `text_returned_chars`, `text_total_chars`, and `text_truncated`.

Error shapes

A lookup that never got an answer reports `{"error": "rate_limited", "retryable": true}` for a 429, or `{"error": "upstream_error", "status": <code or null>, "detail": "..."}` for anything else.

Nothing is cached on either path, so the retry is not served the failed answer.

## `get_sync_status`

**Get Sync Status.** Read-only.

Report the last standards sync run for each standards body. Returns `{"runs": [...]}`, one row per body with body, `upstream_ref`, added, updated, unchanged, withdrawn, removed (records deleted because the upstream source no longer lists them), errors (non-fatal error strings from the latest run; empty on success), `started_at` and `finished_at` (Unix seconds). runs is empty when no sync has run yet.

**Parameters**

None.

**Returns**

The runs payload `_SYNC_STATUS_DESCRIPTION` describes.

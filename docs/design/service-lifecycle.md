# Service lifecycle and the template shape

## Decision

`server.py`, `cli.py` and `_server_deps.py` are the template's files. Outside
their sentinel blocks they stay identical to the render of the pinned template
version; scholar's code lives only inside `DOMAIN-WIRING`, `DOMAIN-UPSTREAM` and
`DOMAIN-COMMANDS`, and in the seeded modules the template expects to exist
(`domain.py`, `tools.py`, `resources.py`, `prompts.py`).

## The service

`domain.Service` owns every upstream client, the SQLite cache, the standards
client, the enrichment pipeline and the Semantic Scholar keepalive task. The
template's `server_lifespan` constructs it with no arguments, awaits
`start()`, yields it under the `"service"` key, and awaits `stop()` on
shutdown. Tools resolve it with `Depends(get_service)`.

The keepalive and S2 request pacing depend on the external behaviour recorded
in [the Semantic Scholar API reference](reference/semantic-scholar-api.md).
One limiter on the service's `S2Client` spaces Graph and Recommendations
requests 1.1 seconds apart. Any 429 extends that limiter's cooldown, so
requests from other tools wait as well. This gate is process-local; separate
server processes do not coordinate their key usage.
S2-backed tool bodies run under a per-call retry context. The first 429, or a
wait at the shared cooldown, signals `register_s2_tool`. For a plain MCP call,
that wrapper attaches the same running body to `Jobs.defer`, so a graph walk
does not restart. The retry deadline is five sixths of
`SCHOLAR_MCP_JOBS_RESULT_TTL_S` from the start of the call: 50 minutes at the
default one-hour TTL. A persistent 429 then becomes a retryable result while
the job record can still be polled. A native MCP task already has its own
handle and keeps the body inside that task. When the caller is at its
`SCHOLAR_MCP_JOBS_MAX_PER_SUBJECT` cap, `Jobs.defer` or `Jobs.start` refuses
the record; the wrapper cancels the body and raises an INFO `ToolError` telling
the caller to retry later, the same outcome pvl-core's
`register_long_running_tool` gives (#617).

The service builds its `S2Client` with the process-wide `S2_KEY_STATUS`,
which `get_server_info` reports. A keyed client registers an httpx response
hook, so every answer to a request carrying the key updates that record,
whether it came from the keepalive or from a tool: a 403 marks the key
rejected, a 2xx, 400 or 404 marks it accepted, and a 429, a 5xx or a network
error leaves it unchanged (#882). Throttling is a property of requests, not of
the key, and the status reports none of it.

The SQLite cache is one connection, shared by every coroutine in a process,
and `sync-standards` opens a second one from its own process. Three rules keep
them from blocking each other (#692):

- The database is in WAL mode, so reads in either process never wait for the
  other's writer.
- Each write method runs inside `ScholarCache._writing`. It holds a lock for
  the unit, so two coroutines' statements never share a transaction, and it
  commits on success and rolls back on failure. Before this, a write that
  failed with "database is locked" left its transaction open, and the server
  held the database's write lock until it restarted.
- A writer waits up to `_BUSY_TIMEOUT_S` (30 s) for the other process's
  write instead of failing at once.

The sync runner records each body's run with `set_sync_run`; a failure there
is logged and noted in that body's report, and the other bodies carry on.

The Google Books enrichment client depends on
[the Google Books volume-search reference](reference/google-books-api.md).

The OpenAlex client depends on
[the OpenAlex keys-and-limits reference](reference/openalex-auth.md). When
`SCHOLAR_MCP_OPENALEX_API_KEY` is set, `_open_clients` adds an
`Authorization: Bearer` header to the OpenAlex HTTP client alone. The header,
not OpenAlex's `api_key=` query parameter, keeps the key out of URLs and log
lines, and CrossRef and Google Books never see it. `get_by_doi` raises
`OpenAlexRefusedError` for a 403 (rejected key) or a 429 (throttle) instead of
returning `None`, so a refusal never reads as a missing DOI and is never cached.
`enrich_paper` and the OpenAlex lookups in `batch_resolve` report it as `rate_limited`
or `openalex_unavailable` with a `retryable` flag; the venue enricher drops it
like any other failed optional extra (#619). The key cannot be created by the
server through OpenAlex's `POST /api-keys`: a key returned at runtime has no
place to persist, as the environment is read-only to the process.

`start()` builds each resource inside a `contextlib.AsyncExitStack` and
registers that resource's cleanup immediately after constructing it, then
detaches the stack with `pop_all()` as its last statement. A failure part-way
through startup therefore unwinds everything built so far (#230); `stop()`
closes the detached stack in reverse order, and a second `stop()` is a no-op.

Tests that need a service without a lifespan construct `Service(config)` and
assign its collaborators directly (`tests/conftest.py`, `service` fixture).

## Consequences of the template shape

- `register_tools(mcp)` builds `Jobs` from the environment, so a
  `ProjectConfig` passed to `make_server` governs the task backend but not the
  jobs subsystem. The upstream request for a config passthrough is
  pvliesdonk/fastmcp-server-template#534.
- The CLI's `serve` is the template's: a `ConfigurationError` at startup
  surfaces as a traceback rather than a one-line message.
- `scholar_mcp.server.build_event_store` is pvl-core's helper, re-exported
  under the same name: its signature is `(env_prefix, config)`, not this
  project's former zero-argument wrapper. That wrapper and the
  `_resolve_auth_mode` / `_build_*_auth` compat shims are gone, so a
  downstream caller of the old shapes breaks. This is why the adoption ships
  as a breaking release rather than carrying a compatibility layer the
  template does not have.
- The packaged systemd unit sets no bind host and `packaging/env.example` is
  fully commented; `docs/deploy/systemd.md` tells the operator to set
  `SCHOLAR_MCP_CACHE_DIR` and `SCHOLAR_MCP_HOST` in `/etc/scholar-mcp/env`.

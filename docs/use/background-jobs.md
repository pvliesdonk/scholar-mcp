---
description: "Why some scholar-mcp calls answer with a job handle, and how a client gets the result."
kind: explanation
---

# Background jobs

Some calls take longer than a client should wait on one response: PDF download and conversion, a citation graph walk, a patent lookup while EPO is busy. Those calls answer with a job handle instead of blocking. A result already in the cache comes back directly, and that includes a Markdown conversion done earlier.

## When a call becomes a job

A tool that runs past `SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S` (25 seconds by default) returns a handle:

```json
{"status": "working", "job_id": "hwex4wg6taLmasPZWPM7gQ", "poll_with": "get_job_result",
 "retry_after_s": 5.0, "message": "..."}
```

Poll it with [`get_job_result`](../reference/tools/jobs.md). Job records expire `SCHOLAR_MCP_JOBS_RESULT_TTL_S` after they're created (1 hour by default). Settling a job doesn't extend that. Clients that use native MCP tasks get the same result through their task handle instead.

Each caller may hold at most `SCHOLAR_MCP_JOBS_MAX_PER_SUBJECT` job records (256 by default). A finished job still counts until its record expires, so the cap limits how many calls can become jobs within one `SCHOLAR_MCP_JOBS_RESULT_TTL_S`, not how many run at once. A call that would become a job past the cap is stopped, and the tool answers with an error telling the caller to retry later.

## Semantic Scholar throttling

`get_paper` given a DOI, an arXiv ID, a PMID or a PMCID does not wait for a throttled Semantic Scholar, and given an OpenAlex work ID it asks only OpenAlex. While Semantic Scholar is cooling down after a throttle, `get_paper` skips it and asks OpenAlex, and otherwise it asks Semantic Scholar once and turns to OpenAlex on a throttle, a server error or no answer. Each throttle in a row doubles the cooldown, up to a minute, so a Semantic Scholar that keeps refusing is asked less often. After a server error or no answer, `get_paper` skips Semantic Scholar for a while in the same way, starting at 30 seconds and growing to five minutes while it keeps failing; tools only Semantic Scholar can answer still ask it. The record says which source served it in `source`. If OpenAlex does not hold the paper either, the answer is Semantic Scholar's own, with `retryable: true` because Semantic Scholar may still hold it: `rate_limited` with a `retry_after_s` after a throttle, `upstream_error` after a server error or no answer.

`batch_resolve` and `generate_citations` route each paper the same way, asking Semantic Scholar for the whole batch in one request. While Semantic Scholar cools down, OpenAlex answers instead, so a batch of papers OpenAlex can look up does not wait. A batch with a paper only Semantic Scholar resolves still waits for it, possibly as a background job.

When Semantic Scholar fails, the error is reported only on the entries OpenAlex can't answer. Each `batch_resolve` entry names its source in `source`.

When Semantic Scholar throttles a tool that calls it, a plain MCP call returns a handle straight away, with a `retry_after_s` hint and a `reason` telling the caller to keep polling. The work may run for up to five sixths of `SCHOLAR_MCP_JOBS_RESULT_TTL_S` (about 50 minutes by default), and the reason gives that bound in minutes. It also says that a job still running has no answer yet, so its outcome is unknown. The original work keeps going inside the job, and a graph walk resumes at the node it had reached. If Semantic Scholar keeps refusing, the job completes before its record expires with `{"error": "rate_limited", "source": "s2", "retryable": true}`. Other HTTP errors from Semantic Scholar come back with `"source": "s2"`, the `status`, and `retryable`, which says whether asking again later can help. A paper Semantic Scholar does not hold is `{"error": "not_found", "retryable": false}`. A server error (status 5xx) is `upstream_error` with `retryable: true`. A rejected request or a refused API key is `upstream_error` with `retryable: false`.

Every client of the server shares one Semantic Scholar rate budget, because the server paces its requests and backs off as a single Semantic Scholar client, not per caller. Several agents searching in parallel through one server each wait longer. They don't finish sooner. The server's instructions say this at session start, so an agent can plan for it before the first throttle rather than learn it from a deferral. Each tool that draws on the budget says so in its description, so an agent can tell which calls compete for it: `search_papers`, `search_papers_bulk`, `get_paper`, `get_author`, `enrich_paper`, `recommend_papers`, the citation and graph tools, `fetch_paper_pdf` and `fetch_and_convert`; `batch_resolve` and `generate_citations` for their papers; `get_patent` with its `citations` section; and `create_upload_link` with an identifier.

## EPO traffic light

When EPO reports its traffic light amber or red, the patent tools wait for it to clear, so they often return a `job_id`. If it hasn't cleared by the time the retries run out, they answer with `{"error": "rate_limited", "retryable": true}` and a hint rather than failing with no explanation.

When EPO answers with a server error (status 5xx) or not at all, the patent tools answer at once with `{"error": "upstream_error", "source": "epo", "retryable": true}`. Nothing is retried inside the call, and nothing is cached, so asking again later gets a fresh answer.

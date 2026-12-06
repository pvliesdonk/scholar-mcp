---
name: scholar-delegation
description: Use when running research with several agents, such as a lead that hands parts of a question to other agents or agents that search in parallel; covers agent briefs, pacing on the shared Semantic Scholar budget, raw-text reads, when a record may close, relayed findings, the merge scan, and independent review.
metadata:
  requires-tools: get_job_result
---

# Research run by several agents

Delegation adds failures of its own to those of a single researcher: an
agent answers a narrower question than the one asked, agents slow each
other down on a shared budget, a summary is recorded as a read, a record
closes with a search unfinished, a finding drifts as it is relayed, and
the writer reviews its own work. Each rule below answers one of them.

## Brief with the purpose and the facts

- Give each agent the purpose of the work and the standard its record
  will be judged by. An agent briefed with its task alone returns a record
  that answers a narrower question.
- Say in the brief that a record does not close while one of its searches
  is unfinished, and that each source must be read in raw text.
- Give facts: the question, the sources, identifiers, paths and the agreed
  meaning of the terms. Never give your own view of the answer; an agent
  handed a view tends to return it confirmed.

## One caller of the shared budget at a time

- Every tool backed by Semantic Scholar draws on one rate budget, shared
  by every client and agent using this server; a tool's description says
  when it does. Parallel agents slow each other down rather than finish
  sooner.
- The tools that fetch a paper's PDF by its identifier draw on the same
  budget. Count them when you decide which agent may call.
- Let one agent at a time call those tools, and have it prefer one batch
  call to many single lookups.

## Read in raw text

- A fetch tool in your client that returns a model's summary of a page is
  not a read, even when the summary looks like a quotation. Read each
  source in a tool that returns its own text.
- A record names the tool that read each source, so a reviewer can tell a
  read from a summary. Mark a quotation verbatim only when it was copied
  from raw text; a reworded definition labelled "verbatim" is a known
  failure.

## A record closes only when its searches finished

- A record does not close while a search in it is unfinished: a job
  handle not yet polled to `completed` with get_job_result, a
  `rate_limited` result, a `retryable` error, a `partial` result.
- An agent that cannot finish a search hands its record back open, with
  the search listed as unfinished and the query exactly as sent.

## Merge with a scan

- At merge, scan every record for failure and "not read" markers: failed
  or unfinished searches, sources not read, copies to request. Send each
  back or carry it forward as open; never merge it as an answer.
- A report of nothing found can come from a run that failed. Before
  merging it, check what the agent searched and read.
- Keep each agent's transcript until its record has been reviewed. Queries
  the record left out can be recovered from it.

## Relay a finding only after re-reading its source

A finding drifts as it passes between agents: it is stated more strongly
than its source, a remark becomes a rule, a scoped result loses its scope.
Before you pass on a finding from another agent's record, re-read the
passage it rests on, and relay what the passage says.

## Review in a fresh context

- The agent that wrote a record is not an impartial reviewer of it, and a
  review in the writing session finds little. Review in a fresh context,
  with a different model where your client offers one.
- Give the reviewer the purpose and the facts, never the writer's or your
  view of the work. Have it read the sources itself.
- A fresh reviewer finds what per-sentence checks miss, such as a claim of
  absence wider than the searches behind it.
- Adjudicate the reviewer's findings outside the writing session too: the
  session that wrote the work is not an impartial judge of them.

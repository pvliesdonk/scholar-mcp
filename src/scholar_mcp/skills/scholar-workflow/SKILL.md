---
name: scholar-workflow
description: Use when answering a research question from scholarly sources (papers, patents, books, standards); covers where to search, when a search counts as finished, how to check a zero result, and how to pace work across agents.
metadata:
  requires-tools: get_job_result
---

# Researching a question with scholarly sources

This skill is the method. The source skills this server offers, one per kind
of source, say which tool to call and how to shape a query for it; load each
one whose sources the question touches. Where this skill and a tool's
description or result disagree, the tool wins: it describes this deployment.

## Plan where the work would appear

Before the first search, ask where work on the question would be published
or practised, and search every kind that applies:

- scholarly papers, in more than one discipline when the question crosses
  fields;
- standards and certification schemes;
- patents;
- books, including chapters in edited volumes;
- sources outside this server: legislation in its current consolidated text,
  vendor and product documentation, practitioner reports. Name them as not
  searched here rather than leaving them out silently.

Write down what was consciously left out. A list of "not searched" kinds is
part of the answer.

## A search is finished only when it answered

Separate three outcomes:

- **An answer.** `not_found`, an empty list, or a list of results. Only this
  outcome can support a statement about what exists.
- **Not finished.** A job handle not yet polled to `completed`, a
  `rate_limited` result, an error marked `retryable`, a result marked
  `partial`. The search has no outcome yet.
- **Failed.** A server fault or any other error. The search has no outcome.

Follow every job handle with get_job_result until it reports `completed` or
`failed`, honouring `retry_after_s`. A throttled job keeps working while you
poll and can take many minutes; a job you stopped polling is not a search that
found nothing. If your client moves a long call to the background, follow
that to its result in the same way before you close the search.

Rerun a search that did not finish in the same service once the limit
lifts. A search in another service may be added beside it; it never replaces
it, because the two cover different records.

Record each failure as a failure, with the query exactly as sent, so that
someone can rerun it. Never write it up as "nothing relevant".

## A zero needs a control

A search can return zero because nothing exists, or because the query did
not suit the tool. Before recording a zero, run a control query that must
hit: one distinctive word of the query, or the title of a work you know
exists. If the control also returns zero, the tool or the query shape is the
problem, not the literature.

## A list cut short is unfinished

When a result reports more matches than it returned, write "first N of M"
and either page on or narrow the query until the relevant work fits. A
relevance-ranked list cut at N screens the topic only when the query is
narrow enough that relevant work would rank within N. Never present the
first page of a large result as the whole.

## Shape queries for recall

- Short queries and their variants find more than one long question. Use
  three to five distinctive words, then vary them.
- Use the words the field itself uses, not the words of the claim you are
  testing. A query that paraphrases the claim finds only what you already
  knew.
- Look for a recent survey or review early: it maps the field and its
  terms, and it is a good further-reading item.

## Claims that something does not exist

"Nothing published does X", "the first", "the only" and "the nearest" are
claims of absence. They need more than a few empty searches:

- Scope the claim: the domain, setting and party it covers. One study in a
  setting the claim did not exclude falsifies an unscoped "no study".
- Search the adjacent settings the scope excludes: another platform,
  sector or party often holds the counter-example.
- Take the one to three works the claim rests on and go through everything
  that cites them: titles first, then the abstracts and texts of those that
  bear on the claim. Work that contradicts a claim usually cites the work the
  claim relied on. A citation index covers part of the literature, so
  coverage gaps mean a short list is not proof.
- References a work cites matter less for a claim of absence, but they show
  where the field's work sits.

## Read what bears on a claim

- A hit that may contradict or narrow a claim is read in full. A title, an
  abstract, a search snippet or a summary written by a tool is not a read.
  Neither is the output of a fetch tool in your client that returns a
  summary of a page rather than its text.
- Read every page of a long text that bears on the claim; tools that return
  text in pages say how to get the next one.
- When the full text cannot be obtained, list the work under "copies to
  request" with its identifier, separately from "not searched": it was
  found, and someone can usually supply it. Do not drop it, and do not skip
  requesting a copy because the work is not yet cited.
- Keep what a source shows apart from what you infer from it.
- Read a standard in its specification, and a law in its current
  consolidated text with its corrigenda and amendments.
- A thin hint, such as a one-line release note, points to a primary
  document to read. It is neither evidence to cite nor a reason to drop the
  point.

## Write from the passage

A sentence drifts from its source when it is written from something other
than the source: a paraphrase, a note, a summary or a rewrite. Copied text
survives; numbers, scope words, conditions and who does what are what
change.

- Have the passage in context when you write the sentence that relies on
  it. A note, a summary, or your memory of the source is not the passage.
- Copy quotations; never retype them.
- Never restate a number, date, unit or scope from a note; go back to the
  passage.
- Keep the source's strength: a condition, a "may" or a population limit
  in the passage stays in the sentence.
- After a rewrite, compare the claim with the earlier version (its hedges,
  quantities and subjects), not only its wording. Rewrites made to satisfy
  a style check are where qualifiers get lost.

## Check what you were given

- Treat earlier notes and drafts as drifted earlier work. Check every fact
  against a source, then correct it or mark it as not established.
- Work out what the reader needs from the research; do not reduce it to one
  yes-or-no question.
- A method that works only under a condition the question says is missing
  is related work, not an answer. A source saying something should be done
  is not saying how. A funded project without published results is a lead,
  not a result.

## Identifiers and metadata are claims

- When you look a work up by an identifier, compare the returned title and
  authors with what you expected. An identifier from earlier notes can name
  a different work.
- Never guess an identifier or a URL. Mark bibliographic details recalled
  from memory as such until a lookup confirms them.
- A work cited in a published paper may not exist. Record "not found to
  exist", which is not the same as "could not obtain".
- Prefer the version of record: a preprint may have a published version, and
  a later version may correct a figure.

## Copies the operator holds

A record that carries `library` is one the operator holds a copy of in this
server's personal library; `file_exists` says whether the file is present.
The mark is matched on the record's own identifiers, so its absence does not
mean the operator holds no copy.

## Pacing and parallel agents

- Several tools draw on one shared Semantic Scholar rate budget; their
  descriptions say so. Every client and agent using this server shares it,
  so parallel calls slow each other down rather than finish sooner. Keep one
  caller of those tools at a time, and prefer one batch call to many single
  lookups.
- Other upstream services have limits of their own; a tool reports a limit
  as `rate_limited` or as a `retryable` error. Pace the next calls instead of
  retrying at once.
- When several agents research in parallel, brief each with the purpose of
  the work and the standard its record will be judged by, including that a
  record does not close on a search that did not finish.
- The agent that did a piece of research is not an impartial reviewer of
  it. Have a different agent, or a person, review the record.
- Keep an agent's transcript until its record has been reviewed: it is
  where unrecorded queries can be recovered.

## Keep a search log

Keep an append-only log of every search, one entry per query, holding:

- the date;
- the service or tool;
- the query exactly as sent, with its filters and year range;
- the outcome: the count, what was relevant, or the failure in its own
  words.

A dated, verbatim log is what lets someone audit a conclusion, find the
searches that never finished, and rerun them.

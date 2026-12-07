---
name: scholar-project
description: Use when starting, resuming or updating a research project with this server, such as a literature review or a question worked on over several sessions; covers what this deployment cannot read and what the operator could enable, the records to keep (search log, source ledger, copies to request, open items), resuming from them, and checking a project for newer work.
metadata:
  requires-tools: get_server_info
---

# Starting, resuming and updating a research project

Research that runs over several sessions fails in ways a single answer
does not: a search left unfinished is later read as "nothing found", an
abstract is recorded as a read, and an earlier session's notes are taken
for the source. Records that say what was searched, what was read and
what is still open prevent all three. The same records serve the start,
every later session and each update, so they are defined once, below.

## Orient: what this deployment can read

At first contact, call get_server_info and read three of its blocks. Tell
the user, field by field, what this deployment cannot do, and what the
operator could enable. Write the limits into the records as well: a kind
of source this server cannot search goes on the "not searched" list, with
the reason.

- **`deployment`.** `read_only: true` means no tool here can write, so
  the tools that fetch and convert a paper's PDF are not offered; the
  operator can turn on write mode. `hidden_tools` lists every tool a
  client cannot see, whatever the reason, and `hidden_tags` the groups
  none of whose tools is visible. `operator_hidden_tools` is the part of
  `hidden_tools` the operator removed with an allow or deny list. Such a
  tool stays hidden whatever else is enabled, so say that the operator
  removed it; credentials or write mode alone will not bring it back.
- **`sources`.** For papers, patents, standards and books, `search` says
  whether that kind can be searched here, and `full_text` whether a tool
  that returns the document's text is exposed.
  - Papers without `full_text`: claims about papers can be checked against
    abstracts only, and the works go on the copies-to-request list.
  - Patents without `search`: patents cannot be searched here. The
    operator needs EPO credentials to enable them, and must also lift the
    list if `operator_hidden_tools` names the patent tools.
  - Standards with `full_text`: a route exists, not a text for every
    standard. A standard is readable only where its body publishes it or
    the operator holds a copy; a sold standard is a copy to request.
  - Books: `full_text` is always false and nothing enables it. A book's
    content is never read here; an excerpt or a description is not the
    text.
  - `library`: `configured: false` means no personal library; the operator
    can add one (a BibTeX file with the copies they hold). `entries: null`
    means it has not been read yet, and `0` that the file could not be
    read or holds nothing; tell the operator.
- **`semantic_scholar`.** `key_status` is `not_configured` (no key, so
  Semantic Scholar is reached at the slower anonymous rate; the operator
  can add an API key), `unknown` (a key is set but Semantic Scholar has not
  yet answered a request carrying it), `accepted`, or `rejected` (Semantic
  Scholar refused the key; tell the operator to check it). Throttling says
  nothing about the key and is not reported here: a throttled call waits
  out the throttle itself, or hands back a job to poll.

Where a tool's result later says otherwise, the result wins: it
describes this call.

## Set up: the records

Set up the records once, at the start. They live where your client keeps
files, or, where it has none, in the conversation, handed to the user at
the end. No format is required; what matters is what each record holds.

- **The question and its scope.** The question, the domain, setting and
  party it covers, and what the reader needs from the answer.
- **The search log.** Append-only, one entry per search, holding:
  - the date;
  - the service or tool;
  - the query exactly as sent, with its filters and year range;
  - the outcome: the count, what was relevant, or the failure in its own
    words.

  Failures and unfinished searches are logged too, as such. Never edit an
  entry; a correction is a new entry. A dated, verbatim log is what lets
  someone audit a conclusion, find the searches that never finished, and
  rerun them.
- **The source ledger.** One entry per work relied on:
  - its identifier;
  - the copy held: where it came from and its version;
  - how it was read: raw text or a summary, and the depth (the full text,
    the parts read, or the abstract only);
  - the passages relied on, copied verbatim, each with its location.
- **Copies to request.** Works found but not obtained, each with its
  identifier and the sources tried.
- **Not searched.** Kinds of source left out, each with the reason:
  chosen, or not available on this deployment. Keep this list apart from
  the copies to request; those works were found.
- **Open items.** Unfinished searches with the query as sent, job
  handles not yet followed to their result, reruns due, copies awaited.
- **The bibliography.** Built from the identifiers in the ledger, as a
  lookup returned them, never typed from memory.

Optionally, offer the user a short snippet for the project's
agent-instructions file, the file your client reads at the start of each
session, so that later sessions start with the standing rules. Write it
only if the user agrees. For example:

```
Research project: <the question, in one line>. Records: <where they are>.
- Read the records before any new work; close the open items first.
- Log every search, with the query exactly as sent and its outcome,
  failures included.
- Write from the passage in the source ledger, not from a note.
```

## Resume: each later session

- Read the records before anything else: the question and its scope,
  the open items, the log and the ledger.
- Call get_server_info again and compare it with what the records say.
  A kind of source that was out of reach may now be readable, and one
  that was readable may not be.
- Close the open items before new work. Follow a job handle that still
  answers to its result. One from an earlier session has usually expired,
  because the server keeps job records only for a limited time; then
  rerun the search from the logged query, in the same service. A search
  that never finished has no outcome yet, whatever the notes say.
- Treat the earlier session's notes and conclusions as drifted. Before
  writing from one, re-read the passage the ledger points to, not the
  note.
- Add to the records; do not rewrite them. Log the session's searches as
  new entries.

## Update: newer work since the last visit

Update a finished project from time to time. The skill for each kind of
source says which tool and which filter to use.

- Rerun the logged searches with a year or date filter from the last
  update on, where the search offers one; where it does not, rerun it and
  screen the results by date. Log each as a new entry.
- Check the forward citations of the key sources, the works the
  conclusions rest on, for work published since the last update.
- Look for newer editions or amendments of the cited standards; clause
  numbers can move between editions.
- Check the legal status of the cited patents for changes since the last
  update, such as a grant, a lapse or a revocation.
- Check whether a cited preprint has since been published, and compare
  the figures the project relies on with the published version.
- A search the update could not finish goes on the open items, not into
  the record as "nothing new". A check this deployment cannot make, such
  as a patent's status where patents cannot be searched, goes on the "not
  searched" list with the reason.
- Record the date of the update and what it changed; the next update
  starts from that date.

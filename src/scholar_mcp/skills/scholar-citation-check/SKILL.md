---
name: scholar-citation-check
description: Use when checking that a text's citations say what its sources say, such as a draft, a report or a text by another author; covers the order of checks, matching quotations and numbers in the source, retrieval status, how deep to read, verdicts, the per-claim record, sentences with several citations, and who runs the check.
metadata:
  requires-tools: batch_resolve get_job_result
---

# Checking citations against their sources

A citation can fail in three ways: it names the wrong work, it quotes or
counts what the source does not, or it states something the passage does
not say. Check them in that order, cheapest and most reliable first. This
skill covers the check; the core skill's rules for writing from the
passage cover how a sentence is written or corrected.

## Check in order: identity, then matches, then the claim

- **Identity.** Resolve every cited identifier in one batch_resolve call
  and compare the returned title, authors, year and version with the
  reference as written. A large batch comes back as a job handle; poll it
  with get_job_result to `completed`. An unfinished lookup is not a
  missing work.
  - batch_resolve takes paper identifiers, patent numbers and ISBNs.
    Resolve a standard with the tool for standards.
  - An entry with `error: not_found` is not yet "not found to exist":
    search for the work by its title first. `epo_not_configured` means
    "not resolvable here". `rate_limited` or `retryable` means unfinished.
  - The core skill's rules on identifiers and metadata apply.
- **Quotations and numbers.** Match them in the source text with the
  `find` option of the tool that reads that kind of source, as below.
  Do this before judging any paraphrase: a match is settled by the text,
  a paraphrase by judgement.
- **The claim against its passage.** Only now compare what the sentence
  says with what the passage says.
- A different work by the same author and year can hold a similar
  sentence. Confirm that the copy you read is the cited work (title and
  authors on its first page) before matching anything in it.
- In a short text, check every claim. In a long one, check numbers,
  quotations, central claims and claims that go beyond their source
  first, and record the rest as "not checked: not reached".

### Matching quotations and numbers

- Search from the start of the text: a `find` sent with a later
  `text_offset` searches only from there on, so only a zero from the
  start means the text lacks it.
- `exact: true` is a verbatim match. `exact: false` matched only after
  normalising case, whitespace, quote and dash style and soft hyphens,
  with a dash between letters dropped, so `e-mail` matches `email`. Read
  its `context` before counting a quotation as verbatim: a difference in
  layout (line breaks, words split across lines, quote style) is not a
  change; any other difference is one to record.
- A match counts only where it sits in the passage the claim cites. A
  short quotation or a common number can occur in many places; check
  each match's location.
- When `find_total` exceeds the matches listed, pass the `end` of the
  last match in the paged text (its `field`) as `text_offset` to see the
  next ones; a field returned whole is searched whole on every call.
- A number must occur in the located passage. Try the forms a source
  may print (`1,200` and `1200`, `45%` and `45 per cent`). A number the
  writer computed is not in the source: record the computation and check
  its inputs.
- With no match, search a shorter, distinctive part of the quotation to
  find the passage, then compare the whole quotation with it and record
  each difference.
- When no part is found either, check the conversion before the source:
  read the text where the passage should be (its section or page, a
  table, the end of the text). Where the conversion is broken or cut off
  there, record "not in the conversion" and the claim as not checked.
  Where it reads intact, the source does not hold the quotation: record
  it as not supported.
- Never answer a failed match by turning the quotation into a paraphrase.
  That moves it from a check settled by the text to one settled by
  judgement.
- Where the text is not available (an abstract, a record), nothing can
  be matched: record quotations as "compared by reading, not matched"
  and numbers as not checked.

## Retrieval status before any verdict

For each cited work, record whether its text was fetched, partly fetched
or not fetched, with the server's reason, before you write a verdict:

- `no_oa_pdf`, `download_failed`, `not_pdf`: not fetched; list the work
  as a copy to request.
- A job handle not polled to `completed`: not fetched yet.
- `text_truncated` with pages left unread: partly fetched; say which
  parts were read.
- A result that reports success but holds empty or very short text is a
  failed retrieval, not a source that says nothing.
- A summary from a fetch tool in your client is not the text. A verdict
  formed on it is "not checked".

## Read as deep as the claim needs

Record how deep you read: the full text, some parts, the abstract or the
record only.

- An abstract can at most confirm what a work is about. It never makes a
  number, a scope, a population or a cause "supported".
- For numbers, scope, populations and causal claims, read the full text,
  and far enough to see the source's own limits: its conditions, the
  population or setting studied, its stated limitations.
- Read the page around a match, not only its `context`: a condition or a
  "may" often sits in the sentence before.

## The verdict scale

- **Supported**: the passage states the claim, at the same strength and
  scope.
- **Partly supported**: part of the claim is missing from the passage, or
  the claim is stronger, wider or more certain than the passage. Say
  which part or which strength.
- **Not supported**: the source is silent on the claim, or makes a nearby
  but different point. A passage on the same topic is not support.
- **Contradicted**: the passage says otherwise.
- **Not checked**, with its reason: no copy, abstract only, part read,
  not reached, or the passage is not in the conversion.

"Not checked" never counts as a pass, and never rolls up into
"supported". Before you record "not supported" or "contradicted", look at
what you read: a conversion that lost the passage produces the same
result as a source that never had it. Flag, beside any verdict, a
different version read, a point the source itself cites from elsewhere,
and any correction or retraction notice on the publisher's page.

## What each kind of source allows here

The tools in your list show what this deployment can read in full.

- **Papers without a tool that reads them in full**, as on a read-only
  server: identity is checked; most claims end "not checked: abstract
  only". Say so in the run header, and list the works as copies to
  request.
- **Patents**: claims and description are read in full where the patent
  tools are offered; otherwise "not checked: not readable here". An
  application and its grant can carry different claims, so check the
  publication cited.
- **Standards**: read in full where the body publishes the text or the
  operator holds a copy; a sold standard is a copy to request. Check the
  edition cited, because clause numbers move between editions.
- **Books**: the content is never available here. An excerpt or a
  description is not the text. Identity and edition can be checked; the
  claim is "not checked: copy to request".
- **Sources outside this server** (legislation, web pages, vendor
  documents): "not checked here", named as such.

## The record

One entry per cited claim:

- **claim**: as written, with pronouns replaced by what they refer to. A
  compound claim is split into parts. It is supported when every part
  is, contradicted when any part is, not supported when no part is
  supported, and otherwise partly supported, naming the parts that are
  not supported or not checked.
- **cited work**: its identifier and the identity result (matches,
  different work, not found to exist, not resolvable here).
- **copy read**: where it came from, its version, the depth read, the
  tool that read it, and whether that tool returned text or a summary.
- **retrieval**: fetched, partly fetched or not fetched, with the reason.
- **passage**: verbatim, with its location. Write "matched" only for a
  `find` match, saying whether it was exact.
- **verdict** and a one-line **reason**.
- **limits**: what would narrow the claim, and whether you looked for it.

The run header gives the text checked and its version, the claims found,
the claims checked, the copies used and the count of each verdict, with
"not checked" counted on its own by reason. **A run that checked zero
claims is a failure**, reported as one, never as a clean result. Keep
each run's record; a rerun after a rewrite adds a record rather than
replacing the earlier one.

The check covers what is cited. Say in the header that it does not show
whether uncited sentences, omissions or the coverage of the literature
hold up.

## A sentence with several citations

- Split the sentence into the parts each source carries, and record
  which source carries which part.
- Check each part against its own source. Checked against each source
  alone, such a sentence reads as partly supported; accept it when every
  part is carried by one of its sources.
- A part that no cited source carries is not supported, however well the
  other parts hold.
- When it is unclear which sentences a citation covers, record the
  reading you checked.

## Who checks

- **The writer's own pass is a pre-filter.** Before handing a text on,
  the writer runs the mechanical checks: identity, quotations and
  numbers. Re-reading your own prose does not find its drift.
- **The check proper runs in a fresh context.** Give it the claim list
  (each claim with its citation and location) and the sources, never the
  draft's argument or the writer's view of it. Use a different model
  where your client offers one; the fresh context matters more.
- **If your client cannot start a fresh context**, give the user the
  claim list and ask for the check in a new conversation. Do not check
  the claims yourself and call the result independent.
- Findings go back to the writer, who corrects each sentence from its
  passage and reruns the check on the corrected sentence. A rewrite can
  undo an earlier correction; rewrite the whole sentence, or drop it,
  rather than adding a qualifier to it.

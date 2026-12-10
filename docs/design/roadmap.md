# Scholar MCP roadmap

This is agent-authored synthesis, not a record of decisions. Tag each
argument `stated` (the user's words), `derived` (synthesis), or
`evidenced` (with a durable locator). Read the
[`roadmapping` skill](../../.agents/skills/roadmapping/SKILL.md) before
charting or refining work.

Epics are parent issues for stories; packages are milestones for single
release cuts. GitHub holds membership, dependencies and progress. This
index holds the argument for the direction and order.

## Direction

### Reliable base

- **[derived]** Stabilize the v2 foundation before committing another broad
  capability. Correctness defects, operational follow-ups, and residual
  template drift shared the first package, `010 stabilization`, now closed,
  because each makes later feature work harder to evaluate in production. The template adoption itself is tracked by
  [#411](https://github.com/pvliesdonk/scholar-mcp/issues/411).
- **[evidenced: [ADR 0001](../decisions/0001-do-not-build-an-offline-semantic-scholar-store.md)]**
  Keep Semantic Scholar resilience on the live API path. An offline Datasets
  store is not planned because the measured storage and maintenance cost does
  not justify the lookup coverage it could provide.

### Paper lookup beyond Semantic Scholar

- **[stated]** Semantic Scholar is unreliable as the main driver: it
  throttles, and it lacks papers. Basic paper metadata is a core layer that
  needs availability, so it gets a source that stands on its own, an
  alternative or replacement rather than a fallback tried after S2 fails.
  Advanced functionality may be unavailable at times. Epic
  [#920](https://github.com/pvliesdonk/scholar-mcp/issues/920).
- **[evidenced: research [#926](https://github.com/pvliesdonk/scholar-mcp/issues/926);
  `docs/design/reference/openalex-search-and-graph.md`,
  `crossref-search-and-limits.md`]** With an API key, OpenAlex can serve
  every core operation: lookup, batch lookup, search, references, citing works
  and authors. Crossref complements it for publisher metadata and retraction
  notices. Recommendations and TLDRs remain S2-only.
- **[stated]** Which source answers first depends on which sources the
  deployment has keys for. Search belongs in the core layer, possibly only
  some kinds of it.
- **[stated]** The direction is a provider registry: each service registers
  its capabilities, and a main, fallback or augmenting source is
  (auto-)configured per capability.
- **[stated]** The registry is not specific to papers. A provider is an
  upstream service with capabilities for any record kind, so books, standards
  and patents can move onto it later without a reshape; only paper
  capabilities are needed now. Prepaid OpenAlex credit is there to be spent:
  funding the key is the operator's control.
- **[evidenced: [Providers](providers.md), approved in
  [#932](https://github.com/pvliesdonk/scholar-mcp/issues/932)]** The design
  names the capabilities, the routing rule (skip a throttled provider without
  a request; ask every provider but the last once) and the automatic routes.
- **[derived] Order inside #920.** Record parity
  ([#939](https://github.com/pvliesdonk/scholar-mcp/issues/939)) precedes the
  PDF tools' move and OpenAlex first, because an OpenAlex-served record
  without the arXiv id breaks the arXiv PDF route. Registry core
  ([#940](https://github.com/pvliesdonk/scholar-mcp/issues/940)) keeps S2
  first and skips it while it cools down. That meets the Done when's first
  clause for DOIs at the lowest risk, and it tests the routing rule before any
  default changes. OpenAlex first by default
  ([#949](https://github.com/pvliesdonk/scholar-mcp/issues/949)) waits on
  parity, the S2 augmenter and the route override, so no release flips the
  default without them. OpenAlex budget tracking
  ([#950](https://github.com/pvliesdonk/scholar-mcp/issues/950)) precedes the
  search features, because searches are what spend credits.

### Library access routes

- **[stated]** When Scholar MCP cannot fetch a paper, it should hand the user
  links into their own library's systems, opt-in and configured by the
  operator, without the server ever following them. Shadow libraries may be
  configured the same way but are never fetched or shipped as a default.
- **[evidenced: [epic #538](https://github.com/pvliesdonk/scholar-mcp/issues/538)
  and `docs/design/access-links.md`]** One generic template list covers
  OpenURL link resolvers (both OpenURL versions), inter-library loan forms,
  login redirectors and publisher links, with a bare doi.org link when nothing
  is configured. The epic is closed; its outcome shipped in the
  `v3.1.0 access-links` cut.
- **[derived]** Agents running on a licensed network can open those links
  where the server cannot. Bringing such a PDF back into the server for
  conversion is [#546](https://github.com/pvliesdonk/scholar-mcp/issues/546),
  a standalone feature rather than a new epic: the story it continues is
  done, and the open question is sizing, not direction.
  **[evidenced: milestone `v3.2.0 agent-fetched-pdfs`]** It shipped in that
  cut as upload links.

### Hardening shipped tools

- **[derived]** Defects on tools that already shipped go ahead of new
  capability. **[evidenced: [#514](https://github.com/pvliesdonk/scholar-mcp/issues/514)]**
  The first such cut, led by the private-address filter for
  `fetch_pdf_by_url`, shipped as `v3.1.2 hardening`; later defects on shipped
  tools default to the lowest open package.
- **[evidenced: [#815](https://github.com/pvliesdonk/scholar-mcp/issues/815),
  [#816](https://github.com/pvliesdonk/scholar-mcp/issues/816),
  [#819](https://github.com/pvliesdonk/scholar-mcp/issues/819)–[#823](https://github.com/pvliesdonk/scholar-mcp/issues/823)]**
  The 3.6.0 release-candidate tests found defects in tools that shipped before
  3.6. Most mislead rather than fail. A multi-word query matches as one phrase
  (`search_patents`) or one substring (`search_standards` for the synced
  bodies), a question returns zero from `search_papers`, and an arXiv DataCite
  DOI returns `not_found` for a paper Semantic Scholar holds. In each, a zero
  reads as "nothing exists". **[derived]** The rule these share: a result the
  model takes as an answer must not be a by-product of how the query was
  shaped. Description fixes are the cheap half; matching that follows the
  description is the other.

### Personal library

- **[stated]** An operator keeps documents obtained by hand (licensed
  standards, paywalled papers, vendor reports) in a folder described by a
  bibliography file (BibTeX, CSL-JSON or a Zotero export), and Scholar MCP
  treats those copies as one more cache tier: downloaded once by hand,
  available to the fetch and convert tools from then on. Some copies carry a
  personal licence; keeping them on a server that serves one person is the
  operator's responsibility, and no access-control machinery is planned.
- **[stated]** Whether a file really is the document it is filed as is the
  operator's quality issue, not Scholar MCP's. An operator who holds only a
  preview drops the entry or marks it as a preview; Scholar MCP trusts the
  bibliography and does not inspect the files.
- **[evidenced: [epic
  #353](https://github.com/pvliesdonk/scholar-mcp/issues/353)]** The epic's
  frozen "Done when" (ingest a described collection, show identified documents
  on their records, retrieve them without Scholar MCP becoming the system of
  record) fits this framing unchanged; only its user-facing summary was
  rewritten. The design notes its first children cited,
  `docs/design/operator-corpus.md`, were never committed.
- **[evidenced: [#781 survey
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/781#issuecomment-7414422673)]**
  The first library in use is BibTeX, not CSL-JSON: every one of its 1,373
  entries names its file in a `file` field, so the binding the first children
  left undecided already exists. Of the 147 privately held entries, 106 carry
  a DOI, arXiv identifier or ISBN; most of the other 41 are standards and
  regulations named only in the title.
- **[derived]** BibTeX comes first because it is the format in use and already
  binds each entry to its file. Matching by identifier covers most private
  copies, standards need their identifier read from the title, and an entry
  that matches no known record still has to be reachable on its own. Uploaded
  PDFs ([#546](https://github.com/pvliesdonk/scholar-mcp/issues/546)) are the
  nearest existing route into the same cache.
- **[derived]** Order inside the epic: the loader first, because every other
  feature reads what it loads and its open questions (the parser, the reload
  policy, `file` conventions) are the cheapest to settle. Then the paper fetch
  tools and the citekey lookup, which together are the user's first step:
  getting the PDF. Records that report a held copy, standard records, and
  download links follow; standards wait on how an entry names its standard
  without the title heuristic the epic rules out.
- **[evidenced: [#817](https://github.com/pvliesdonk/scholar-mcp/issues/817),
  [#814](https://github.com/pvliesdonk/scholar-mcp/issues/814) and
  [#818](https://github.com/pvliesdonk/scholar-mcp/issues/818)]** The
  release-candidate tests against a real library of about 1,360 entries found
  three gaps in "show identified documents on their records". A chapter or
  proceedings paper carrying its volume's ISBN marks the whole volume as
  held. Papers from venues that register no DOI (USENIX, NDSS, PMLR and
  similar) carry no identifier the library matches on. A standard the
  catalogue has no record of has nothing to attach to. **[derived]** The
  wrong mark is a defect in what 3.6 adds and ships with it; the other two
  need a design decision first. For #814 that decision is between a DBLP key
  the operator adds and a narrow title, author and year fallback marked as
  heuristic. The "never on titles" wording in the 3.6 notes generalised #785's
  standards ruling and was never decided for papers
  ([#826](https://github.com/pvliesdonk/scholar-mcp/issues/826)).
- **[stated: [#814 decision
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/814)]** Identifiers
  come first, and an identifier match always wins. When none matches, a narrow
  title, first-author and year fallback applies, and the record says whether
  its match is certain or heuristic: an exact identifier match is usually
  better than a heuristic one, and the agent must be able to tell them apart.
  No DBLP-key field for now: DBLP's API answers non-browser clients with a
  challenge page, so only the operator could look keys up.
  **[derived]** Matches are marked first (`get_paper`, `batch_resolve`);
  whether the fetch tools ever serve a heuristic match is a known unknown.
- **[stated: [#796 decision
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/796)]** Read
  CSL-JSON as well as BibTeX, with each item naming its document in a
  top-level `file` key written like BibTeX's, deliberately outside the CSL
  schema.

### Guidance for agents

- **[stated]** The guidance on using this server is a set of skills the
  server serves over MCP (SEP-2640): a core on research method and one per
  kind of source, each served only where its tools are exposed. The Claude
  Code plugin carries no copy, so that every client and every deployment
  receives the same ones
  ([#825](https://github.com/pvliesdonk/scholar-mcp/issues/825)). Its revision
  for the current server ([#824](https://github.com/pvliesdonk/scholar-mcp/issues/824))
  is a package of its own.
- **[stated]** The guidance goes beyond searching and reading: how to write
  a sentence from its source, how to check that written work says what its
  sources say, how to run research across several agents, and how to start,
  resume and update a research project. **[derived]** Two server changes
  back it: finding a string in a document's text, because only a mechanical
  match settles a quotation and many clients have no shell, and reporting
  which kinds of source a deployment reads in full, so a skill can say what
  can be checked there before a read fails.
- **[derived]** The skill carries judgement (which tool, which query shape,
  when a zero is real, how to share the Semantic Scholar budget), not
  parameter lists, which the generated tool reference already holds.
- **[derived]** It comes after the fixes it describes, because a skill
  written first would teach workarounds for defects that are about to go:
  #824 is blocked by the description and matching fixes under Hardening
  shipped tools. Serving it waits on the shared wiring upstream
  ([fastmcp-pvl-core#698](https://github.com/pvliesdonk/fastmcp-pvl-core/issues/698),
  [fastmcp-server-template#914](https://github.com/pvliesdonk/fastmcp-server-template/issues/914)),
  taken in through `copier update` rather than written here as drift.
- **[evidenced: milestone `063 workflow-skill` and [the 3.7 release
  notes](../releases/3.7.md)]** The skills and both server changes shipped in
  v3.7.0. One piece of guidance taught a broken parameter: the
  `scholar-papers` skill recommended `sort="citations"`, which Semantic
  Scholar's relevance search ignores. **[stated]** `search_papers` no longer
  takes `sort`, and the skill and the README no longer promise a citation
  order. **[stated]** `search_papers_bulk` delivers citation and date order
  over Semantic Scholar's bulk search, which costs one request per 1,000
  papers, and the skill teaches when to choose it
  ([#831](https://github.com/pvliesdonk/scholar-mcp/issues/831)); epic
  [#846](https://github.com/pvliesdonk/scholar-mcp/issues/846) closes with it.

### Searching the personal library

- **[stated]** Index the library's documents for full-text and semantic
  search, through a markdown-vault library that does not exist in that form
  yet. This reverses the exclusion of full-text search that epic #353
  carried; it is a separate epic,
  [#779](https://github.com/pvliesdonk/scholar-mcp/issues/779), and not part
  of the first library package.
- **[derived]** It comes after the library because search needs entries to
  search over, and because its machinery is external: refinement
  [#780](https://github.com/pvliesdonk/scholar-mcp/issues/780) waits on the
  markdown-vault library work
  ([markdown-vault-mcp#1436](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1436),
  [#2251](https://github.com/pvliesdonk/markdown-vault-mcp/issues/2251)).
  #357, passages from one identified document, moved under it.

### Standards discovery and use

- **[derived]** [Epic #412](https://github.com/pvliesdonk/scholar-mcp/issues/412)
  collects the standards story around identification, access, enrichment,
  citation, lifecycle, and cross-linking. Its former milestone mixed many
  independently useful capabilities; refinement
  [#417](https://github.com/pvliesdonk/scholar-mcp/issues/417) must find a
  release-sized next slice before any are committed to a package.
- **[evidenced: [#417 survey comment](https://github.com/pvliesdonk/scholar-mcp/issues/417)]**
  Most children predate the roadmap convention and were moved under the epic
  in bulk; its "Done when" repeats their categories rather than stating an
  outcome. **[stated]** The "Done when" is revisited inside the refinement
  rather than as a separate decision. **[derived]** Reliability comes first:
  two shipped behaviours are wrong today (the ETSI source fails, and replaced
  editions report `published`), so the first slice fixes what users see before
  adding sources.

- **[evidenced: milestone `v3.3.0 standards-reliability` and
  [the 3.3 release notes](../releases/3.3.md)]** The first standards slice
  shipped in v3.3.0: the ETSI fix, replaced-edition data for IETF, W3C, ETSI,
  NIST and the Relaton bodies, current-edition ranking, and the CEN table
  review. The research that ordered it is kept in the
  [ETSI](reference/etsi-standards-search.md) and
  [supersession](reference/standards-supersession-sources.md) references.

- **[derived]** The `040` slice left defects in what it shipped: joint
  ISO/IEC and IEEE bodies, deleted records in the sync status, W3C
  `supersedes`, ETSI deliverables on approval, search results cached past a
  sync, and no records for NIST white papers. They are the cheapest
  user-visible standards work left, so they go ahead of new sources; the
  epic's broader children stay with refinement
  [#417](https://github.com/pvliesdonk/scholar-mcp/issues/417).
- **[stated: [epic #412](https://github.com/pvliesdonk/scholar-mcp/issues/412)
  body, revised 2026-12-07]** The "Done when" is now an outcome: a researcher
  holding a reference to a standard, in whatever form its publisher, a joint
  committee or a national adoption writes it, or holding only a topic, gets
  the standard, whether it is current and what replaced it, its text where
  the publisher allows it, the regulations that call on it, and a citation
  entry. The earlier text listed the children's categories.
- **[evidenced: [#417 closing
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/417)]** Every
  clause has an issue behind it. **[derived]** The slices, in order:
  standards citations first, because citing is the half of "use" with
  nothing behind it and it waits on nothing; then identifier forms, whose
  joint-body key (#129) waits on the joint-body sync fix (#643) in `065`;
  then Common Criteria; new bodies one package each; regulations and
  lifecycle last, as the widest. **[stated]** #128 is rescoped: a bare IEEE
  P-project resolves to the standard it became, not to a draft. It stays
  backlog.

### Patent research workflows

- **[derived]** [Epic #413](https://github.com/pvliesdonk/scholar-mcp/issues/413)
  collects the patent story around discovery, document use, citations, status,
  and scholarly cross-links. Refinement
  [#418](https://github.com/pvliesdonk/scholar-mcp/issues/418) must identify a
  coherent package from its independently shippable children.
- **[evidenced: [#418 survey comment](https://github.com/pvliesdonk/scholar-mcp/issues/418)]**
  Against today's code the epic's "Done when" is met for bibliographic data
  and status, largely met for full text, partial for cross-links, and
  uncovered for citation output. **[derived]** The first slice therefore takes
  citation output and the cheap cross-links; new patent offices (USPTO, WIPO)
  are not needed for that outcome while EPO is the only source.
  **[stated]** The "Done when" is revisited inside the refinement.
- **[evidenced: [#701](https://github.com/pvliesdonk/scholar-mcp/issues/701)]**
  The survey's "largely met for full text" was wrong: `get_patent`'s claims
  and description had never returned text, because the parsers were written
  against a response shape OPS does not send. Fixed in
  [#702](https://github.com/pvliesdonk/scholar-mcp/pull/702), with real OPS
  responses as fixtures ([full-text reference](reference/epo-ops-fulltext.md)).
  **[derived]** Parsers written against hand-made fixtures have now failed
  this way three times (#371, #390, #701); a parser for a new OPS endpoint
  starts from a captured response.
- **[evidenced: PRs [#700](https://github.com/pvliesdonk/scholar-mcp/pull/700),
  [#703](https://github.com/pvliesdonk/scholar-mcp/pull/703),
  [#707](https://github.com/pvliesdonk/scholar-mcp/pull/707) and
  [#708](https://github.com/pvliesdonk/scholar-mcp/pull/708)]** The first slice
  covers citation output (biblatex, CSL-JSON and RIS patent entries), readable
  full text (Markdown claims and a paged description), and two cross-links
  from a patent's cited literature (books by ISBN, papers by arXiv
  identifier). **[stated]** A title-matched paper may be returned when it is
  marked unconfirmed, since an agent can deal with that; it is a `candidate`,
  never the `paper`. **[evidenced: milestone `v3.4.0 patent-citations`]** The
  slice shipped in v3.4.0.
- **[evidenced: [#736](https://github.com/pvliesdonk/scholar-mcp/issues/736)]**
  In the v3.4.0 release-candidate tests the title-candidate route produced no
  candidate on real German examiner citations: references carrying any URL
  are skipped, short-style title guesses fail the overlap check, and lookups
  stop at the first Semantic Scholar throttle. **[derived]** The route is safe
  but rarely useful until #736 is done; it belongs with the patent epic's
  second slice, not with a standalone fix.
- **[stated: [epic #413](https://github.com/pvliesdonk/scholar-mcp/issues/413)
  body, revised 2026-12-07]** The "Done when" names legal status instead of
  "relevant status", the scholarly works each patent cites or is cited by, and
  drops "each supported patent source", which was trivially met while EPO is
  the only source. **[stated]** WIPO PATENTSCOPE (#51) and patent
  monitoring (#52) are not planned; a USPTO source (#45) stays as an idea
  outside the epic.
- **[evidenced: [#418 closing
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/418)]** US
  patents are covered through EPO: search, bibliographic data and legal
  events come back, claims and description do not, and `fetch_patent_pdf`
  returns the whole document, which converts to readable claims.
  **[derived]** The second slice is patent cross-links: #736, then #60 if
  research [#894](https://github.com/pvliesdonk/scholar-mcp/issues/894) finds
  that OpenAlex links patents to papers, with #56 and #577 on the same EPO
  client. #894 goes first because its answer decides whether #60 exists.

### Book and chapter resolution

- **[derived]** [Epic #414](https://github.com/pvliesdonk/scholar-mcp/issues/414)
  collects the book story around edition and chapter identity, enrichment,
  availability, previews, citations, and reusable assets. Refinement
  [#419](https://github.com/pvliesdonk/scholar-mcp/issues/419) must identify a
  coherent package without pulling unrelated maintenance into the story.
- **[evidenced: [#419 survey comment](https://github.com/pvliesdonk/scholar-mcp/issues/419)]**
  Most of the April book work shipped in PR #118 and PR #119, whose issues were
  left open because only the first issue after `Closes` was closed. What
  remains is chapter citation: chapter records that carry their parent book,
  CrossRef chapter metadata, and a chapter entry type in citation output.
- **[stated]** The epic's "Done when" stays frozen. The refinement records its
  shortfall in backlog features instead of rewriting it: free-text citation to
  an edition or work ([#746](https://github.com/pvliesdonk/scholar-mcp/issues/746))
  and when resolution returns an edition rather than the work
  ([#747](https://github.com/pvliesdonk/scholar-mcp/issues/747)). The third gap,
  "across the supported book sources", has no feature; see Known unknowns.
- **[derived]** Chapter citation depends on CrossRef, not on the citation
  parser. `generate_citations` resolves its inputs as Semantic Scholar papers,
  so the parent book, editors and pages an `@incollection` entry needs can only
  come from a CrossRef book-chapter record. #593 is blocked by #67, and #67 by
  the field research in [#742](https://github.com/pvliesdonk/scholar-mcp/issues/742),
  because what CrossRef populates reliably decides what the entry can name. The
  parser line (#737, then #64's `parent_book`, then the table-of-contents match)
  runs alongside and improves patent references and `batch_resolve`.
- **[evidenced: `src/scholar_mcp/_access_links.py` and
  [#142](https://github.com/pvliesdonk/scholar-mcp/issues/142), 2026-11-23]**
  Checked for blockers outside the epic: none. Access links already read the
  raw `crossref_metadata`, and the standards backlog proposes reading its
  title, so the chapter mapping must add to that key, not reshape it.
  **[derived]** Judging by its issue titles, package `065` touches neither
  CrossRef nor the chapter parser.
- **[stated: [epic #414](https://github.com/pvliesdonk/scholar-mcp/issues/414)
  body, revised 2026-12-07]** The "Done when" was revised after all, at the
  maintainer's decision in refinement #419: a citation "as an identifier or as
  text", the edition or work "and told which", a citation entry "of the right
  type", and no "across the supported book sources", which no test defined.
  This replaces the earlier entry that kept it frozen.
- **[evidenced: [#419 closing
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/419)]** The slices
  are chapter citations 2 (#770, #769, #768, #762, #753, #763, #756), then
  books from text (#747, then #746). **[derived]** Chapter citations come
  first because three of them are citations that come out wrong without
  notice. Books from text waits on a design pass on #747, since what
  resolution returns decides what #746 can promise. #770, #762 and #763 change
  citation output, as #891 and #89 do; #768 and #769 change the patent
  reference parser, as #736 does. That is a merge-order concern, not a
  dependency.

### Structural health

- **[evidenced: [epic #234](https://github.com/pvliesdonk/scholar-mcp/issues/234)]**
  The diff gate prevents new structural debt while existing findings are
  removed independently. The direction is complete when the whole-tree
  exemption can be removed; refinement
  [#416](https://github.com/pvliesdonk/scholar-mcp/issues/416) checks that the
  recorded children still cover that outcome.
- **[evidenced: [#416 closing
  comment](https://github.com/pvliesdonk/scholar-mcp/issues/416)]** They do,
  with one addition: [#895](https://github.com/pvliesdonk/scholar-mcp/issues/895)
  switches on the whole-tree assertion once the other children are done.
  **[stated]** Too-many-arguments findings are refactored, not ignored, at
  low priority; findings in `tests/` get a justified `# noqa` per line, not a
  blanket ignore. **[derived]** The structural children belong to no
  package.
- **[evidenced: [#688](https://github.com/pvliesdonk/scholar-mcp/issues/688)]**
  Every `src/` function at SonarQube cognitive complexity 22 or more was split,
  one module per PR, each checked against the previous code on real data.
  **[derived]** Functions at 16 to 21 stay until a change touches them, as
  #688 proposed.

## Packages

- **[stated] [065 followups](https://github.com/pvliesdonk/scholar-mcp/milestone/27)
  (minor):** the `040` standards follow-ups, the standards matching defect the
  3.6 release-candidate tests found, and defects and small gaps in shipped
  tools found since, among them the EPO server error that reaches the model
  as a generic fault ([#893](https://github.com/pvliesdonk/scholar-mcp/issues/893)).
- **[derived] [066 lookup-under-throttle](https://github.com/pvliesdonk/scholar-mcp/milestone/32)
  (minor), [067 openalex-first](https://github.com/pvliesdonk/scholar-mcp/milestone/33)
  (minor) and [068 paper-search](https://github.com/pvliesdonk/scholar-mcp/milestone/34)
  (minor):** epic #920. **[stated]** They come ahead of every existing
  package. **[derived]**
  `066` meets the Done when's first clause for lookups while leaving S2 first,
  and gives the S2-only tools an outcome to act on. `067` flips the default to
  OpenAlex only once parity, the S2 augmenter and the override exist, so no cut
  ships the flip without them. `068` comes last, because search spends
  OpenAlex credits and waits on budget tracking.
- **[stated] [070 chapter-citations-2](https://github.com/pvliesdonk/scholar-mcp/milestone/29)
  (minor):** the books epic's chapter slice. **[derived]** It leads because
  three of its members are citations that come out wrong without notice, and
  none waits on anything.
- **[stated] [080 standards-citations](https://github.com/pvliesdonk/scholar-mcp/milestone/30)
  (minor):** citing a standard. **[derived]** Small, waits on nothing, and
  gives the standards epic's "use" half its missing piece.
- **[stated] [090 library-matching](https://github.com/pvliesdonk/scholar-mcp/milestone/31)
  (minor):** library entries reaching the records they hold: the heuristic
  title fallback for papers without identifiers, CSL-JSON, standards and
  books answered from the library. **[derived]** It comes third because #814
  waited on a decision, now taken.
- **[stated]** After these, in order and without milestones: patent
  cross-links; standards identifier forms; Common Criteria; new standards
  bodies, one package each; regulations and lifecycle; books from text.
  **[derived]** The order rests on the edges that carry information: #894
  decides whether #60 exists, #643 unblocks #129, and #747's design pass
  decides what #746 can promise. Research
  [#863](https://github.com/pvliesdonk/scholar-mcp/issues/863), whether PDF
  conversions lose text, is worth running before `070`: a yes is a silent
  failure, which goes to the current package.

Do not copy item lists or progress here. An issue with no milestone is
backlog; commit it to a package when it should ship in that cut.

## Known unknowns

- **[derived] Does the patent epic need a second slice, and which?** Resolved
  by refinement [#418](https://github.com/pvliesdonk/scholar-mcp/issues/418):
  patent cross-links (see Patent research workflows). The revised "Done when"
  names legal status, which settles the EP Register question; #47 was closed
  as not planned.
- **[derived] Does OpenAlex link patents to the papers they cite?** Resolved
  by research [#894](https://github.com/pvliesdonk/scholar-mcp/issues/894)
  (one hour); the answer decides whether #60 is built.
- **[derived] Do the server's PDF conversions drop or truncate text?**
  Resolved by research [#863](https://github.com/pvliesdonk/scholar-mcp/issues/863)
  (half a day). A yes makes conversion completeness something the server
  reports.

- **[derived] What do the standards, patent and books epics promise once
  their "Done when" is rewritten?** Resolved: refinements
  [#417](https://github.com/pvliesdonk/scholar-mcp/issues/417),
  [#418](https://github.com/pvliesdonk/scholar-mcp/issues/418) and
  [#419](https://github.com/pvliesdonk/scholar-mcp/issues/419) rewrote all
  three, the last dropping "across the supported book sources".
- **[derived] Do Zotero's BibTeX and CSL-JSON exports carry file paths the
  library can bind to?** Resolved. **[evidenced:
  `docs/use/organise-your-library.md` and the
  [#796](https://github.com/pvliesdonk/scholar-mcp/issues/796) comments]**
  Zotero and Better BibTeX write each attachment's path in BibTeX's `file`
  field. Zotero's CSL-JSON export names no file's location, which is why
  CSL-JSON support needs a `file` key of its own.
- **[derived] How does a library entry name its standard, and mark itself as
  a preview?** Resolved by
  [#785](https://github.com/pvliesdonk/scholar-mcp/issues/785). **[evidenced:
  `docs/use/personal-library.md`]** The entry's `number` holds the
  identifier as `get_standard` reports it, and the keyword `preview` marks a
  preview.
- **[derived] How does a library entry without a DOI or arXiv identifier
  reach its paper record: a DBLP key the operator adds, or a title, author
  and year fallback marked as heuristic?** Resolved by the maintainer's
  decision on [#814](https://github.com/pvliesdonk/scholar-mcp/issues/814),
  whose comments hold the measurements for both. **[stated]** The title
  fallback, marked heuristic; no DBLP key for now.
- **[derived] Should the paper fetch tools ever serve a library copy found
  by the heuristic match?** A wrong mark is a wrong hint; a wrong copy is the
  wrong document. Nothing planned answers it; #814 marks matches only, and not
  knowing does not change `090`.
- **[evidenced: [markdown-vault-mcp#1436](https://github.com/pvliesdonk/markdown-vault-mcp/issues/1436)]
  When can Scholar MCP consume the markdown-vault library?** That repository's
  library refinement resolves it; library search
  ([#779](https://github.com/pvliesdonk/scholar-mcp/issues/779)) waits on the
  answer, the first library package does not.
- **[evidenced: [#234](https://github.com/pvliesdonk/scholar-mcp/issues/234)]
  Do the recorded structural children still cover removal of the exemption?**
  Resolved by refinement
  [#416](https://github.com/pvliesdonk/scholar-mcp/issues/416): yes, with
  #895 added. It proceeds independently of the package sequence.

- **[derived] What shape does the provider registry take: how capabilities
  are declared, how keys and budgets select the main source, and when a
  second source augments rather than replaces?** Resolved:
  [Providers](providers.md), approved in
  [#932](https://github.com/pvliesdonk/scholar-mcp/issues/932).

## Revisions

- **2026-12-10 — [stated] the generalisation and the prepaid budget;
  [evidenced] the design; [derived] the order argument:** The provider
  registry design was approved (#932). Refinement #921 cut the core and
  advanced layers of #920 into features. References, citing works and authors
  from OpenAlex stay unfiled, because the Done when does not need them.

- **2026-12-10 — [stated] the direction; [evidenced] the research verdict:**
  Added "Paper lookup beyond Semantic Scholar" for epic #920, widened on
  2026-12-09 from coverage gaps to availability. Research #926 closed with
  OpenAlex able to serve the core layer given a key. The maintainer chose a
  provider registry as the shape, designed in #930 before refinement #921.
  The "Reliable base" line on keeping S2 resilience on the live API path
  still holds: the registry adds sources, it does not bring back an offline
  S2 store.

- **2026-12-07 — [stated] the decisions and packaging; [evidenced] the
  closing comments; [derived] the order argument:** v3.6.0 and v3.7.0 shipped
  `062 personal-library` and `063 workflow-skill`, so both left the package
  list, and the hold that kept every package behind `063` lapsed. A triage of
  all open issues and the refinements of #412 (#417), #413 (#418), #414
  (#419) and #234 (#416) followed. The three story epics' "Done when" were
  rewritten as outcomes at the maintainer's decision, including the books
  one this index had recorded as frozen. New packages `070
  chapter-citations-2`, `080 standards-citations` and `090 library-matching`
  follow `065`, now named `065 followups`; later slices are ordered here
  without milestones. #814 was decided for a heuristic title fallback. New
  issues: #891 (citing a standard), #887–#890 (new bodies), #893 (EPO server
  errors, in `065`), #894 (research), #895 (clean-tree assertion). Closed as
  not planned or done: #47, #51, #52, #417, #418, #419, #416, #680. The EPO
  `ta all` probe was recorded in the [CQL reference](reference/epo-ops-cql.md).

- **2026-12-06 (pvl-core 10.4.0) — [evidenced: the `pyproject.toml` floor and
  fastmcp-pvl-core#707]:** pvl-core 10.4.0 shipped the `deployment` block
  and the extra blocks of `get_server_info`, so `063` no longer waits on
  them. The `063` entry under Packages drops that wait.

- **2026-12-06 (later) — [stated] the scope; [evidenced: the issues'
  blocked-by links] the blockers; [derived] the rest:** At the
  maintainer's decision `063 workflow-skill` was widened from the skill's
  revision and serving to further skill work: writing a sentence from its
  source in the core skill (#860), checking that written work says what its
  sources say (#857), research run by several agents (#861), and starting,
  resuming and updating a research project (#862). It also takes two server
  changes: finding a string in a document's text (#859), and reporting which
  kinds of source a deployment reads in full (#858). #858 is blocked by
  [fastmcp-pvl-core#706](https://github.com/pvliesdonk/fastmcp-pvl-core/issues/706),
  and #862 by #858.

- **2026-12-06 — [stated] packaging; [evidenced] the findings; [derived] the
  rest:** The 3.6.0-rc.1 tests filed #814–#825. At the maintainer's request
  `062` takes the defects that mislead the model and fit one pull request,
  plus a release-notes correction (#826). A new `063 workflow-skill` takes
  the skill's revision and serving (#824, #825); #819 and #823 joined it as
  the fixes the skill describes. #820 joined `065`. #814, #817 and #818 were
  linked under #353, #820 and #821 under #412. #824 is blocked by the fixes
  it describes, and #825 by the upstream wiring. Two library unknowns
  are now resolved (Zotero file paths, how an entry names its standard), the
  #796 CSL-JSON decision is recorded, and #814's matching choice is a new
  unknown.

- **2026-12-04 — [derived] refinement of #353 (#781):** #354 became the BibTeX
  loader, #355 paper and book records that report a held copy, and #356
  download links for any PDF the server holds. New: #783 (the paper fetch
  tools use the library copy), #784 (find an entry by citekey or fields) and
  #785 (standard records). The deployed server reaches the folder through a
  read-only mount, documented by #354; missing and non-PDF files are reported
  by #354 and #784. **[stated]** All six features are in `062`.

- **2026-12-04 — [stated] direction and packaging; [evidenced] the rest:**
  v3.5.0 shipped `060 book-chapters`, so it left the package list. At the
  maintainer's request the corpus direction became the personal library: a
  bibliography-described folder of hand-obtained documents read as a cache tier,
  with licence questions left to the operator. `070 corpus foundations`
  became `062 personal-library`, ahead of `065`. Full-text and semantic search
  over the library, which epic #353 had ruled out, became epic #779; #357
  moved under it. New refinement issues #781 and #780 re-refine #353 and
  refine #779.

- **2026-11-23 — [stated] scope and "Done when"; [derived] order:** the `060`
  refinement narrowed #64 to filling `parent_book` and #67 to the DOI-based
  chapter mapping. It split out #743, #744 and #745 (kept in `060`), filed
  the research spike #742, and moved #593's blocker from #64 to #67. The books
  "Done when" stays frozen; its gaps became backlog features #746 and #747
  plus one known unknown.

- **2026-11-23 — [stated] packaging; [evidenced] the rest:** v3.4.0 shipped
  `050 patent-citations`, so it left the package list. At the maintainer's
  request `060` gained #737 and #699, and a new `065 standards-followups`
  takes six standards defects and gaps from `040`. A triage linked the
  orphaned standards, patent and chapter issues to their epics and closed two
  structural-debt issues the 3.4 refactors resolved (#237, #240). The patent
  direction records that title candidates rarely reach real citations (#736).

- **2026-11-21 — [evidenced] what shipped; [stated] scope; [derived] the
  rest:** `030 agent-fetched-pdfs` and `040 standards-reliability` shipped in
  v3.2.0 and v3.3.0 and left the package list; their directions now record
  them as delivered. The `050 patent-citations` children are done, ahead of
  its cut: the patent direction records what the slice covers and that the
  #418 survey's full-text reading was wrong (#701). At the maintainer's
  request `050` also carried #688 and #706. A known unknown now asks whether
  the patent epic needs a second slice.

- **2026-11-15 (later) — [stated] the decision; [evidenced] the finding:**
  #641 was diagnosed on the frozen `main` branch. The maintainer chose to move
  the Relaton sync and live lookup to `v2`, which carries current data and
  names each replacement under `obsoletedBy`.

- **2026-11-15 — [stated] the decision; [derived] the rest:**
  The maintainer chose to keep the live fetchers (#120's proposal) and to make
  `superseded_by` a list. Splitting #592 found two more sources than the three
  #120 compared: ETSI, whose rows already mark replaced editions, and the ISO
  Relaton sync, which reads every ISO record as `published` because the dump
  nests the stage it reads (#641).

- **2026-11-14 — [evidenced: [supersession reference](reference/standards-supersession-sources.md)]; [derived] the rest:**
  Research [#120](https://github.com/pvliesdonk/scholar-mcp/issues/120)
  compared the Relaton dumps with the live sources for IETF, NIST and W3C.
  The premise that three Tier 1 fetchers are broken no longer holds: all three
  return records today. What they lack is replacement data, which is
  [#592](https://github.com/pvliesdonk/scholar-mcp/issues/592). That data
  sits in datatracker's `obs` relations and the IETF dump, in CSRC's
  publications export (not in the NIST dump or the MODS file the fetcher
  reads), and in the W3C API (not in the W3C dump). Migrating to the dumps
  would gain IETF only, and their licence terms are unknown. The proposal is
  to keep the live fetchers; the maintainer decides. Within the one-day
  appetite.

- **2026-11-13 — [evidenced: [ETSI reference](reference/etsi-standards-search.md)]; [derived] the rest:**
  Research [#454](https://github.com/pvliesdonk/scholar-mcp/issues/454)
  found that ETSI serves its catalogue from `custom/standardssearch/data.php`,
  in the row shape the ETSI client already reads. The fix is filed as
  [#624](https://github.com/pvliesdonk/scholar-mcp/issues/624) in
  `040 standards-reliability`. The same rows mark replaced editions, so ETSI's
  share of [#592](https://github.com/pvliesdonk/scholar-mcp/issues/592) needs
  no new source. For ETSI, relaton-data-etsi is generated from this same
  endpoint, which narrows what [#120](https://github.com/pvliesdonk/scholar-mcp/issues/120)
  has to decide.

- **2026-11-09 — [stated] decision; [derived] the rest:** The maintainer
  decided that uploaded PDFs join the shared cache, like PDFs the server
  fetches itself, which resolves the known unknown on caching licensed full
  text. #546 is built as one feature in `030 agent-fetched-pdfs`; an inline
  base64 route was declined
  ([#597](https://github.com/pvliesdonk/scholar-mcp/issues/597)).

- **2026-11-08 — [stated] decisions; [derived] the rest:** Surveyed the
  April-era children of the standards, patent, and books epics against the
  code. At the maintainer's instruction: closed three as already shipped and
  four as not planned, moved two structural issues and the harmonised-table
  chore out of the epics, and committed a first slice of each epic to
  `040 standards-reliability`, `050 patent-citations` and `060 book-chapters`.
  The epics' "Done when" criteria were written over the existing children;
  each refinement issue now carries their revisit. The surveys live in the
  refinement issues' comments.

- **2026-11-08 — [stated] package order; [derived] the rest:** Hardening
  shipped in v3.1.2, so `015 hardening` left the list. Corpus foundations moved
  from `020` to `070`, behind `030 agent-fetched-pdfs`, at the maintainer's
  request: `docs/design/operator-corpus.md`, which the epic, its children and
  this index cited, was never committed. The corpus direction no longer cites
  it as evidence.

- **2026-11-05 — [stated] package order; [derived] the rest:** Access links
  shipped in v3.1.0, so its package left the list and the direction now
  records it as delivered. Added `015 hardening` ahead of corpus foundations
  and `030 agent-fetched-pdfs` after it, both at the maintainer's request.
  The v3.1.1 patch cut had stamped and closed the corpus-foundations
  milestone although none of its items shipped; it was reopened and renamed
  back to `020 corpus foundations`. Backlog issues titled `feat` moved from the
  legacy `enhancement` label to the form label `feature`.

- **2026-11-02 — [stated]:** Added the library access routes direction (epic
  [#538](https://github.com/pvliesdonk/scholar-mcp/issues/538)) and its
  package, `010 access-links`, ahead of corpus foundations at the
  maintainer's request. Dropped `010 stabilization` from the package list:
  that milestone is closed.

- **2026-09-22 — [evidenced: [#406](https://github.com/pvliesdonk/scholar-mcp/issues/406)
  and [ADR 0001](../decisions/0001-do-not-build-an-offline-semantic-scholar-store.md)]:**
  Recorded the maintainer's no-go decision on an offline Semantic Scholar
  store. Live API pacing and deferred jobs remain the chosen resilience path.
- **2026-09-12 — [derived]:** Adopted the v8.2 roadmapping convention. Kept
  only the stabilization and corpus-foundation cuts as packages; converted the
  broader standards, patents, books, and structural buckets into story epics
  with backlog children because each theme exceeded one credible release cut.

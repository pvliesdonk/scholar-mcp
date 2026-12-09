---
type: Reference
title: Replaced-edition data for IETF, NIST and W3C
description: Where IETF, NIST and W3C publish that a document was replaced or withdrawn, in their live services and in the Relaton data dumps, and how far each source covers it.
subject_version: "datatracker API v1, CSRC pubs-export, NIST-Tech-Pubs release Oct2026, api.w3.org, relaton-data-{ietf,nist,w3c} as of 2026-11-13"
valid_for: "these services and dumps as served in November 2026"
generated:
  by: process:researching-references
  at: 2026-11-14T18:30:00+01:00
stale_after: 2027-05-14T18:30:00+01:00
verified:
  - by: process:researching-references
    at: 2026-11-14T18:30:00+01:00
status: draft
sources:
  - id: relaton-data-ietf
    title: relaton-data-ietf README and data/rfc*.yaml
    resource: https://github.com/relaton/relaton-data-ietf
    accessed: 2026-11-14
  - id: relaton-data-nist
    title: relaton-data-nist at d85f80238138ad7561ff18731cf584c26711ca4e
    resource: https://github.com/relaton/relaton-data-nist/tree/d85f80238138ad7561ff18731cf584c26711ca4e
    accessed: 2026-11-14
  - id: relaton-data-w3c
    title: relaton-data-w3c at 57329d53b3860f1d64c1a266a637eb8ad06ea3e6
    resource: https://github.com/relaton/relaton-data-w3c/tree/57329d53b3860f1d64c1a266a637eb8ad06ea3e6
    accessed: 2026-11-14
  - id: relaton-data-nist-old
    title: ietf-tools/relaton-data-nist commit history
    resource: https://github.com/ietf-tools/relaton-data-nist/commits
    accessed: 2026-11-14
  - id: relaton-nist-pubs-export
    title: relaton-nist PubsExport (lib/relaton_nist/pubs_export.rb)
    resource: https://github.com/relaton/relaton-nist/blob/main/lib/relaton_nist/pubs_export.rb
    accessed: 2026-11-14
  - id: csrc-pubs-export
    title: CSRC publications export (pubs-export.zip)
    resource: https://csrc.nist.gov/CSRC/media/feeds/metanorma/pubs-export.zip
    accessed: 2026-11-15
  - id: nist-tech-pubs
    title: usnistgov/NIST-Tech-Pubs release Oct2026, allrecords-MODS.xml
    resource: https://github.com/usnistgov/NIST-Tech-Pubs/releases/tag/Oct2026
    accessed: 2026-11-14
  - id: datatracker-api
    title: IETF datatracker API v1, doc/document and doc/relateddocument
    resource: https://datatracker.ietf.org/api/v1/doc/relateddocument/
    accessed: 2026-11-14
  - id: w3c-api
    title: W3C API, specifications and versions
    resource: https://api.w3.org/specifications/html401
    accessed: 2026-11-14
---

# Replaced-edition data for IETF, NIST and W3C

Research #120 asked whether the Relaton data dumps should replace this
project's live fetchers for the Tier 1 bodies. The question that mattered
for the `040 standards-reliability` package is narrower: where does each
body say that a document was replaced or withdrawn (#592)? This page records,
for IETF, NIST and W3C, what the live services and the Relaton dumps carry.
ETSI has its own page, [ETSI standards search data endpoint](etsi-standards-search.md).

## Scope

- Covers: supersession and withdrawal data for RFCs, NIST publications and
  W3C specifications, in the services the fetchers call today and in the
  Relaton dumps, plus each dump's freshness.
- Does not cover: titles, authors and the other bibliographic fields, the
  Relaton dumps for ISO, IEC and IEEE (already synced, see
  [Relaton bibitem titles](relaton-titles.md)), or how the project should
  model a replacement (it holds `superseded_by` as a list of identifiers,
  #637).
- Depended on by: #592 (replaced editions report `published`). No code reads
  these sources for supersession yet; the pins below cover how the fetchers
  read status and dates.

## Claims

### What the project's fetchers return today

- The live NIST fetcher returns a record for
  `_NISTFetcher.get("NIST SP 800-53 Rev. 4")` and `_NISTFetcher.get("FIPS 186-4")`
  with no replacement listed, although both are withdrawn, and both report
  `status: "published"`. [observed: the NIST fetcher called with a bare
  `httpx.AsyncClient`, 2026-11-14]
- `_W3CFetcher` follows a specification's `superseded-by` link, one more
  request only when the link is present, and lists the replacements under the
  identifier `get()` accepts: Web Forms 2.0 reports `superseded` by `HTML5`,
  the 1999 RDF syntax by six RDF 1.0 and 1.1 documents. A replacement outranks
  the latest version's status (Web Forms 2.0's is `Working Draft`), and a
  failed lookup raises. HTML 4.01, Retired with no link, reports `superseded`
  with an empty list. [observed: `StandardsClient.get_with_failures` called
  live, and each of the 39 distinct replacements fetched through it,
  2026-11-15] [pins: tests/test_standards_client.py::test_w3c_get_replaced_spec_lists_its_replacement, tests/test_standards_client.py::test_w3c_get_without_replacement_link_makes_no_second_request, tests/test_standards_client.py::test_w3c_get_raises_when_replacement_lookup_fails, tests/test_standards_client.py::test_w3c_identifiers_from_a_real_collection]
- `_W3CFetcher` follows a specification's `supersedes` link the same way,
  one more request only when the link is present, and lists the replaced
  specifications in `supersedes`: HTML5 reports `web-forms-2` and `Window`.
  A failed lookup raises. [observed: `_W3CFetcher.get("HTML5")` against
  recorded API answers, 2026-12-09]
  [pins: tests/test_standards_client.py::test_w3c_get_lists_the_specifications_it_replaced]
- `_IETFFetcher` asks datatracker for the `obs` relations of every RFC it
  returns, in one request per lookup or search. RFC 2616 reports
  `superseded` with `superseded_by` RFC 7230 to 7235, and RFC 2246, which is
  also Historic, reports `superseded` by RFC 4346: a replacement outranks the
  Historic level. A failed lookup raises rather than report `published`.
  [observed: the fetcher called live, 2026-11-15] [pins: tests/test_standards_client.py::test_ietf_get_obsoleted_rfc_lists_replacements, tests/test_standards_client.py::test_ietf_get_obsoleted_historic_rfc_is_superseded, tests/test_standards_client.py::test_ietf_search_looks_up_replacements_in_one_request, tests/test_standards_client.py::test_ietf_get_raises_when_obsoleted_by_lookup_fails]
- The W3C record takes its status from the `title` of
  `_links.latest-version`, so HTML 4.01 reports `superseded`, and its
  publication date from the end of that link's `href`. [observed, as above]
  [source: w3c-api] [pins: tests/test_standards_client.py::test_normalize_w3c_status_from_latest_version, tests/test_standards_client.py::test_normalize_w3c_reads_api_shape]
- The W3C record's `url` and `full_text_url` are the document at
  `www.w3.org/TR/` (the API's `shortlink`, or one built from the short name).
  Its `identifier` is the name the resolver knows (`WCAG 2.1`) or W3C's short
  name (`html401`), and `get()` finds a record by the identifier `search()`
  gave it. [observed, as above] [pins: tests/test_standards_client.py::test_normalize_w3c_mapped_shortname_keeps_resolver_name, tests/test_standards_client.py::test_normalize_w3c_no_shortlink_falls_back_to_tr, tests/test_standards_client.py::test_w3c_search_identifier_round_trips_through_get]
- The datatracker document object has no `pub_date` for an RFC, and its
  `std_level` is a URI (`/api/v1/name/stdlevelname/hist/`), not a label.
  [observed: `datatracker.ietf.org/api/v1/doc/document/rfc2616/`, 2026-11-14]
  The IETF record takes its status from the URI's last segment, so a historic
  RFC such as RFC 2246 reports `withdrawn`. [observed, as above] [pins: tests/test_standards_client.py::test_ietf_get_historic_rfc_is_withdrawn]
- The IETF record's `published_date` (`1999-06` for RFC 2616, `2022-06` for
  RFC 9110) comes from the document's `published_rfc` event, fetched in one
  `docevent` request per lookup or search. When that request fails the record
  is kept without a date. [observed, as above] [pins: tests/test_standards_client.py::test_ietf_search_looks_up_dates_in_one_request, tests/test_standards_client.py::test_ietf_get_keeps_record_when_date_lookup_fails]
- datatracker names documents without zero padding (`rfc793`, `bcp47`); a
  request for `rfc0793` finds nothing. [observed:
  `datatracker.ietf.org/api/v1/doc/document/?name=rfc793`, 2026-11-14] [pins: tests/test_standards_client.py::test_ietf_get_asks_for_unpadded_name]

### IETF

- datatracker lists the RFCs that obsolete a given RFC at
  `/api/v1/doc/relateddocument/?target__name=rfc2616&relationship=obs`. Each
  object's `source` is the obsoleting document. For RFC 2616 it returned RFC
  7230 to 7235. [observed, 2026-11-14] [source: datatracker-api]
- The same endpoint takes `target__name__in=rfc2616,rfc2246,rfc9110` and
  answers for all of them at once. Its page size is capped at 1000 (`limit`
  above that answers 1000). The endpoint rejects a filter on the source's
  name. No obsoleting source seen was an Internet-Draft, and the unpublished
  `draft-ietf-httpbis-rfc6265bis` has no `obs` row against RFC 6265.
  [observed, 2026-11-15] [unverified] That drafts never carry `obs` relations
  is not documented, so the fetcher keeps only `rfcN` sources.
  [pins: tests/test_standards_client.py::test_group_obsoleting_rfcs_skips_non_rfc_sources]
- relaton-data-ietf carries the same fact in each record as
  `relation: - type: obsoletedBy`, and a `status.stage` that is the RFC's
  standards level (`DRAFT STANDARD`, `HISTORIC`). On four samples the
  obsoleting RFCs match datatracker exactly: RFC 2616 (7230 to 7235), RFC 793
  (9293), RFC 2246 (4346), RFC 7230 (9110, 9112). [observed:
  `data/rfc{2616,793,2246,7230}.yaml` and the datatracker query above,
  2026-11-14] [source: relaton-data-ietf]
- relaton-data-ietf is rebuilt daily (commits on 2026-11-11, 12 and 13). Its
  index lists 181,733 records, Internet-Drafts included. [observed: commit
  history and `index-v2.yaml`, 2026-11-14] [source: relaton-data-ietf]

### NIST

- The active NIST dump is `relaton/relaton-data-nist` (default branch `v2`,
  daily commits). `ietf-tools/relaton-data-nist`, the repository #120 links,
  had its last data commit on 2023-07-19. [source: relaton-data-nist]
  [source: relaton-data-nist-old]
- relaton-data-nist does not mark a final publication as withdrawn or
  replaced. Of 20,299 records, 315 carry a `status`, all `draft-public`. Its
  relations are `updates` (139), `editionOf` (34), `updatedBy` (4) and
  `obsoletes` (1). There is no `obsoletedBy`. The records for SP 800-53 Rev. 4
  and FIPS 186-4 carry no status and no relation. [observed: `grep` over a
  depth-1 clone of `data/`, 2026-11-14]
- The NIST-Tech-Pubs MODS file, which `_NISTFetcher` downloads, is no better.
  Of 20,399 records, 4 have `relatedItem type="succeeding"` and 139
  `type="preceding"`. 61 `note` lines say "Superseded by" in free text. The SP
  800-53 Rev. 4 record has only a `series` related item and no such note. [observed: `grep` over
  `allrecords-MODS.xml` from release `Oct2026`, 2026-11-14]
  [source: nist-tech-pubs]
- CSRC's publications export does carry it. Each of its 942 entries has
  `status` (`final` or `draft-public`), `substage` (`active`, `withdrawn` or
  `retired`), `superseded-by` and `supersedes` (lists of `{uri,
  docidentifier}`) and `obsoleted-date`. FIPS 186-4 is `withdrawn`, superseded
  by FIPS 186-5, obsoleted 2024-02-03. [observed: `pubs-export.json`,
  `Last-Modified` 2026-11-13, 2026-11-14] [source: csrc-pubs-export]
  relaton-nist's `main` branch has a reader for this export (`PubsExport`);
  where relaton-nist calls it was not traced. [source: relaton-nist-pubs-export]
- The export has three limits. It covers only CSRC's publications, 942
  entries against about 20,000 in MODS. It writes identifiers as `SP 800-53
  Rev. 4` and `FIPS 186-4`, without the `NIST` prefix. And it lists one entry
  per update, so `SP 800-53 Rev. 4` appears four times, three of them
  "superseded" by its own later updates (`.../r4/upd1/final`). Only the entry
  whose `superseded-by` points at a different `docidentifier` (`SP 800-53
  Rev. 5`) records the replacement. [observed, as above]
- The export downloads from
  `https://csrc.nist.gov/CSRC/media/feeds/metanorma/pubs-export.zip`, a
  120 KB zip holding one file, `pubs-export.json` (1.5 MB). Its series are
  `nist-sp` (785 entries), `nist-fips` (72) and `csrc-white-paper` (85).
  [observed: download, `Last-Modified` 2026-11-14, 2026-11-15]
  [pins: tests/test_standards_client.py::test_nist_export_failure_raises_and_caches_nothing]
- Grouped by `docidentifier`, the 621 final entries name 553 publications:
  300 with only `active` entries, 234 with only `withdrawn` ones, and 19
  mixed. In a mixed group the newest entry by `published-date` is the
  current one: FIPS 197's 2001 entry is `withdrawn`, its 2023 entry `active`.
  FIPS 140-2 is the one group whose newest entry is `active` while an entry
  names a different publication, FIPS 140-3, in `superseded-by`. A draft's
  `withdrawn` marks the end of its comment period, not a withdrawn
  publication. [observed: `pubs-export.json`, 2026-11-15]
  [pins: tests/test_standards_client.py::test_nist_get_reports_csrc_withdrawal_and_replacement]
- 180 groups name 187 different publications as replacements: 164 in the
  SP series, 21 FIPS, `IR 7298` (FIPS 39's) and `CSWP 39upd1`. [observed, as
  above]
- Spelled with `NIST SP` for `SP`, 409 of the 505 final SP and FIPS
  identifiers equal a catalogue identifier that `_parse_nist_mods` derives
  from release Oct2026, case-insensitively, and none matches two. Of the 231
  withdrawn or replaced ones, 179 match. 7 are spelled differently in MODS
  (`SP 800-57 Part 1 Rev. 4` is `800-57pt1r4`, `SP 800-160 Vol. 1` is
  `800-160v1`). 45 have no MODS record at all, among them the 2005 SP 800-53,
  FIPS 46-3, FIPS 180-2 and FIPS 201. [observed: both files, 2026-11-15]
- MODS writes an SP's part, volume, version or single-digit edition into
  the series `partNumber`, in more than one way: `800-57pt1r4` and
  `800-57p1r3` for parts, `800-160v1`, `800-28ver2`, `800-21e2`. A
  four-digit `e` is a year (`260e1969`). [observed: every SP `partNumber`
  in release Oct2026, 2026-11-20]

### W3C

- The W3C API marks replacement in two places. A specification's
  `_links.latest-version.title` is the latest version's status (`Retired` for
  `html401`, `Recommendation` for `WCAG20`). A replaced specification has a
  `superseded-by` link, and the replacing one a `supersedes` link: Web Forms
  2.0 is superseded by HTML5. [observed:
  `https://api.w3.org/specifications/{html401,html5,web-forms-2,WCAG20}` and
  their `superseded` and `supersedes` collections, 2026-11-14]
  [source: w3c-api]
- The `superseded-by` link is an `href` to a paged collection,
  `/specifications/{shortname}/superseded`, whose `_links.superseded` lists
  `{href, title}` links to the replacing specifications. The most entries one
  holds is six (`REC-rdf-syntax`). [observed: the collections of the 41
  replaced specifications, 2026-11-15]
- The `supersedes` link has the same shape: an `href` to
  `/specifications/{shortname}/supersedes`, whose `_links.supersedes` (not
  `_links.superseded`) lists the replaced specifications. HTML5's lists Web
  Forms 2.0 and Window Object 1.0. [observed:
  `https://api.w3.org/specifications/html5/supersedes?items=100`, 2026-12-09]
- The `/specifications` list omits replaced specifications: none of the 41 is
  among its 1,721 entries, and with `embed=true` no entry carries a
  `superseded-by` link. 39 entries carry `supersedes`, and following those
  collections yields the 41. A replaced specification is reached only by name,
  so `search()` never returns one. [observed: both list pages with
  `embed=true&items=1000` and the 39 `supersedes` collections, 2026-11-15]
  [pins: tests/test_standards_client.py::test_w3c_search_lists_replacements_too]
- relaton-data-w3c holds one record per specification and one per dated
  version. Of 17,838 records, 16,140 carry a `status.stage`, the version's
  maturity (`Working Draft`, `Recommendation`, 335 `Retired`). The
  specification record (`html401.yaml`) has no status. The dated record for
  the latest version (`spsd-html401-20180327.yaml`) has `Retired`.
  [observed: depth-1 clone, 2026-11-14] [source: relaton-data-w3c]
- Its `obsoletes` (14,426) and `updatedBy` (14,410) relations link versions in
  one specification's history, such as a PR to the WD it followed. No record
  mentions "superseded", and Web Forms 2.0 has no record at all, so the
  specification-to-specification replacement the API carries is absent.
  [observed, as above]

### Licensing

- None of relaton-data-ietf, relaton-data-nist or relaton-data-w3c declares a
  licence in GitHub's metadata, and only relaton-data-ietf has a README. That
  README describes the data, not its terms. [observed: `gh api repos/...`,
  2026-11-14] [unverified] The terms for redistributing the dumps are
  unknown. Asking the Relaton maintainers would settle it.

## Where this project departs from the subject

- NIST reads CSRC's export alongside MODS since #639 and writes its status,
  replacements and `obsoleted-date` onto the catalogue records it matches. A
  replacement outranks the newest entry's `substage`, so FIPS 140-2 is
  superseded. The export's `SP` and `IR` become `NIST SP` and `NISTIR`.
  Since #598 the catalogue spells an SP part, volume, version or edition the
  export's way (`NIST SP 800-57 Part 1 Rev. 4`, `NIST SP 800-160 Vol. 1`,
  `NIST SP 800-28 Version 2`, `NIST SP 800-21 E2`), and since #671 it reads
  the long FIPS series title, so 434 of the 505 final SP and FIPS
  identifiers match a MODS record, and 187 of the 231 withdrawn or replaced
  ones. A failed export download fails the NIST lookup rather than serving
  MODS alone. [observed: `_parse_nist_mods` on release Oct2026 and the
  export, 2026-11-20]
  [pins: tests/test_standards_client.py::test_mods_sp_number_spells_out_parts_and_volumes]
- Since #653, each final SP, IR or FIPS publication on CSRC that MODS lacks
  gets a record built from its export entries: the newest entry's title,
  the first entry's `published-date` (the edition's issue date), the DOI
  link when an entry has one and the CSRC page otherwise, and the status
  above. With release Oct2026 that adds 71 records, 44 of them withdrawn or
  replaced, among them the 2005 SP 800-53 and FIPS 186-3. [observed: same
  files, 2026-11-20]
  [pins: tests/test_standards_client.py::test_nist_record_built_from_csrc_export_carries_its_metadata]
- MODS release Oct2026 has no series for CSRC's Cybersecurity White Papers,
  so since #672 each final CSWP is built the same way, as `NIST CSWP <n>`.
  The export's 85 `csrc-white-paper` entries name 49 final publications;
  four are withdrawn or replaced: CSWP 3 by SP 800-37 Rev. 2, CSWP 13 by
  SP 800-218, CSWP 39 by CSWP 39upd1, and CSWP 27 withdrawn with none
  named. The identifiers keep CSRC's letter and update suffixes (`CSWP
  11A`, `CSWP 39upd1`), and with them every name in the applied
  `superseded_by` resolves to a catalogue record. [observed: export
  downloaded 2026-12-09, `Last-Modified` 2026-12-08; MODS release Oct2026]
  [pins: tests/test_standards_client.py::test_nist_cswp_records_come_from_the_csrc_export,
  tests/test_standards_client.py::test_resolve_nist_cswp]
- 9 of those 71 share a DOI with a MODS record that spells the publication
  another way: `800-1400B Rev. 1` for SP 800-140B Rev. 1, `800-57p1r2006`
  for SP 800-57 Part 1 Rev. 1, `800-22r1a` for SP 800-22 Rev. 1, and `FIPS
  71` carries FIPS 180's DOI. Both records are kept; the MODS one is not
  renamed after a DOI. [observed: same files, 2026-11-20]
- MODS also has five FIPS whose series title is `NIST federal information
  processing standards publication`, without "FIPS": 203, 204, 205,
  197-upd1 and 46-1. `_normalize_nist_mods` reads that title as FIPS since
  #671. [observed: every series title in release Oct2026, 2026-11-20]
  [pins: tests/test_standards_client.py::test_nist_fips_with_the_long_series_title_is_in_the_catalogue]
- Of the 180 distinct names the applied data puts in `superseded_by`, 179
  resolve through `resolve_identifier_local` to themselves and to a catalogue
  record. One is rewritten by the resolver: `NIST SP 800-27 Revision (r)`
  becomes `NIST SP 800-27`. Before #598 the resolver rewrote 28 names,
  mostly by dropping a `-N` edition or a `Vol.`, `Version` or `E2` suffix
  (`NIST SP 800-73-4` became `NIST SP 800-73`), and before #653 22 names led
  to no record. [observed: every name through the resolver and the Oct2026
  catalogue, 2026-11-20]
  [pins: tests/test_standards_client.py::test_resolve_nist_keeps_the_whole_document_number]
  IETF reads datatracker's `obs` relations since #637, and W3C the
  `superseded-by` link since #638 and the `supersedes` link since #649.

## Not covered

- How many RFCs, NIST or W3C documents disagree between dump and live
  service. Only the samples named above were compared.
- CSRC export coverage for NIST series outside CSRC (for example NBS
  circulars and NISTIRs not on CSRC).
- datatracker's other relationships (`updates`, `tobcp`, `tohist`) and how
  they bear on status.
- Rate limits for datatracker and api.w3.org under the extra requests a
  supersession lookup adds.

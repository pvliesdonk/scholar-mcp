---
type: Reference
title: Relaton data dumps on the v2 branch
description: Which branch of relaton-data-iso, -iec and -ieee carries current data, and how a v2 record writes its identifiers, stage, links, dates, relations and committee.
subject_version: "relaton-data-iso dd368d8, relaton-data-iec 62f97ae, relaton-data-ieee 3d05ff3 (v2); main at 10285fc, c7029ab, 3bd8be0"
valid_for: "relaton-data v2 branches, schema_version v1.1.x, as published in November 2026"
generated:
  by: process:researching-references
  at: 2026-11-15T10:05:00+00:00
verified:
  - by: process:researching-references
    at: 2026-11-15T10:05:00+00:00
stale_after: 2027-05-15T00:00:00+00:00
status: stable
sources:
  - id: repo-api
    title: GitHub REST API, repository and commits of relaton-data-iso, -iec and -ieee (default_branch; commits on main and v2)
    resource: https://api.github.com/repos/relaton/relaton-data-iso
    accessed: 2026-11-15
  - id: iso-readme
    title: relaton-data-iso README, "Crawler"
    resource: https://github.com/relaton/relaton-data-iso/blob/dd368d8de2cb27d47ea6ff5b5874aa78cbb39e30/README.adoc
    accessed: 2026-11-15
  - id: iso-v2
    title: relaton-data-iso tarball at v2 dd368d8 (80,202 records under data/)
    resource: https://github.com/relaton/relaton-data-iso/tree/dd368d8de2cb27d47ea6ff5b5874aa78cbb39e30/data
    accessed: 2026-11-15
  - id: iec-v2
    title: relaton-data-iec tarball at v2 62f97ae (33,042 records under data/, 32,819 under data/projects/)
    resource: https://github.com/relaton/relaton-data-iec/tree/62f97ae330f2723e7395ddefe7c3c23081f4ba27/data
    accessed: 2026-11-15
  - id: ieee-v2
    title: relaton-data-ieee tarball at v2 3d05ff3 (12,635 records under data/)
    resource: https://github.com/relaton/relaton-data-ieee/tree/3d05ff31cfaaabbcc8657f256c38eb565d42dded/data
    accessed: 2026-11-15
  - id: iso-27001-2005
    title: relaton-data-iso, ISO/IEC 27001:2005, on v2 and on main
    resource: https://github.com/relaton/relaton-data-iso/blob/dd368d8de2cb27d47ea6ff5b5874aa78cbb39e30/data/iso-iec-27001-2005.yaml
    accessed: 2026-11-15
  - id: main-tarballs
    title: relaton-data-iso, -iec and -ieee tarballs at main 10285fc, c7029ab and 3bd8be0
    resource: https://github.com/relaton/relaton-data-iso/tree/10285fc356c8523838f688950687eab91bb6b220
    accessed: 2026-11-15
---

# Relaton data dumps on the v2 branch

Which branch of the Relaton data repositories carries current data, and how a
record on it is shaped. Prompted by #641: the sync and the live lookup read
`main`, which had stopped receiving data, and the parser read field names only
`main` uses.

## Scope

- Covers: the branches of relaton-data-iso, -iec and -ieee; in a `v2` record,
  the identifier list, the stage, the links, the dates, the relations and the
  committee; the filename of a record; what disappears from a dump.
- Does not cover: the title list (see
  [Relaton bibitem titles](relaton-titles.md), whose claims hold on `v2`
  except that ISO now writes `language` as a string); the `ext` fields beyond
  the status ones; the other relaton-data repositories.
- Depended on by: `src/scholar_mcp/_sync_relaton.py` (`RelatonConfig.branch`,
  `_yaml_to_record` and its helpers, `_parse_tarball_sync`,
  `RelatonLoader._remove_missing`) and `src/scholar_mcp/_relaton_live.py`
  (`_identifier_to_relaton_slug`, the raw URL).

## Claims

### Branches

- All three repositories have `v2` as their default branch.
  [source: repo-api]
- `main` no longer receives data. The last data commit ("update documents")
  on `main` is 2025-06-02 for ISO, 2026-04-30 for IEC and 2025-08-31 for IEEE.
  ISO's `main` has fix commits after that, the last on 2026-04-07. `v2` was
  updated on 2026-11-11 (ISO), 2026-11-14 (IEC) and 2026-09-28 (IEEE).
  [source: repo-api]
  [pins: tests/test_sync_relaton.py::test_loader_cold_sync_inserts_records]
- A crawler rebuilds ISO's `data/` from the ISO Open Data feed, skipping the
  crawl when the feed has not changed. [source: iso-readme] How often it runs
  is not stated; `v2`'s ISO commits in November 2026 are about a week apart.
  [observed: commit dates on `v2`]

### Files

- A publication lives at `data/<slug>.yaml`. The slug is the primary
  identifier lowercased, with every run of characters other than letters,
  digits and `+ & _ [ ]` turned into one hyphen: `ISO/IEC 27001:2022` is
  `iso-iec-27001-2022`, `IEEE Std 802.11-2016` is `ieee-std-802-11-2016`,
  `CISPR 11:2015+AMD1:2016 CSV` is `cispr-11-2015+amd1-2016-csv`.
  [observed: the rule against every `data/` file of the three tarballs; it
  misses 10 ISO drafts whose names carry a hash suffix and 8 IEEE records with
  bracketed nicknames, and matches all 33,042 IEC records]
  [pins: tests/test_relaton_live.py::test_identifier_to_slug_matches_v2_filenames]
- On `main`, IEC filenames used underscores (`cispr_10_1971.yaml`) and IEEE
  filenames an uppercase-underscore form (`IEEE_STD_1588-2019.yaml`). Every
  IEEE filename on `main` is absent from `v2`. [source: main-tarballs]
- IEC's `v2` also holds `data/projects/`, one record per work item: stages such
  as `30.97 MERGED` and `99.60 DELPUB`, and relations to `iec:proj:` URNs. These
  are not publications; the sync reads them only for their links (#644).
  [source: iec-v2]
  [pins: tests/test_sync_relaton.py::test_parse_tarball_sync_skips_iec_projects]
- 11 of the 32,819 project files are not valid YAML to PyYAML (control
  characters in a title). [observed: `yaml.safe_load` over every file in the
  tarball] All 11 are C1 characters, and at 1d901c5 every one parses once
  they are mapped as below (#675). [observed: `yaml.safe_load` over the
  project files at 1d901c5, before and after the mapping, 2026-11-20]
  [pins: tests/test_sync_relaton.py::test_parse_tarball_sync_counts_unreadable_iec_projects]
- ISO's `v2` lists drafts and projects at every stage (WD, CD, DIS, NP, PWI,
  AWI) beside the publications. [source: iso-v2]
- At 9b9469f, 22 ISO files hold C1 control characters (U+0080 to U+009F),
  where the dump at dd368d8 held none: Windows-1252 punctuation decoded as
  Latin-1, such as U+0096 for an en dash (9 times), U+0095 for a bullet
  (22) and U+0093/U+0094 for curly quotes. U+0081, which Windows-1252
  leaves undefined, appears 4 times inside a word (`Cross\x81-jurisdictional`).
  PyYAML rejects a stream holding any C1 character, so each file failed
  whole. The sync maps each to its Windows-1252 character and drops the
  undefined ones (#675); all 22 then parse. [observed: the 22 files fetched
  at 9b9469f, `yaml.safe_load` before and after, 2026-11-20]
  [pins: tests/test_sync_relaton.py::test_parse_tarball_sync_reads_c1_controls_as_windows_1252]

### Identifiers

- The list is `docidentifier`, each entry holding its text under `content`
  (on `main`, `docid` with `id`). Every record has exactly one entry with
  `primary: true` that is not a trademark variant. [source: iso-v2]
  [source: iec-v2] [source: ieee-v2]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_plain_iso]
- An ISO record also lists an `iso-reference` (`ISO 9001:2015(E)`), a `URN`
  and, for 58,711 of 80,202 records, an `iso-undated` entry (`ISO 9001`) that
  every edition of the standard shares. [source: iso-v2]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_alias_skips_undated_and_non_string]
- An IEEE record lists the identifier twice as primary, once plain and once
  with `scope: trademark` (`IEEE Std 1003.1™-2024`), and usually an ISBN and a
  DOI. Published standards keep "Std" in the identifier. [source: ieee-v2]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_plain_ieee]
- A joint ISO/IEC publication carries only entries of its own repository's
  type: the ISO record of ISO/IEC 27001:2022 has no `IEC`-typed entry. The same
  held on `main`. [source: iso-v2] [source: main-tarballs]
- The `contributor` entries with role `publisher` name the joint bodies in
  the ISO and IEC dumps: ISO/IEC 27001:2022 lists ISO and IEC as publishers
  in both. Over every record, the ISO dump's publishers (ISO, IEC, IEEE only)
  match the bodies in the identifier's prefix for all 80,335 records; in the
  IEC dump they match for 65,956 of 66,024, and 66 of the rest are `PNW`
  proposals with no publisher. An IEEE record names IEEE alone as publisher,
  also for ISO/IEC/IEEE 42010-2011 and IEC/IEEE 61588-2021, so there the
  joint bodies show only in the prefix (`ISO/IEC/IEEE` 421 records,
  `IEC/IEEE` 197, `IEEE/IEC` 40, `ISO/IEEE` 44). A prefix also holds a stage
  or document type (`ISO/DIS`, `IEC/TR`) and other publishers (`ANSI/IEEE`,
  `ISO/ASTM`). [observed: every record of the v2 tarballs at
  relaton-data-iso c76d241, -iec dbd9fed and -ieee 29f7354, 2026-12-09]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_reports_the_joint_body]

### Stage

- ISO and IEC write `status: {stage: {content: "95"}, substage: {content: "99"}}`,
  the two halves of the harmonized stage code; two IEC records write
  `stage: {content: PUBLISHED}`. On `main` the block was `docstatus`, with
  `value` for `content`. [source: iso-v2] [source: iec-v2]
  [source: iso-27001-2005]
  [pins: tests/test_sync_relaton.py::test_harmonized_status]
- In the ISO dump, 29,715 records are at 95.99 (withdrawn); 90.93, 60.60 and
  90.92 follow. 23,934 records are below 60.60; 18,528 of them are projects
  that ended at a substage 98. [source: iso-v2]
- An IEC publication is at 60.60 or 95.99, and `ext.stagename` says why a
  95.99 edition went: `REVISED` (13,021), `REPLACED` (2,807) or `WITHDRAWN`
  (1,638). [source: iec-v2]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_status_from_v2_stage]
- IEEE writes a word in `status.stage.content` (`draft` 7,060, `approved`
  1,657, `withdrawn` 678, `superseded` 6) or no `status` at all (3,234). Every
  record has `ext.standard_status`: `Active`, `Inactive` or `Superseded`; a
  record without a stage is `Superseded` (2,099), `Inactive` (749) or `Active`
  (386). [source: ieee-v2]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_status_from_v2_stage]

### Links and dates

- Links are under `source` (on `main`, `link`), typed `src`, `obp` or `rss`
  for ISO, `src` and sometimes `obp` for IEC, `src` for IEEE.
  [source: iso-v2] [source: iec-v2] [source: ieee-v2]
- A date entry holds its value under `at` (on `main`, `value`).
  [source: iso-27001-2005]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_plain_iso]

### Relations

- Relation types are camel case: ISO uses `obsoletedBy`, `obsoletes`,
  `updates` and `updatedBy`; IEEE uses `updates`, `obsoletedBy` and
  `adoptedFrom`. Each related bibitem has one `docidentifier`, the primary one.
  [source: iso-v2] [source: ieee-v2]
  [pins: tests/test_sync_relaton.py::test_related_identifiers_ignores_other_types]
- On `v2`, ISO/IEC 27001:2005 names 2013 under `obsoletedBy`; on `main` it
  named it under `updates`. [source: iso-27001-2005]
  [pins: tests/test_sync_relaton.py::test_yaml_to_record_withdrawn_iso_edition_is_superseded]
- Every ISO `obsoletedBy` and every IEEE `obsoletedBy` target is the primary
  identifier of a record in the same dump. [observed: all 34,688 ISO and 1,350
  IEEE targets looked up in the parsed tarballs]
- ISO links an edition still current (90.92, 90.93, 60.60) to the draft of its
  revision under `obsoletedBy` (`ISO/DIS 10485`), about 4,900 times; it also
  links withdrawn editions to drafts. [source: iso-v2]
  [pins: tests/test_sync_relaton.py::test_current_edition_keeps_empty_superseded_by_despite_draft_revision]
- An IEC publication under `data/` carries no relations; the work items under
  `data/projects/` relate only through `iec:proj:` and `iec:pub:` URNs.
  [source: iec-v2]
- An IEC publication names the work item that produced it in
  `ext.structuredidentifier.project_number`; 26,093 of the 33,042 do. A work
  item names itself with a URN, `iec:proj:14295`. [source: iec-v2]
- A work item's `hasSuccessor` names its own output, not a replacement:
  22,341 of its 22,353 `iec:pub:N` targets are the webstore number of a
  publication that names the same project. [observed: targets matched against
  each publication's `source` link `webstore.iec.ch/publication/N`]
- The replacement is one work item further on. A work item's `updatedBy`,
  `obsoletedBy` and `mergedInto` name the work items that followed it, and
  their publications are the successors: IEC 60335-2-91:2002 (project 3015)
  leads through `updatedBy iec:proj:14295` to IEC 60335-2-91:2008, which leads
  through `obsoletedBy iec:proj:103199` to IEC 62841-4-4:2020. [source: iec-v2]
  [pins: tests/test_sync_relaton.py::test_parse_tarball_sync_lists_iec_successors_from_project_links]
- Followed that way, 11,778 of the 15,828 editions marked `REVISED` or
  `REPLACED` reach at least one edition, and 11,535 of those exactly one. Of
  the 4,050 that reach none, about 3,060 name a project the dump has no
  record of, about 920 a project with no forward link, and the rest lead
  only to projects with no publication or only to an amendment or a variant
  (CSV, RLV). [observed: `_parse_tarball_sync` run over the tarball; the
  breakdown from an earlier pass over the same tarball]
- The successor can be undated: the 13 parts of IEC 60617 published from
  1985 to 1997 lead to the `IEC 60617` database. A project number can have
  more than one file (a PWI and the item it became; 59 numbers do), and the
  links of both count. [observed: same run]
  [pins: tests/test_sync_relaton.py::test_iec_successors_take_an_undated_edition_but_no_fragment]
- A successor project can produce a whole family: IEC PAS 62453-4:2006
  reaches 18 parts where IEC's webstore names 2, and 38 editions reach more
  than 3. [observed: chain computed over the parsed tarball; webstore page
  for the PAS]
- Checked against IEC's webstore "replaced by" on a random sample of 30
  editions, the chain names the same next edition for all 23 `REVISED` ones
  and 6 of the 7 `REPLACED` ones; the miss is the PAS above.
  [observed: 30 webstore publication pages fetched 2026-11-15]
- Of the 1,638 editions marked `WITHDRAWN`, 334 have a forward link, and 331
  of those are `updatedBy` links to projects that produced no publication.
  [observed: chain computed over the parsed tarball]

### Committee

- The committee is a `subdivision` of the contributor whose role is `author`
  (described `committee`). ISO puts the committee designation in its
  `identifier` (`ISO/IEC JTC 1/SC 27`); IEC puts only the number there (`65`)
  and `TC 65` in the `name`; IEEE gives only a `name`. There is no
  `editorialgroup`, and on `main` the parser's `editorialgroup` read gave no
  committee either. [source: iso-v2] [source: iec-v2] [source: ieee-v2]
  [pins: tests/test_sync_relaton.py::test_committee_from_author_subdivision]

### What disappears

- A withdrawn edition stays in the dump at 95.99, so a record missing from a
  later dump was renamed or advanced from draft, not withdrawn.
  [source: iso-v2] [source: iec-v2]
  [pins: tests/test_sync_relaton.py::test_loader_removes_records_the_dump_no_longer_lists]
- Of the identifiers the sync parsed from `main`, 14.0% of ISO's, 0.5% of
  IEC's and 68.2% of IEEE's are absent from `v2`. The IEEE ones are mostly
  drafts written in a new form (`IEEE P1003.1/D-4/Cor2-2016-05` on `main`);
  ANSI/IEEE standards also lost the "Std" (`ANSI/IEEE 1000-1987`).
  [observed: identifier sets of both parses compared]
  [pins: tests/test_sync_relaton.py::test_loader_removes_renamed_identifiers_even_past_half]

## Departures

- `superseded_by` is filled only when the stage says the edition is withdrawn,
  so the draft links on current ISO editions are not read as replacements.
- An IEC edition at 95.99 marked `REVISED` or `REPLACED` reports `superseded`
  and lists the editions its project's `updatedBy`, `obsoletedBy` and
  `mergedInto` lead to (#644). Amendments, corrigenda, interpretation sheets,
  fragments and variants (CSV, RLV, CMV, EXV, SER, DB) are left out, and so is
  the edition itself. A family reached through one project is listed whole,
  as the dump does not say which part replaced which. An edition marked
  `WITHDRAWN` gets no successor, because nearly all its links lead to projects
  with no publication.
- An IEC record fetched live, not synced, keeps an empty `superseded_by`: one
  record does not name the projects the chain runs through.
- A joint publication gets the body of the repository it was synced from
  (#643).

## Not covered

- What `updates` and `updatedBy` mean across the dumps (amendment, revision).
  The parser reads `updatedBy` only on IEC work items, as a forward link;
  on IEC it leads to a revision or to the edition's own amendment, and the
  amendment is filtered out by its identifier. Relaton's model documentation would settle it.
- Whether Relaton announced the move to `v2` or a date for retiring `main`.

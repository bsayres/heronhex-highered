# Plan: change feed (2026-11-30; decisions recorded 2026-12-09)

Status: Milestone 0 research done (section 7); nothing built. Items still marked **OPEN** need a decision or a later measurement.

## 1. What it is

A read-only way to ask "what changed?" across public sources for a state or a list of institutions, without asking about each institution one at a time. For example: "What changed for Ohio colleges in the last 30 days?" or "Anything new on these eight institutions since September?"

Each item in the feed is one dated fact from one source, in the source's own words:

- an accreditation action recorded in DAPIP (agency, action, date);
- a Single Audit accepted by the Federal Audit Clearinghouse (audit year, finding counts, accepted date);
- an institution that appears on, or no longer appears on, the FSA heightened cash monitoring list, or whose method changed, between two published lists;
- an institution recorded as closed.

It reports what the records say and when. It does not score, rank, or call anything a warning sign. "No longer on the list in the file dated X" is not "removed from monitoring": the record does not say why.

**Why this one:** leaders today hear about these events weeks later from the trade press. All of the data is public, and our weekly rebuild already downloads most of it. No free source puts it together by date.

## 2. What the sources allow

The key design fact: most sources date their own events, so a feed of them needs no stored history. Only the HCM list needs two versions to compare.

| Event | Source (already used) | Dated per row? | Refresh | How we find "new" |
|---|---|---|---|---|
| Accreditation actions | DAPIP download (`AccreditationActions`) | yes, `ActionDate` | DAPIP updates daily; our image weekly | filter by `ActionDate` |
| New Single Audits | FAC API (`general` table) | yes, `fac_accepted_date` | live API | query by accepted date, match auditees to IPEDS by UEI |
| HCM list changes | FSA HCM file | **no**: one as-of date for the whole file | FSA publishes quarterly, about a quarter late | compare the current file with FSA's previous one (FSA keeps every file since 2015) |
| Closures | FSA Weekly Closed School Search File (new host, see 7.4) | yes, `CLOSED DATE` | weekly (Sundays) | filter by closed date |
| Closures (fallback only) | IPEDS directory via Urban (`date_closed`) | yes | annual, and inconsistent | not used for "new"; only to link an OPEID to a UNITID |

Left out on purpose:
- Composite scores and cohort default rates come out once a year, so they're a release, not a feed. A note when a new year's file appears is enough.
- Grant awards are too many and too routine to be "changes" a leader needs.

## 3. Design

### Where it lives: per-server tools plus a prompt, not a new package

This follows the earlier decision for the composed brief (skill first, no new package). Each server gets one "recent" tool over its own source; a prompt and skill compose them.

| Server | New tool (working name) | Inputs |
|---|---|---|
| highered-accreditation | `list_recent_accreditation_actions` | `since` date, and `state` or `unitids` |
| highered-risk | `list_recent_audits` | `since`, and `state` or `unitids` |
| highered-risk | `list_hcm_changes` | `state` or `unitids`; compares the two most recent FSA files |
| highered-risk | `list_closures` | `since`, and `state` or `unitids`; FSA weekly closed-school file (7.4), IPEDS only to link OPEID to UNITID |

Plus an MCP prompt `what_changed` (inputs: a state or a list of names/UNITIDs, and a period) and a `what-changed` skill. Both call the tools in parallel, sort everything by date and keep each item's own source line. Asking for a change feed should be as easy as the institution brief is today.

### Inputs and limits
- `since`: an ISO date (`[0-9]{4}-[0-9]{2}-[0-9]{2}`), at most 366 days ago and not in the future. Default: 30 days ago. `list_hcm_changes` takes no `since`: it always compares the newest FSA file with the one before it and states both dates.
- `state`: the existing 2-letter pattern.
- `unitids`: 1 to 50 six-digit UNITIDs. No "same system" input: IPEDS system names are free text, so matching on them risks misattribution. For a system, Claude gathers the members first (`compare_peers(scope="same_system")` or `resolve_institution`) and passes the list, so the user sees exactly who is included.
- Give exactly one of `state` or `unitids`; giving both or neither is rejected.
- At most 200 items per response, newest first. If more exist, a warning says so and suggests a shorter period. Nothing is silently dropped.

### Response
- The standard envelope (`source`, `source_url`, `as_of`, `retrieved_at`, `sources[]`, `data`, `nulls[]`, `warnings[]`, `notice`).
- `data.items[]`: `date`, `kind`, `unitid`, `opeid`, `name`, `state`, and the source's own fields for that kind:
  - DAPIP: agency, program, action, end date. Justification text is untrusted and capped, as today.
  - FAC: audit year, finding counts, material weakness and questioned-cost flags. Never finding text; `get_finding_text` already does that on request.
  - HCM: the list, the method, and the file dates compared.
- `data.coverage`: for each kind, the date range actually covered and the source's lag. For example "DAPIP file retrieved 2026-11-30; actions dated up to 2026-11-27".
- Nulls:
  - an FSA or FAC row that matches no IPEDS institution: `not_found`, kept as an item with the raw name, never matched by name;
  - a source that failed: `source_unavailable` with the reason.

### No user state
The feed stores nothing about who asks or what they watch. A watch list is just the `unitids` the user passes each time, so the hosted rule "nothing user-derived written anywhere" holds. Alerts or subscriptions would need user data and are out of scope.

### The HCM comparison: where the previous file comes from
The image is rebuilt from scratch each week and has no disk that survives a rebuild. Options, best first:
1. **FSA's own earlier files.** Confirmed (7.1): FSA keeps every quarterly file since 2015, linked from the same page our risk server already reads. Compare the current file with the prior one directly. No storage at all. **Chosen.**
2. **A GitHub Actions artifact.** The deploy workflow downloads last week's HCM snapshot (public data), puts it in the build context, and uploads the new one. The server stays stateless. Limits: artifact retention (90 days by default), and the history starts the day we turn this on.
3. **A Fly volume.** A small persistent disk (cents a month) that the server compares against at startup. Breaks the "image is everything" model and ties history to one machine. Last resort.

## 4. Risks and how the plan handles them

| Risk | Handling |
|---|---|
| Matching the wrong institution | Match by UEI, OPEID and UNITID only, never by name. A FAC match by EIN is flagged, because a state or system EIN can cover many entities (seen before). |
| A "change" that is only a data correction | Say "appears / no longer appears in the file dated X". Never say added or removed. |
| Backdated DAPIP actions (dated weeks before they appear in the download) | Filtering by `ActionDate` can miss them. `coverage` says the feed is by action date; a "first seen" mode would need snapshots (option 2 above). **OPEN:** measure the lag by comparing two DAPIP downloads a week apart. |
| Untrusted text (names, justifications) | Same rules as now: plain text, capped, never markup, prompt-injection warning in `notice`. |
| Results read as a verdict | Tool descriptions and the prompt state facts only. The prompt tells Claude to report items by date, with no summary judgment. |
| FAC request volume | A date-range query across all auditees, filtered locally to IPEDS UEIs. **OPEN:** confirm that the FAC API filters by `fac_accepted_date` and how many rows a month returns. |

## 5. Milestones

Each milestone ends with a commit (what works, what is unverified, what was skipped), the negative tests AGENTS.md requires, a pre-warm entry where a bulk file is involved, and validation against the raw source with an independent script.

0. **Research, no code.** Probe and report a table:
   - FSA earlier HCM files (URLs, how far back);
   - FAC date filtering and monthly volume for higher-ed auditees;
   - DAPIP action-date lag (two downloads a week apart);
   - FSA closed-school reports (URL, format, cadence, terms; FSA hosts are already allowed, but confirm the exact host);
   - IPEDS `date_closed` coverage.

   **Stop for review.**
1. `list_recent_accreditation_actions`. Lowest risk: the data is already cached and dated.
2. `list_recent_audits`.
3. `list_hcm_changes`, using whichever source for the previous file Milestone 0 supports.
4. `list_closures`.
5. The `what_changed` prompt and skill, a copy into `plugin-hosted/` with a version bump, README and threat-model updates, and a three-institution validation as in `docs/validation`.

## 6. Decisions (recorded 2026-12-09)

1. **Scope:** a state or a UNITID list only. No "same system" input (see section 3, Inputs). It can be added later on top of the list if people ask for it.
2. **Look-back:** at most 366 days, default 30. The HCM comparison ignores the range (newest file against the previous one).
3. **HCM history:** moot. FSA keeps every earlier file (7.1), so no GitHub artifact or volume.
4. **No RSS feed and no public page.** The feed exists only inside Claude, through the tools, the prompt and the skill. A public page would be a new public endpoint and would need its own plan and review if it ever comes back.

## 7. Milestone 0 findings (2026-11-30)

All probes were read-only, run with independent scripts in a scratch folder (never the server code paths, except the existing `parse_hcm` parser, reused as-is). Nothing was written to the repo except this section.

### 7.1 HCM: FSA keeps every earlier list. No storage needed.
- `studentaid.gov/data-center/school/hcm.json` (the page the risk server already reads) links quarterly files back to June 2015.
- The newest is **June 2026** (as of 2026-06-01); there is no September 2026 file yet. So FSA posts about a quarter late, and "new" means new since the previous quarter.
- File names are inconsistent (`Schools-on-hcm-jun-2026.xlsx`, `Schools-On-HCM-March-2025.xlsx`, `Schools-on-HCM-December2023.xlsx`, older `.xls`). Picking "the previous file" needs the same month-and-year parsing `pick_hcm` already does, sorted to take the second newest.
- The existing `parse_hcm` read Dec 2025, Mar 2026 and Jun 2026 unchanged (515, 506 and 488 rows). Compared by OPEID and list:
  - Dec 2025 to Mar 2026: 15 appear, 24 no longer appear, 0 method changes.
  - Mar 2026 to Jun 2026: 27 appear, 45 no longer appear, 3 method changes (two HCM2 to HCM1, one HCM1 to HCM2).
- Caveat for wording: a move between the HCM list and the reimbursement list shows as one "no longer appears" plus one "appears". Report it as a list change for the same OPEID.

### 7.2 Single Audits: date filtering works; about 40 to 45 college audits a month.
- The FAC `general` table filters by `fac_accepted_date` (PostgREST `and=(fac_accepted_date.gte.X,fac_accepted_date.lt.Y)`), with exact counts. Audits accepted, all organizations: June 2026 3,511; October 2026 1,178; November 2026 to date 828.
- October 2026: 1,178 audits fetched in two pages. Matched to the IPEDS 2025 directory (5,985 institutions, 4,992 distinct UEIs):
  - 41 by UEI (39 tagged `entity_type = higher-ed`, 2 `non-profit`);
  - 4 more by EIN only (2 tribal, 2 non-profit). None of those EINs maps to more than one IPEDS institution in this month, but the shared-EIN risk stands.
- FAC's own `higher-ed` tag: 40 audits in October, 39 of them matched by UEI. The one unmatched is a housing corporation mislabeled `higher-ed`. **Use the UEI match, not the tag.**
- Not tested: public institutions that are covered only by a state-wide Single Audit file none of their own, so they will never appear. The feed must say so in `coverage`.

### 7.3 DAPIP: the lag is not settled; the institutional/program split is clean.
- Download (2026-11-30): 90,925 dated actions, newest dated 2026-11-24, none dated in the future.
- Actions dated October 2026: 393, against 526 for October 2025; November 2026 to date 219, against 564. That hints that actions are entered weeks after their date, but monthly counts swing with commission meeting cycles (June and December peak every year), so this is not a measurement. **OPEN:** download again a week from now and count actions dated before 2026-11-30 that are new. That measures the lag directly.
- `ProgramName` starting with "Institutional" separates institutional from program accreditation. Since 2026-08-01: 1,236 institutional and 926 program actions.
- Most institutional actions are routine: 464 "Renewal of Accreditation", 174 "Additional Location Closed", 105 "Grant Substantive Change: Other". Probation, show cause and withdrawal are far fewer (57, 45 and 88). The feed needs a category filter, defaulting to everything except routine renewals; the accreditation server's existing `categorize()` is the place to start.

### 7.4 Closures: FSA's weekly file is the source to use. It is on a new host.
- **Weekly Closed School Search File** (fsapartners.ed.gov/additional-resources/reports/weekly-closed-school-search-file): "generated and posted ... every Sunday", cumulative, and "Actual closure dates will be reflected in the report once it's available." It is the official list used for closed-school loan discharge.
- The page is a JavaScript app. Its data comes from two unauthenticated POSTs to **`user-api.fsapartners.ed.gov`**:
  - `/reports/search/weekly-closed-school` returns the latest file's ID and date (`procDate` 2026-11-29 today);
  - `/reports/download` with that ID returns a zip with one `.xlsx` (1.6 MB).

  A plain script got the same spreadsheet as the browser (identical inner file; the zip wrapper differs per request). No login, cookies or key.
- Contents: 23,194 rows back to 1983. Columns: `CLOSED DATE`, `OPEID`, `SCHOOL NAME`, `LOCATION`, `ADDRESS`, `CITY`, `STATE`, `ZIP CODE`, `COUNTRY (FOREIGN)`. Dates are mostly `MM/DD/YYYY` text; 44 are Excel serial numbers, and the parser must handle both. Recent volume: 2 to 73 closures a month (2026: 3 to 33).
- **Wording risk:** most rows are locations, not institutions. An 8-digit OPEID not ending in `00` is a branch or additional location (for example, one Westmoreland County Community College campus in Uniontown, PA, closed 2026-10-31). The feed must say "location closed" for those and "institution closed" only for main-campus OPEIDs (`…00`), and never infer that a whole college closed from a location row.
- **Needs your approval:**
  - `user-api.fsapartners.ed.gov` is a new host for the risk server's allowlist, README and threat model (`fsapartners.ed.gov` is already allowed; this subdomain is not);
  - the API's `robots.txt` returns 403, normal for an API, while `fsapartners.ed.gov/robots.txt` allows all;
  - the endpoints are undocumented, so FSA can change them without notice.

### 7.5 IPEDS closures: not usable for a feed.
- The 2025 directory has 57 rows with `date_closed` and 69 with `currently_active_ipeds = 0`. It is updated once a year.
- It is not always consistent: Martin University has `date_closed` 12/13/2025 and is still marked active.
- Use it only to link an FSA closure's OPEID to a UNITID and name.

### 7.6 What changed in the plan
- HCM history: FSA's own files (option 1). No artifact or volume needed.
- Closures: FSA weekly file instead of IPEDS, on a new host.
- Accreditation: add a category filter; program actions are opt-in.
- Audits: match by UEI; EIN only with the shared-EIN flag; say that state-wide audits hide some public institutions.

### 7.7 Decisions (owner, 2026-12-09)
1. **Approved:** `user-api.fsapartners.ed.gov` as a new host, for closures only, knowing its endpoints are undocumented. It goes in the risk server's allowlist, README and `docs/threat-model.md` in the same change as `list_closures`. If FSA changes the endpoints, `list_closures` reports `source_unavailable`; it does not fall back to IPEDS silently.
2. **Approved:** the accreditation default hides routine renewals and location changes. Program accreditation is opt-in (off unless asked).
3. Scope, look-back and the public page/RSS: recorded in section 6.
4. **Still open:** the DAPIP lag measurement (a second download on or after 2026-12-07). It doesn't block Milestone 1, which ships with "by action date" wording.

# Plan: earnings test screener

Status: **design approved by the owner, 2026-12-15. Nothing is built yet.**

## 1. Intent

College leaders need to see now which programs could fall below the federal earnings benchmark. Under the final rule (91 FR 40136, July 1, 2026), a program that fails in two of any three consecutive award years for which the measure is calculated loses Direct Loan eligibility. The rule generally takes effect July 1, 2027.

The tool shows each program's earnings, its benchmark and the gap, from the Department of Education's (ED's) own preview data. It is a proxy, not ED's determination.

**Goals:** one college's programs in one call; shortfalls first; missing data plainly shown as missing.

**Non-goals (first version):** statewide or national lists, predictions, six-digit CIP results, and calculating the institution-level 50% test.

**Would make this a failure:** a reader takes "no data" as a pass, or takes a preview result as ED's finding.

## 2. Source, as checked on 2026-12-15

ED's 2026 Program Performance Data (PPD:2026), "Debt, Earnings, and Earnings Test Metrics" workbook, downloaded by the owner in a browser.

- SHA-256 `d74a6a2b9f24ed867b1d0aeb21f685202dfaffbe08609455523fce51f2d5fa4f`; 51,907,761 bytes; 379 MB unzipped; one sheet; 209,321 programs at 5,096 institutions (OPEID6). The program and institution counts match the final rule's description.
- One row per OPEID6, 4-digit CIP and credential level, with no duplicates.
- 49,860 programs have four-year median earnings; 159,461 do not.
- 2,880 of the 49,860 are below their benchmark. Of those, 1,659 are undergraduate certificates and 504 are associate programs.
- **Recomputed independently:** `md_earn_wne_p4 < ge_earn_test_bm_algn` reproduces ED's flag `mstr_obbb_fail_cip2_wageb` on all 49,860 rows.
- `earn_bnchmrk_cip2_wageb` and `fail_obbb_cip2_wageb` are **not** usable alone: they leave out undergraduate and post-baccalaureate certificates ("Not Listed in Section 84001").

**Access:** `www.ed.gov` blocks automated requests (HTTP 403), so neither the server nor the weekly build can fetch this file. We do not work around the block.

**Not yet confirmed from ED:** the completer years, tax year and dollar year. Secondary sources say 2017-18 and 2018-19 completers, tax year 2023, 2024 dollars. ED's technical appendix and codebook are also on `www.ed.gov` and must be downloaded by hand. These must be confirmed before release because every response states them.

## 3. Approaches

1. **Bundle a trimmed copy of ED's file (recommended).** ED's earnings and ED's benchmarks, on the same basis. About 1.9 MB compressed, against a 52 MB workbook. Cost: a manual refresh, and the first dataset this project ships inside a package.
2. **Scorecard four-year earnings with Census benchmarks.** Refreshes automatically, but recreates ED's method, and the years and dollar adjustments may not match.
3. **Download at run time, like our other bulk files.** Ruled out: ed.gov blocks it.

## 4. Design

**Tool:** `screen_earnings_test(unitid, credential?, limit?)` in the labor-market server; the hosted connector picks it up.

**Lookup:** UNITID to OPEID6 through the College Scorecard API already in use (`ope6_id`), then the bundled file. OPEID6 can cover several campuses, and ED names only one, so the response gives ED's institution name and warns about this.

**Each row:** CIP, program, credential level, completers counted, four-year median, benchmark, benchmark type, gap in dollars and percent, preview result, notes.

**Preview result** is one of:
- `below_benchmark`
- `at_or_above_benchmark`
- `no_data`, always listed in `nulls[]` with a reason, and worded so it cannot read as a pass: "No data in the preview. This program may still be tested when ED combines more years of graduates."

We never use "failing" or "low-earning" for a result. Those are ED's formal categories.

**Order and counts:** largest shortfall first, then smallest margin above, then no data. Counts of all three always cover every program, even when `limit` shortens the list.

**Notes on a row:**
- *Tipped occupations.* Table 5.22 of the rule lists 20 six-digit CIPs, which fall in 12.04, 12.05, 12.06, 51.35 and 52.09. Our data is four-digit, so the note says the program **may** qualify for the delay.
- *Graduate programs with no same-state, same-field benchmark* (2,995 rows; 6 are below benchmark). The final rule, written after this file, may exempt these at colleges with mostly in-state students.

**Every response states:**
- this is ED's preview data, not a determination; ED says it is not the data that will administer the rule;
- it is one pooled cohort, so it cannot show two of three years;
- it groups programs by four-digit CIP, while the rule uses six;
- the rule's institution-level test in words: at least half of Title IV recipients and at least half of Title IV funds must not be from low-earning outcome programs. Missing it in two of three years means provisional status and loss of all Title IV aid for those programs. We do not calculate it.

**Refresh:** a script in `scripts/` takes the workbook path, checks the columns, recomputes ED's flag, stops on any disagreement, and writes the trimmed file with the source URL, checksum and date. The server reads the trimmed file only and checks its checksum on load.

**Retire or replace** when ED publishes official results, which it expects to have data for in 2027.

## 5. What changes

- Labor-market server: one source module, one tool, the bundled file, tests, README, SKILL.md, testing.md, version.
- Hosted server: refreshed package and tool-list tests. `plugin-hosted`: skill copy and version.
- `docs/sources.md` and `docs/threat-model.md`: the bundled file and how it is verified. No new network host.
- `.gitignore`: add `datafiles/`, so the 52 MB original is never committed.

**Tests:** a program below, above, exactly equal to the benchmark (passes) and without data; certificates use the right benchmark; tipped and graduate notes; counts under `limit`; unknown UNITID; college not in ED's file; malformed input through `mcp.call_tool`; altered bundled file rejected; memory use on the 512 MB hosted machine.

**Validation:** compare every row for the three test colleges with the raw workbook, using a separate script.

## 6. Owner decisions (2026-12-15)

1. **Approved:** this design, including shipping the trimmed ED data inside the package.
2. **Approved:** build this before change-feed Milestone 1.
3. **Approved:** the `no_data` wording in section 4. Most gaps come from IRS privacy limits on small groups. ED expects about 61,900 programs to be subject to the rule, 32% of them without earnings in this file, and expects to have data for many of those once it pools more graduates.

Release, push and deploy each need separate confirmation.

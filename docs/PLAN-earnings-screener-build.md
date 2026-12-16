# Earnings Test Screener Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `screen_earnings_test` to the labor-market server: one college's programs against the federal earnings benchmark, from ED's preview data.

**Architecture:** An owner-run script turns ED's workbook into a small, checksummed, compressed CSV inside the package. The tool resolves UNITID to OPEID6 through the Scorecard API, then scans the bundled file for that college. No new network host.

**Tech Stack:** Python 3.11+, existing dependencies only (mcp, httpx, pydantic, openpyxl); standard-library `gzip`, `csv`, `hashlib`, `importlib.resources`.

**Spec:** `docs/PLAN-earnings-screener.md`

## Global Constraints

- All of `AGENTS.md` applies. Failures the client should see are `ToolError`. Test input validation through `mcp.call_tool`.
- Results are only `below_benchmark`, `at_or_above_benchmark`, `no_data`. Never "failing" or "low-earning" for a result.
- `no_data` copy, verbatim: "No data in the preview. This program may still be tested when ED combines more years of graduates."
- Benchmark column is `ge_earn_test_bm_algn`; flag is `mstr_obbb_fail_cip2_wageb`; earnings is `md_earn_wne_p4`; count is `count_wne_p4`.
- Never commit `datafiles/`. Commit by path; `AGENTS.md` has an unrelated uncommitted change to leave alone.
- Commits use the configured git identity with no `Co-Authored-By` or `Claude-Session` lines (owner's standing rule). No push, publish or deploy without a separate yes.
- Test-college names stay out of committed files; tests use invented colleges.

## Review Focus

1. College is in Scorecard but not in ED's file: a `not_found` null, not an empty "all clear" (Task 2).
2. `limit` hides rows: counts still cover every program, and a warning says how many are hidden (Task 2).
3. Every program lacks data: the response leads with that, and the below-benchmark count is not presented alone (Task 2).
4. Scorecard is down or the demo key is exhausted: `ToolError` with the existing key advice (Task 2).
5. Leading-zero codes (`183` is 01.83, `2660` is 002660): padded, never mismatched (Task 1).

## Files

- Create `servers/highered-labor-market/scripts/build_ppd.py`: workbook to bundled file. Not shipped in the wheel.
- Create `servers/highered-labor-market/src/highered_labor_market/data/ppd2026.csv.gz` and `ppd2026.json` (source URL, source SHA-256, data SHA-256, row count, build date).
- Create `src/highered_labor_market/sources/ppd.py`: read and verify the bundled file.
- Modify `src/highered_labor_market/sources/scorecard.py`, `server.py`, `pyproject.toml`.
- Create `tests/test_earnings_screen.py`; modify `tests/test_security.py` (tool list) and `tests/conftest.py`.
- Documentation and hosted files are listed in Task 3.

---

### Task 1: Bundled data and reader

**Interfaces:**
- Produces: `ppd.for_opeid6(opeid6: str) -> list[dict]` with keys `name, cip4, program, credential_level (int), completers (int|None), median (int|None), benchmark (int|None), benchmark_type (str), no_state_field_benchmark (bool)`; `ppd.META: dict`; `ppd.DataError(UpstreamError)`.
- Produces: `build_ppd.convert(rows: Iterable[dict]) -> list[list[str]]`, which raises `ValueError` on any check failure.

- [ ] **Step 1: Write failing tests** for `convert` (load the script with `importlib.util.spec_from_file_location`):
  - `test_codes_are_padded`: opeid6 `2660` gives `002660`; cip4 `183` gives `01.83`; `5138` gives `51.38`.
  - `test_flag_disagreement_stops_the_build`: earnings 20000, benchmark 30000, flag `0` raises `ValueError`.
  - `test_equal_to_benchmark_agrees_with_flag_zero`: earnings 30000, benchmark 30000, flag `0` is accepted.
  - `test_missing_column_unknown_level_and_duplicate_key_are_refused`: each raises `ValueError`.
- [ ] **Step 2: Write failing tests** for the reader, using a small file written to `tmp_path` by the same writer:
  - `test_reader_returns_only_that_college`: `for_opeid6("002660")` does not return `026600` or `012660`.
  - `test_altered_data_is_refused`: changing one byte raises `DataError`, whose text contains no path.
  - `test_bundled_file_matches_its_manifest`: the shipped file has 209,321 rows, 49,860 with a median and 2,880 below benchmark.
- [ ] **Step 3: Run** `PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_earnings_screen.py`. Expected: failures for the missing modules.
- [ ] **Step 4: Implement `build_ppd.py`.** Usage: `build_ppd.py <workbook>`. Refuse a workbook whose SHA-256 is not the one in the spec unless `--new-release` is given. Map ED's levels to 1-8: Undergrad Certificate, Associate, Bachelor, Post-Bacc Certificate, Master's, Doctoral, First Professional Degree, Graduate Certificate. Collapse repeated whitespace in names. Set `no_state_field_benchmark` when the level is 5, 6, 7 or 8 and `ba_state_field_mdn_cip2_wageb` is blank; expect 2,995 such rows. Sort by opeid6, cip4, level; write gzip with `mtime=0` so the output is reproducible.
- [ ] **Step 5: Implement `ppd.py`.** Verify the SHA-256 once per process. On each call, stream the gzip and parse only lines that start with `<opeid6>,`, so the 18 MB of text is never held in memory.
- [ ] **Step 6: Build the real file**, add `{ file = "src/**/*.gz" }` and `{ file = "src/**/*.json" }` to uv `cache-keys`, and add `datafiles/` to `.gitignore`.
- [ ] **Step 7: Run the tests and `ruff check .`.** Expected: all pass. Run `uv build --wheel` into the scratchpad and confirm the wheel contains both data files and no workbook.
- [ ] **Step 8: Commit** `Earnings screener: bundled ED preview data and reader`.

### Task 2: The tool

**Interfaces:**
- Consumes: `ppd.for_opeid6`, `ppd.META`, `ppd.DataError`.
- Produces: `scorecard.opeid6(guard: Guard, unitid: str) -> tuple[dict | None, str]`, where the dict is `{"name", "opeid6"}` with `opeid6` `None` unless it is six ASCII digits. Requests `id,school.name,ope6_id` only.
- Produces: `screen_earnings_test(unitid: UnitId, credential: Credential | None = None, limit: Annotated[int, Field(ge=1, le=100)] = 50) -> dict`, title "Earnings test preview".

`data` holds `unitid`, `name`, `name_in_ed_file`, `opeid6`, `counts` (`programs`, `below_benchmark`, `at_or_above_benchmark`, `no_data`), `units`, `columns`, `rows`, `rule_context`. Columns: `cip4, program, credential_level, credential, completers_counted, median_earnings_4yr, benchmark, benchmark_type, gap_dollars, gap_percent, preview_result, notes`.

- [ ] **Step 1: Write failing tests** with an invented college, all through `mcp.call_tool`:
  - `test_below_above_equal_and_no_data`: medians 24000, 30000, 45000 and blank against 30000 give `below_benchmark` with gap -6000 and -20.0, two `at_or_above_benchmark` (first gap 0), and `no_data` with null gaps.
  - `test_order_is_largest_shortfall_then_smallest_margin_then_no_data`.
  - `test_counts_ignore_limit_and_hidden_rows_are_warned`: 4 programs, `limit=1`; counts total 4 and a warning says 1 of 4 is shown.
  - `test_credential_filter_applies_to_rows_and_counts`.
  - `test_all_no_data_is_not_an_all_clear`: the first warning contains the verbatim `no_data` copy, and `nulls` has kind `suppressed` with the count.
  - `test_tipped_note`: 12.04, 12.05, 12.06, 51.35 and 52.09 carry a note containing "may qualify"; 51.38 does not.
  - `test_graduate_note`: present only when `no_state_field_benchmark` is true.
  - `test_college_missing_from_ed_file_and_missing_opeid`: each gives a `not_found` null and no counts of zero.
  - `test_unknown_unitid_and_scorecard_failure_are_tool_errors`: the failure includes `DEMO_NOTE` when no key is set.
  - `test_every_response_says_preview_not_determination`: warnings include "not ED's determination", "two of any three", "six-digit" and "several campuses".
  - `test_bad_inputs_rejected_before_network`: `99900`, full-width digits, trailing newline, credential 0 and 9, limit 0 and 101.
  - `test_words_failing_and_low_earning_never_describe_a_result`: neither word appears in any row.
- [ ] **Step 2: Run them.** Expected: FAIL, tool not found.
- [ ] **Step 3: Implement** `scorecard.opeid6` and the tool. `rule_context` states the two-of-three rule, the 50% institution test as "not calculated here", and the July 1, 2027 effective date, citing 91 FR 40136. Two `sources`: ED's file (source URL, build metadata) and Scorecard for the ID lookup. The description says what it does and gives no instructions to Claude.
- [ ] **Step 4: Add the tool** to the expected set in `test_security.py`, and add it to the server `instructions` "Covers" text.
- [ ] **Step 5: Run the whole suite and ruff.** Expected: all pass.
- [ ] **Step 6: Mutation check.** Change `<` to `<=` in the comparison, then drop the count-before-limit order; confirm a test fails each time, and restore.
- [ ] **Step 7: Commit** `Earnings screener: screen_earnings_test tool`.

### Task 3: Validation, documentation and hosted copy

- [ ] **Step 1: Independent check.** A scratchpad script, importing nothing from the package, compares every row for the three test colleges with the raw workbook. Expected: zero differences. Record only the counts in `testing.md`.
- [ ] **Step 2: Confirm the cohort.** Read the graduating years, tax year and dollar year from ED's technical appendix and codebook in `datafiles/`. Add them as `ppd.COHORT` and to `as_of`, with a test. **Release blocker:** if the two files are not there, stop and ask the owner.
- [ ] **Step 3: Documentation.** README (tool row, limits), SKILL.md (when to use it; quote "preview"; never read no data as a pass), testing.md, `docs/sources.md`, `docs/threat-model.md` (bundled data, checksum, no new host), and `docs/PLAN-m7.md` line 81 (the earlier "do not build" is superseded).
- [ ] **Step 4: Plugin copies.** Copy SKILL.md to `plugin-hosted/skills/highered-labor-market/`; set the plugin version to 0.1.2; change 29 tools to 30 in `plugin-hosted/README.md`. Search for other tool counts and update the current ones.
- [ ] **Step 5: Version.** Labor-market 0.1.1 to 0.2.0 in `pyproject.toml` and `server.json`; refresh both lock files.
- [ ] **Step 6: Hosted.** In `servers/highered-hosted`: `uv sync --no-editable --reinstall-package heronhex-labor`, update the tool list test, run the suite. Add a hosted test that the installed package can read its bundled file. No pre-warm entry: nothing is downloaded.
- [ ] **Step 7: Memory.** Measure peak memory for ten screens in one process. Expected: under 50 MB above the idle server.
- [ ] **Step 8: Run all affected suites, ruff and gitleaks on staged files; commit** `Earnings screener: validation, docs, hosted copy`.
- [ ] **Step 9: Stop.** Report what works, what is unverified and what was skipped. Push, PyPI and deploy each wait for the owner.

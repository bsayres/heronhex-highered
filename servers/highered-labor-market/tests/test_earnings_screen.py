import gzip
import importlib.util
import json
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from highered_labor_market import server
from highered_labor_market.sources import ppd

ROOT = Path(__file__).resolve().parents[1]


def builder():
    spec = importlib.util.spec_from_file_location("build_ppd", ROOT / "scripts" / "build_ppd.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ed_row(**kw) -> dict:
    """One row as ED's workbook has it (numbers as numbers, blanks as None)."""
    row = {"opeid6": 2660, "instnm": "Example  College", "cip4": 5138, "cip4_title": "Registered Nursing  Other.      ", "credlev": "Associate", "count_wne_p4": 20,
           "md_earn_wne_p4": 45000, "ge_earn_test_bm_algn": 30000, "mstr_obbb_fail_cip2_wageb": 0, "which_test_cip2_wageb": "Same-State HS Median",
           "hs_state_mdn_cip2_wageb": 30000, "hs_nat_mdn_cip2_wageb": 34808, "ba_state_field_mdn_cip2_wageb": 50000}
    return {**row, **kw}


def test_codes_are_padded_and_names_tidied():
    b = builder()
    out = dict(zip(b.COLUMNS, b.convert([ed_row(cip4=183)])[0], strict=True))
    assert out["opeid6"] == "002660" and out["cip4"] == "01.83"
    assert out["name"] == "Example College" and out["program"] == "Registered Nursing Other."
    assert dict(zip(b.COLUMNS, b.convert([ed_row()])[0], strict=True))["cip4"] == "51.38"


@pytest.mark.parametrize("bad", [
    {"md_earn_wne_p4": 20000},  # below the benchmark, but ED's flag says pass
    {"mstr_obbb_fail_cip2_wageb": 1},  # above, flagged as a fail
    {"mstr_obbb_fail_cip2_wageb": None},  # earnings without a flag
    {"md_earn_wne_p4": None},  # a flag without earnings
    {"ge_earn_test_bm_algn": None},  # earnings with nothing to compare to
])
def test_flag_disagreement_stops_the_build(bad):
    with pytest.raises(ValueError, match="flag"):
        builder().convert([ed_row(**bad)])


def test_equal_to_the_benchmark_agrees_with_a_pass():
    assert builder().convert([ed_row(md_earn_wne_p4=30000)])


def test_missing_column_unknown_level_and_duplicate_key_are_refused():
    b = builder()
    short = ed_row()
    del short["ge_earn_test_bm_algn"]
    for rows in ([short], [ed_row(credlev="Diploma")], [ed_row(), ed_row()], [ed_row(opeid6="12x")], [ed_row(cip4=51380)]):
        with pytest.raises(ValueError):
            b.convert(rows)


def test_certificates_get_the_benchmark_type_their_number_matches():
    b = builder()
    kind = lambda **kw: dict(zip(b.COLUMNS, b.convert([ed_row(credlev="Undergrad Certificate", which_test_cip2_wageb="Not Listed in Section 84001", **kw)])[0], strict=True))["benchmark_type"]
    assert kind() == "Same-State HS Median"
    assert kind(ge_earn_test_bm_algn=34808) == "National HS Median"
    assert kind(hs_state_mdn_cip2_wageb=34808, ge_earn_test_bm_algn=34808) == "HS Median (state and national are equal)"
    with pytest.raises(ValueError, match="benchmark"):
        kind(ge_earn_test_bm_algn=31000)


def test_missing_state_field_benchmark_is_marked_for_graduate_levels_only():
    b = builder()
    mark = lambda level, field: dict(zip(b.COLUMNS, b.convert([ed_row(credlev=level, ba_state_field_mdn_cip2_wageb=field)])[0], strict=True))["no_state_field_benchmark"]
    assert mark("Master's", None) == "1" and mark("Master's", 50000) == "0" and mark("Bachelor", None) == "0"


@pytest.fixture
def small_file(tmp_path, monkeypatch):
    b = builder()
    rows = b.convert([ed_row(), ed_row(opeid6=26600), ed_row(opeid6=12660, instnm="Hall 002660, Annex"), ed_row(cip4=5200, md_earn_wne_p4=None, count_wne_p4=None, mstr_obbb_fail_cip2_wageb=None)])
    b.write(rows, tmp_path, source_sha256="0" * 64, built="2026-01-01")
    monkeypatch.setattr(ppd, "DIR", tmp_path)
    ppd.reset()
    yield tmp_path
    ppd.reset()


def test_reader_returns_only_that_college_with_typed_values(small_file):
    got = ppd.for_opeid6("002660")
    assert [r["cip4"] for r in got] == ["51.38", "52.00"]
    assert got[0] == {"name": "Example College", "cip4": "51.38", "program": "Registered Nursing Other.", "credential_level": 2, "completers": 20, "median": 45000,
                      "benchmark": 30000, "benchmark_type": "Same-State HS Median", "no_state_field_benchmark": False}
    assert got[1]["median"] is None and got[1]["completers"] is None and got[1]["benchmark"] == 30000
    assert ppd.for_opeid6("999999") == []


@pytest.mark.parametrize("bad", ["2660", "00266", "0026600", "００２６６０", "002660\n", ""])
def test_reader_refuses_a_malformed_id(small_file, bad):
    with pytest.raises(ValueError):
        ppd.for_opeid6(bad)


def test_altered_or_missing_data_is_refused_without_naming_a_path(small_file):
    f = small_file / ppd.DATA_NAME
    raw = gzip.decompress(f.read_bytes())
    f.write_bytes(gzip.compress(raw.replace(b"45000", b"95000")))
    ppd.reset()
    with pytest.raises(ppd.DataError) as e:
        ppd.for_opeid6("002660")
    assert str(small_file) not in str(e.value)
    f.unlink()
    ppd.reset()
    with pytest.raises(ppd.DataError) as e:
        ppd.for_opeid6("002660")
    assert str(small_file) not in str(e.value)


def test_build_output_is_reproducible(tmp_path):
    b = builder()
    for d in ("a", "b"):
        (tmp_path / d).mkdir()
        b.write(b.convert([ed_row()]), tmp_path / d, source_sha256="0" * 64, built="2026-01-01")
    assert (tmp_path / "a" / ppd.DATA_NAME).read_bytes() == (tmp_path / "b" / ppd.DATA_NAME).read_bytes()


def test_bundled_file_matches_its_manifest_and_the_published_counts():
    meta = json.loads((ppd.DIR / ppd.META_NAME).read_text())
    rows = gzip.decompress((ppd.DIR / ppd.DATA_NAME).read_bytes()).decode().splitlines()[1:]
    import csv
    parsed = list(csv.reader(rows))
    col = {c: i for i, c in enumerate(ppd.COLUMNS)}
    tested = [r for r in parsed if r[col["median"]]]
    assert len(parsed) == meta["rows"] == 209321 and len({r[0] for r in parsed}) == 5096
    assert len(tested) == 49860 and sum(int(r[col["median"]]) < int(r[col["benchmark"]]) for r in tested) == 2880
    assert sum(r[col["no_state_field_benchmark"]] == "1" for r in parsed) == 2995
    assert meta["source_sha256"] == "d74a6a2b9f24ed867b1d0aeb21f685202dfaffbe08609455523fce51f2d5fa4f"


# --- the tool -----------------------------------------------------------------------------------------------------------------
NO_DATA = "No data in the preview. This program may still be tested when ED combines more years of graduates."
BLANK = {"md_earn_wne_p4": None, "count_wne_p4": None, "mstr_obbb_fail_cip2_wageb": None}


def program(cip4, median, level="Associate", **kw) -> dict:
    if median is None:
        return ed_row(opeid6=999, instnm="Test Community College A", cip4=cip4, credlev=level, **{**BLANK, **kw})
    bench = kw.get("ge_earn_test_bm_algn", 30000)
    return ed_row(opeid6=999, instnm="Test Community College A", cip4=cip4, credlev=level, md_earn_wne_p4=median, mstr_obbb_fail_cip2_wageb=int(median < bench), **kw)


@pytest.fixture
def screen(upstream, tmp_path, monkeypatch):
    """Returns a function that installs a set of programs for UNITID 999001 and runs the tool through the MCP layer."""
    upstream.scorecard["results"][0]["ope6_id"] = "000999"
    b = builder()

    async def run(rows, **args):
        b.write(b.convert(rows), tmp_path, source_sha256="0" * 64, built="2026-01-01")
        monkeypatch.setattr(ppd, "DIR", tmp_path)
        ppd.reset()
        res = await server.mcp.call_tool("screen_earnings_test", {"unitid": "999001", **args})
        return json.loads(res.content[0].text)

    yield run
    ppd.reset()


def table(r) -> list[dict]:
    return [dict(zip(r["data"]["columns"], row, strict=True)) for row in r["data"]["rows"]]


MIX = [program(5200, None), program(1100, 45000), program(4200, 24000), program(2400, 30000), program(4300, 28000)]


async def test_below_above_equal_and_no_data(screen):
    r = await screen(MIX)
    by = {x["cip4"]: x for x in table(r)}
    assert (by["42.00"]["preview_result"], by["42.00"]["gap_dollars"], by["42.00"]["gap_percent"]) == ("below_benchmark", -6000, -20.0)
    assert (by["24.00"]["preview_result"], by["24.00"]["gap_dollars"]) == ("at_or_above_benchmark", 0)
    assert (by["11.00"]["preview_result"], by["11.00"]["gap_dollars"], by["11.00"]["gap_percent"]) == ("at_or_above_benchmark", 15000, 50.0)
    assert by["42.00"]["completers_counted"] == 20 and by["42.00"]["median_earnings_4yr"] == 24000 and by["42.00"]["benchmark_type"] == "Same-State HS Median"
    nd = by["52.00"]
    assert nd["preview_result"] == "no_data" and nd["median_earnings_4yr"] is None and nd["gap_dollars"] is None and nd["gap_percent"] is None and nd["benchmark"] == 30000
    assert NO_DATA in nd["notes"]
    assert r["data"]["counts"] == {"programs": 5, "below_benchmark": 2, "at_or_above_benchmark": 2, "no_data": 1}


async def test_order_is_largest_shortfall_then_smallest_margin_then_no_data(screen):
    assert [x["cip4"] for x in table(await screen(MIX))] == ["42.00", "43.00", "24.00", "11.00", "52.00"]


async def test_counts_ignore_limit_and_hidden_rows_are_warned(screen):
    r = await screen(MIX, limit=1)
    assert len(r["data"]["rows"]) == 1 and r["data"]["counts"]["programs"] == 5 and r["data"]["counts"]["below_benchmark"] == 2
    assert any("1 of 5 programs" in w for w in r["warnings"])


async def test_credential_filter_applies_to_rows_and_counts(screen):
    r = await screen([*MIX, program(5100, 20000, "Undergrad Certificate")], credential=1)
    assert [x["cip4"] for x in table(r)] == ["51.00"] and r["data"]["counts"] == {"programs": 1, "below_benchmark": 1, "at_or_above_benchmark": 0, "no_data": 0}


async def test_a_filter_that_matches_nothing_is_a_null_not_an_all_clear(screen):
    r = await screen(MIX, credential=6)
    assert r["data"]["counts"] is None and r["data"]["rows"] == [] and r["nulls"][0]["kind"] == "not_found" and "filter" in r["nulls"][0]["reason"]


async def test_all_no_data_is_not_an_all_clear(screen):
    r = await screen([program(5200, None), program(1100, None)])
    assert NO_DATA in r["warnings"][0] and "2 of 2" in r["warnings"][0]
    n = [x for x in r["nulls"] if x["field"] == "median_earnings_4yr"]
    assert n[0]["kind"] == "not_reported" and "2 of 2" in n[0]["reason"]


async def test_tipped_note_marks_only_fields_on_the_delay_list(screen):
    tipped = [1204, 1205, 1206, 5135, 5209]
    r = await screen([program(c, 20000) for c in tipped] + [program(5138, 20000)])
    by = {x["cip4"]: x["notes"] for x in table(r)}
    assert all("may qualify" in by[f"{str(c)[:2]}.{str(c)[2:]}"] for c in tipped) and "may qualify" not in by["51.38"]


async def test_graduate_note_only_without_a_state_field_benchmark(screen):
    ba = {"which_test_cip2_wageb": "Same-State BA Median", "ge_earn_test_bm_algn": 50000}
    r = await screen([program(5200, 40000, "Master's", ba_state_field_mdn_cip2_wageb=None, **ba), program(1100, 40000, "Master's", **ba)])
    by = {x["cip4"]: x["notes"] for x in table(r)}
    assert "may exempt" in by["52.00"] and "may exempt" not in by["11.00"]


async def test_college_missing_from_the_ed_file(screen):
    r = await screen([ed_row(opeid6=5)])
    assert r["data"]["counts"] is None and r["data"]["rows"] == [] and r["nulls"][0]["kind"] == "not_found" and r["data"]["opeid6"] == "000999"


@pytest.mark.parametrize("bad", [None, "", "999", "00０999", 999])
async def test_missing_or_malformed_opeid(screen, upstream, bad):
    upstream.scorecard["results"][0]["ope6_id"] = bad
    r = await screen(MIX)
    assert r["data"]["counts"] is None and r["data"]["opeid6"] is None and r["nulls"][0]["kind"] == "not_found"


async def test_unknown_unitid_and_scorecard_failure_are_tool_errors(screen, upstream, monkeypatch):
    with pytest.raises(ToolError, match="UNITID not found"):
        await server.mcp.call_tool("screen_earnings_test", {"unitid": "999002"})
    monkeypatch.delenv("COLLEGE_SCORECARD_API_KEY")
    upstream.scorecard = []
    with pytest.raises(ToolError, match="DEMO_KEY"):
        await server.mcp.call_tool("screen_earnings_test", {"unitid": "999001"})


async def test_altered_data_is_a_tool_error(screen, tmp_path):
    await screen(MIX)
    (tmp_path / ppd.DATA_NAME).write_bytes(b"x")
    ppd.reset()
    with pytest.raises(ToolError, match="checksum"):
        await server.mcp.call_tool("screen_earnings_test", {"unitid": "999001"})


async def test_every_response_says_preview_not_determination(screen):
    for rows in (MIX, [program(5200, None)], [ed_row(opeid6=5)]):
        text = " ".join((await screen(rows))["warnings"])
        assert all(s in text for s in ("not ED's determination", "two of any three", "six-digit", "several campuses"))


async def test_the_institution_level_test_is_explained_and_not_calculated(screen):
    c = (await screen(MIX))["data"]["rule_context"]
    assert "at least half" in c["institution_test"] and "not calculated" in c["institution_test"] and "July 1, 2027" in c["effective"] and "91 FR 40136" in c["citation"]


async def test_formal_categories_never_describe_a_result(screen):
    blob = json.dumps(table(await screen([*MIX, program(1204, 20000)]))).lower()
    assert "failing" not in blob and "low-earning" not in blob and "fails" not in blob


async def test_sources_name_the_ed_file_and_the_id_lookup(screen, upstream):
    r = await screen(MIX)
    assert "PPD:2026" in r["source"] and r["source_url"].startswith("https://www.ed.gov/") and len(r["sources"]) == 2
    assert {q.url.host for q in upstream.requests} == {"api.data.gov"}


@pytest.mark.parametrize("args", [{"unitid": "99900"}, {"unitid": "９９９００１"}, {"unitid": "999001\n"}, {"unitid": "999001", "credential": 0}, {"unitid": "999001", "credential": 9},
                                  {"unitid": "999001", "limit": 0}, {"unitid": "999001", "limit": 101}, {}])
async def test_bad_screen_inputs_rejected_before_network(upstream, args):
    with pytest.raises(ToolError):
        await server.mcp.call_tool("screen_earnings_test", args)
    assert not upstream.requests


async def test_the_graduates_years_and_dollars_are_stated(screen):
    r = await screen(MIX)
    assert "2017-18 and 2018-19" in r["as_of"] and "2022 and 2023" in r["as_of"] and "2024 dollars" in r["as_of"]
    assert "Title IV" in r["data"]["population"] and "57" in r["data"]["population"]
    assert any("statistical noise" in w for w in r["warnings"])


async def test_the_institution_test_names_its_exceptions_and_appeal(screen):
    c = (await screen(MIX))["data"]["rule_context"]
    t = c["institution_test"]
    assert "five most recently completed award years" in t and "at least five years" in t and "appeal" in t and "668.14(h)" in c["citation"]


async def test_small_program_pooling_is_stated(screen):
    w = " ".join((await screen(MIX))["warnings"])
    assert "fewer than 30" in w and "same 4-digit CIP" in w and "separately" not in w


async def test_coverage_and_newer_graduates_are_stated(screen):
    w = " ".join((await screen(MIX))["warnings"])
    assert "61,900 of the 209,321" in w and "does not mark" in w and "2020-21" in w


async def test_a_missing_benchmark_is_a_null_with_a_reason(screen):
    r = await screen([program(5200, None, "Undergrad Certificate", ge_earn_test_bm_algn=None, which_test_cip2_wageb="Not Listed in Section 84001"), program(1100, 45000)])
    n = {x["field"]: x for x in r["nulls"]}
    assert n["benchmark"]["kind"] == "not_reported" and "1 of 2" in n["benchmark"]["reason"]
    assert "benchmark" not in {x["field"] for x in (await screen(MIX))["nulls"]}


async def test_the_reason_for_missing_earnings_is_not_claimed(screen):
    n = next(x for x in (await screen(MIX))["nulls"] if x["field"] == "median_earnings_4yr")
    assert n["kind"] == "not_reported" and "gives no reason" in n["reason"] and "gap" in n["reason"] and "Not a pass" in n["reason"]

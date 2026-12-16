import gzip
import importlib.util
import json
from pathlib import Path

import pytest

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
    rows = b.convert([ed_row(), ed_row(opeid6=26600), ed_row(opeid6=12660), ed_row(cip4=5200, md_earn_wne_p4=None, count_wne_p4=None, mstr_obbb_fail_cip2_wageb=None)])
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

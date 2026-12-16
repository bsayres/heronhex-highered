"""Owner-run: turn ED's "Debt, Earnings, and Earnings Test Metrics" workbook into the small file the server ships.

    python scripts/build_ppd.py ../../datafiles/<workbook>.xlsx

Download the workbook in a browser first (ed.gov refuses automated requests). Every pass/fail flag is recomputed from the earnings and
the benchmark, and any disagreement stops the build. Not part of the installed package.
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from highered_labor_market.sources.ppd import COLUMNS, DATA_NAME, META_NAME

SOURCE_URL = "https://www.ed.gov/media/document/ahead-session-2-program-performance-data-debt-earnings-and-earnings-test-metrics-112908.xlsx"
KNOWN_SHA256 = "d74a6a2b9f24ed867b1d0aeb21f685202dfaffbe08609455523fce51f2d5fa4f"
LEVELS = {"Undergrad Certificate": 1, "Associate": 2, "Bachelor": 3, "Post-Bacc Certificate": 4, "Master's": 5, "Doctoral": 6, "First Professional Degree": 7,
          "Graduate Certificate": 8}
NEEDED = ["opeid6", "instnm", "cip4", "cip4_title", "credlev", "count_wne_p4", "md_earn_wne_p4", "ge_earn_test_bm_algn", "mstr_obbb_fail_cip2_wageb",
          "which_test_cip2_wageb", "hs_state_mdn_cip2_wageb", "hs_nat_mdn_cip2_wageb", "ba_state_field_mdn_cip2_wageb"]
UNLISTED = "Not Listed in Section 84001"  # ED's label for certificates, which it still compares with a high school median


def _num(v, what: str) -> int | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not re.fullmatch(r"[0-9]+(\.0+)?", str(v)):
        raise ValueError(f"{what} is not a whole number: {v!r}")
    return int(float(v))


def _code(v, width: int, what: str) -> str:
    s = str(v)
    if not re.fullmatch(rf"[0-9]{{1,{width}}}", s):
        raise ValueError(f"{what} is not a code of up to {width} digits: {v!r}")
    return s.zfill(width)


def _text(v) -> str:
    return " ".join(str(v or "").split())


def _benchmark_type(r: dict, benchmark: int | None) -> str:
    label = _text(r["which_test_cip2_wageb"])
    if label != UNLISTED or benchmark is None:
        return "" if benchmark is None else label
    state, nation = benchmark == _num(r["hs_state_mdn_cip2_wageb"], "state median"), benchmark == _num(r["hs_nat_mdn_cip2_wageb"], "national median")
    if state and nation:
        return "HS Median (state and national are equal)"
    if state or nation:
        return "Same-State HS Median" if state else "National HS Median"
    raise ValueError(f"A certificate benchmark of {benchmark} matches neither high school median")


def convert(rows: Iterable[dict]) -> list[list[str]]:
    out, seen = [], set()
    for r in rows:
        missing = [c for c in NEEDED if c not in r]
        if missing:
            raise ValueError(f"Missing columns: {', '.join(missing)}")
        if r["credlev"] not in LEVELS:
            raise ValueError(f"Unknown credential level: {r['credlev']!r}")
        level, opeid, cip = LEVELS[r["credlev"]], _code(r["opeid6"], 6, "opeid6"), _code(r["cip4"], 4, "cip4")
        if (opeid, cip, level) in seen:
            raise ValueError(f"Duplicate program: {opeid} {cip} level {level}")
        seen.add((opeid, cip, level))
        median, benchmark, flag = _num(r["md_earn_wne_p4"], "earnings"), _num(r["ge_earn_test_bm_algn"], "benchmark"), _num(r["mstr_obbb_fail_cip2_wageb"], "flag")
        expected = None if median is None else (-1 if benchmark is None else int(median < benchmark))
        if expected != flag:
            raise ValueError(f"ED's flag does not match its own numbers: {opeid} {cip} level {level}")
        no_field = level >= 5 and _num(r["ba_state_field_mdn_cip2_wageb"], "state field median") is None
        out.append([opeid, _text(r["instnm"]), f"{cip[:2]}.{cip[2:]}", _text(r["cip4_title"]), str(level), *("" if v is None else str(v) for v in (_num(r["count_wne_p4"], "count"), median, benchmark)),
                    _benchmark_type(r, benchmark), str(int(no_field))])
    return sorted(out, key=lambda x: (x[0], x[2], x[4]))


def write(rows: list[list[str]], folder: Path, source_sha256: str, built: str) -> None:
    text = io.StringIO()
    w = csv.writer(text, lineterminator="\n")
    w.writerow(COLUMNS)
    w.writerows(rows)
    data = gzip.compress(text.getvalue().encode("utf-8"), compresslevel=9, mtime=0)
    (folder / DATA_NAME).write_bytes(data)
    manifest = {"source_url": SOURCE_URL, "source_sha256": source_sha256, "data_sha256": hashlib.sha256(data).hexdigest(), "rows": len(rows), "built": built}
    (folder / META_NAME).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def read_workbook(path: Path) -> Iterable[dict]:
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    header = [str(c) for c in next(it)]
    for values in it:
        yield dict(zip(header, values, strict=True))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("workbook", type=Path)
    p.add_argument("--new-release", action="store_true", help="accept a workbook other than the one this was written for")
    a = p.parse_args()
    digest = hashlib.sha256(a.workbook.read_bytes()).hexdigest()
    if digest != KNOWN_SHA256 and not a.new_release:
        sys.exit(f"Unknown workbook (SHA-256 {digest}). If ED has published a new release, check its documentation, then pass --new-release.")
    rows = convert(read_workbook(a.workbook))
    folder = Path(__file__).resolve().parents[1] / "src" / "highered_labor_market" / "data"
    write(rows, folder, digest, datetime.now(UTC).date().isoformat())
    print(f"{len(rows)} programs, {sum(1 for r in rows if r[6])} with earnings, {sum(1 for r in rows if r[6] and int(r[6]) < int(r[7]))} below benchmark")


if __name__ == "__main__":
    main()

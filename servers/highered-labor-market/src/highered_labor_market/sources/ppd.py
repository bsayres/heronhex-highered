"""ED's 2026 Program Performance Data (PPD:2026): a trimmed copy that ships with the package, because ed.gov refuses automated downloads.

Built by scripts/build_ppd.py from the workbook the owner downloads by hand. The manifest holds the checksum, which is verified before
the first read. The file is streamed and only the asked-for college's lines are parsed, so it is never held in memory whole."""
import csv
import gzip
import hashlib
import json
import re
from pathlib import Path

from ..http import UpstreamError

DIR = Path(__file__).resolve().parent.parent / "data"
DATA_NAME, META_NAME = "ppd2026.csv.gz", "ppd2026.json"
COLUMNS = ["opeid6", "name", "cip4", "program", "credential_level", "completers", "median", "benchmark", "benchmark_type", "no_state_field_benchmark"]
SOURCE = "2026 Program Performance Data (PPD:2026), debt, earnings and earnings test metrics (U.S. Department of Education)"
AS_OF = "PPD:2026, January 2026 release"
_meta: dict | None = None


class DataError(UpstreamError):
    pass


def reset() -> None:  # tests point DIR at another folder
    global _meta
    _meta = None


def meta() -> dict:
    """The manifest, returned only once the data file's checksum has been confirmed."""
    global _meta
    if _meta is None:
        try:
            m = json.loads((DIR / META_NAME).read_text(encoding="utf-8"))
            digest = hashlib.sha256((DIR / DATA_NAME).read_bytes()).hexdigest()
        except (OSError, ValueError):
            raise DataError("The bundled earnings test data could not be read. Reinstall the server.") from None
        if digest != m.get("data_sha256"):
            raise DataError("The bundled earnings test data does not match its checksum, so it was not used. Reinstall the server.")
        _meta = m
    return _meta


def _int(v: str) -> int | None:
    return int(v) if v else None


def for_opeid6(opeid6: str) -> list[dict]:
    if not re.fullmatch(r"[0-9]{6}", opeid6):
        raise ValueError("opeid6 must be six digits")
    meta()
    with gzip.open(DIR / DATA_NAME, "rt", encoding="utf-8", newline="") as f:
        lines = [line for line in f if line.startswith(opeid6 + ",")]
    out = []
    for values in csv.reader(lines):
        r = dict(zip(COLUMNS, values, strict=True))
        out.append({"name": r["name"], "cip4": r["cip4"], "program": r["program"], "credential_level": int(r["credential_level"]), "completers": _int(r["completers"]),
                    "median": _int(r["median"]), "benchmark": _int(r["benchmark"]), "benchmark_type": r["benchmark_type"],
                    "no_state_field_benchmark": r["no_state_field_benchmark"] == "1"})
    return out

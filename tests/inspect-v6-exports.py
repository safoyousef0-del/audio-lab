"""Check whether two untouched V6 exports describe the same session snapshot."""
import argparse
import csv
from hashlib import sha256
import io
import json
from math import isclose, isfinite
from pathlib import Path

COLUMNS = ("timeMs", "segment", "f", "note", "cents", "quality", "shortWindow", "reason")
NUMERIC = {"timeMs", "segment", "f", "cents", "quality"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_snapshot(json_bytes, csv_bytes):
    export = json.loads(json_bytes)
    require(export.get("version") == 5 and export.get("engineVersion") == 6, "Unexpected V6 export schema")
    reader = csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"), newline=""))
    require(tuple(reader.fieldnames or ()) == COLUMNS, "CSV header does not match V6")
    rows = list(reader)
    timeline = export["timeline"]
    require(len(rows) == len(timeline), "Row counts differ. Export both files again after stopping capture.")
    previous = None
    voiced = []
    for i, (csv_row, json_row) in enumerate(zip(rows, timeline, strict=True), 1):
        require(None not in csv_row and None not in csv_row.values(), f"Malformed CSV row {i}")
        for key in COLUMNS:
            original = json_row.get(key)
            if original is None:
                matches = csv_row[key] == ""
            elif key in NUMERIC:
                matches = (type(original) in (int, float) and isfinite(original) and csv_row[key] != ""
                           and float(csv_row[key]) == original)
            elif key == "shortWindow":
                matches = type(original) is bool and csv_row[key] == str(original).lower()
            else:
                matches = csv_row[key] == original
            require(matches, f"Row {i} differs in {key}")
        point = (json_row["timeMs"], json_row["segment"])
        require(all(type(value) is int and value >= 0 for value in point), f"Invalid time or segment at row {i}")
        require(previous is None or all(a >= b for a, b in zip(point, previous)), f"Order changes at row {i}")
        previous = point
        if json_row["f"] is not None:
            require(json_row["f"] > 0, f"Invalid voiced F0 at row {i}")
            voiced.append((json_row["f"], i - 1))

    performance = export["performance"]
    sample_rate, samples, window_ms = (performance[k] for k in ("sampleRate", "windowSamples", "windowMs"))
    if sample_rate is not None:
        require(sample_rate > 0 and samples > 0 and isclose(window_ms, 1000 * samples / sample_rate, abs_tol=.01),
                "Reported analysis window does not match Web Audio sample rate")
    candidates = []
    for frequency, i in sorted(voiced)[:8]:
        row = timeline[i]
        context = [{k: timeline[j].get(k) for k in ("timeMs", "f", "quality", "reason")}
                   for j in (i - 1, i + 1) if 0 <= j < len(timeline) and timeline[j]["segment"] == row["segment"]]
        candidates.append({"timeMs": row["timeMs"], "f": frequency, "quality": row.get("quality"), "adjacent": context})
    return {"matchingRows": len(rows), "voicedRows": len(voiced), "timelineDropped": export["timelineDropped"],
            "fileSha256": {"json": sha256(json_bytes).hexdigest(), "csv": sha256(csv_bytes).hexdigest()},
            "timelineRangeHz": [min(x[0] for x in voiced), max(x[0] for x in voiced)] if voiced else None,
            "confirmedRange": export["observed"], "performance": performance, "lowestReadingsForReview": candidates,
            "limitations": ["Schema cannot identify the exact application commit.",
                            "Export has no independent per-frame reference or pitch-accuracy measurement.",
                            "Performance statistics describe the current capture and a recent bounded window."]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("json", type=Path)
    cli.add_argument("csv", type=Path)
    args = cli.parse_args()
    try:
        result = check_snapshot(args.json.read_bytes(), args.csv.read_bytes())
    except (ValueError, KeyError, TypeError) as err:
        cli.exit(1, f"Export check failed: {err}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

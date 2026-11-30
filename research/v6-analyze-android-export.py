"""Compare a local V6 JSON/CSV pair and print timing aggregates only."""
import argparse
from collections import Counter
import csv
from itertools import groupby
import json
import math
from pathlib import Path

COLUMNS = ("timeMs", "segment", "f", "note", "cents", "quality", "shortWindow", "reason")


def matches(value, cell):
    if value is None:
        return cell == ""
    if isinstance(value, bool):
        return cell == str(value).lower()
    if isinstance(value, (float, int)):
        return bool(cell) and float(cell) == value
    return isinstance(value, str) and cell == value


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {"count": len(ordered), "min": ordered[0], "p50": ordered[(len(ordered) - 1) // 2],
            "p95": ordered[math.ceil(.95 * len(ordered)) - 1], "max": ordered[-1]}


def inspect(json_file, csv_file):
    data = json.loads(json_file.read_text(encoding="utf-8-sig"))
    if data["version"] != 5 or data["engineVersion"] != 6:
        raise ValueError("Expected V6 session export")
    frames = data["timeline"]
    with csv_file.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames) != COLUMNS:
            raise ValueError("Unexpected CSV columns")
        rows = list(reader)
    if len(frames) != len(rows):
        raise ValueError("JSON and CSV row counts differ")
    for index, (frame, row) in enumerate(zip(frames, rows, strict=True), start=1):
        if set(row) != set(COLUMNS) or not all(matches(frame.get(key), row[key]) for key in COLUMNS):
            raise ValueError(f"JSON and CSV differ at data row {index}")

    gaps = [b["timeMs"] - a["timeMs"] for a, b in zip(frames, frames[1:]) if a["segment"] == b["segment"]]
    if any(gap <= 0 for gap in gaps):
        raise ValueError("Timestamps fail to advance within a segment")
    pending_to_reading = []
    cursor = 0
    for (segment, reason), group in groupby(frames, lambda f: (f["segment"], f["reason"])):
        run = list(group)
        cursor += len(run)
        following = frames[cursor] if cursor < len(frames) else None
        if (reason == "unconfirmed" and following and following["segment"] == segment
                and following["f"] is not None and following["timeMs"] - run[-1]["timeMs"] <= 75):
            pending_to_reading.append(following["timeMs"] - run[0]["timeMs"])

    timing = data["performance"]
    return {
        "matchingRowsAcrossEightColumns": len(frames), "framesDropped": data["timelineDropped"],
        "segments": len({row["segment"] for row in frames}),
        "elapsedBetweenFirstAndLastCenterMs": frames[-1]["timeMs"] - frames[0]["timeMs"] if frames else None,
        "stabilityFrames": dict(Counter(row["stability"] for row in frames)),
        "divisionsFrames": dict(Counter(row["divisions"] for row in frames)),
        "reasons": dict(Counter(row["reason"] or "displayed" for row in frames)),
        "shortWindowDisplayed": sum(bool(row.get("shortWindow")) and row["f"] is not None for row in frames),
        "centerGapsMs": distribution(gaps),
        "centerGapsOver60Ms": sum(gap > 60 for gap in gaps),
        "centerGapsOver75Ms": sum(gap > 75 for gap in gaps),
        "pendingToNextDisplayedInSameSegmentMs": distribution(pending_to_reading),
        "performanceWindowMaxEntries": 120,
        "performance": {name: timing[name] for name in ("sampleRate", "windowSamples", "windowMs", "intervalMs",
                        "frames", "dspMedianMs", "dspP95Ms", "callbackP95Ms", "intervalP95Ms")},
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("json", type=Path)
    cli.add_argument("csv", type=Path)
    args = cli.parse_args()
    print(json.dumps(inspect(args.json, args.csv), indent=2))

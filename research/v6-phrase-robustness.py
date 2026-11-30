"""Compare existing offline note extractors on a preregistered synthetic sweep."""
from dataclasses import dataclass
from itertools import product
import json
from math import sin, tau
from pathlib import Path
import runpy


extractor = runpy.run_path(str(Path(__file__).with_name("v6-phrase-events.py")))
Frame = extractor["Frame"]
eventify = extractor["eventify"]
MOTIFS = {
    "steady": ((710, 0, False),),
    "ascending": ((210, 0, False), (170, 145, False), (220, 345, False), (190, 498, False)),
    "descending": ((220, 500, False), (200, 345, False), (210, 150, False), (240, 0, False)),
    "closeSteps": ((240, 0, False), (220, 42, False), (260, 0, False)),
    "returns": ((250, 0, False), (70, 75, True), (230, 0, False), (95, 80, True), (250, 0, False)),
}
PERIODS = (10, 50)
DETUNINGS = (0, 8, 16, 24, 27, 34, 43, 49)
AMPLITUDES = (6, 16, 23)
QUARTERS = (0, 1, 2, 3)
METHODS = {"grid50Cents": True, "continuous": False}


@dataclass(frozen=True)
class Reference:
    start: int
    end: int
    cents: int
    ornament: bool


def make_case(motif, detuning, amplitude, period, quarter):
    notes = []
    start = 0
    for duration, pitch, ornament in motif:
        notes.append(Reference(start, start + duration, pitch + detuning, ornament))
        start += duration
    index = 0
    center = period / 2 + period * quarter / 4
    frames = []
    while center < notes[-1].end:
        while center >= notes[index].end:
            index += 1
        cents = notes[index].cents + amplitude * sin(tau * center / 160)
        frames.append(Frame(center, 440 * 2 ** (cents / 1200)))
        center += period
    return notes, frames


def score(notes, frames, groups, period):
    predictions = [entry for group in groups for entry in group if entry["role"] != "insufficient"]
    used = set()
    result = dict(notesExpected=len(notes), notesMatched=0, extraNotes=0, ornamentsExpected=0,
                  ornamentsObservable=0, ornamentsMatched=0, ornamentsMatchedObservable=0, extraOrnaments=0)
    ornament_matches = set()
    for note in notes:
        observable = note.ornament and sum(note.start <= frame.center_ms < note.end for frame in frames) >= 2
        result["ornamentsExpected"] += note.ornament
        result["ornamentsObservable"] += observable
        candidates = [(abs(event["startMs"] - note.start) + abs(event["endMs"] - note.end), i)
                      for i, event in enumerate(predictions)
                      if i not in used
                      and abs(event["startMs"] - note.start) <= period
                      and abs(event["endMs"] - note.end) <= period
                      and abs(event["pitchCents"] - note.cents) <= 25]
        if not candidates:
            continue
        _, i = min(candidates)
        used.add(i)
        result["notesMatched"] += 1
        if note.ornament and predictions[i]["role"] == "returnOrnamentCandidate":
            ornament_matches.add(i)
            result["ornamentsMatched"] += 1
            result["ornamentsMatchedObservable"] += observable
    result["extraNotes"] = len(predictions) - len(used)
    result["extraOrnaments"] = sum(event["role"] == "returnOrnamentCandidate" and i not in ornament_matches
                                 for i, event in enumerate(predictions))
    return result


def check_gaps():
    start, stop = 250, 340
    results = []
    for (method, quantized), period, gap_kind in product(METHODS.items(), PERIODS, ("missingFrames", "missingPitch")):
        _, frames = make_case(MOTIFS["steady"], 8, 6, period, 0)
        if gap_kind == "missingFrames":
            frames = [frame for frame in frames if not start <= frame.center_ms < stop]
        else:
            frames = [Frame(frame.center_ms, None) if start <= frame.center_ms < stop else frame for frame in frames]
        groups = eventify(frames, period, quantized=quantized)
        assert any(g[0]["startMs"] < start for g in groups) and any(g[-1]["endMs"] > stop for g in groups)
        bridged = any(g[0]["startMs"] < start and g[-1]["endMs"] > stop for g in groups)
        results.append({"method": method, "periodMs": period, "gapKind": gap_kind, "bridged": bridged})
    return results


def add(entries, key, values):
    target = entries.setdefault(key, dict.fromkeys(values, 0))
    for field, count in values.items():
        target[field] += count


def main():
    overall, summary = {}, {}
    for period, (name, motif), detuning, amplitude, quarter in product(
        PERIODS, MOTIFS.items(), DETUNINGS, AMPLITUDES, QUARTERS
    ):
        notes, frames = make_case(motif, detuning, amplitude, period, quarter)
        for method, quantized in METHODS.items():
            groups = eventify(frames, period, quantized=quantized)
            values = {**score(notes, frames, groups, period), "cases": 1}
            add(summary, (period, name, method), values)
            add(overall, (period, method), values)
    gaps = check_gaps()
    assert sum(overall[(p, "continuous")]["cases"] for p in PERIODS) == 960
    continuous = [overall[(period, "continuous")] for period in PERIODS]
    checks = {
        "coarseRecallEveryMotif": all(summary[(50, name, "continuous")]["notesMatched"]
                                     >= summary[(50, name, "grid50Cents")]["notesMatched"] for name in MOTIFS),
        "noMoreExtraNotes": sum(overall[(p, "continuous")]["extraNotes"] for p in PERIODS)
                            <= sum(overall[(p, "grid50Cents")]["extraNotes"] for p in PERIODS),
        "observableOrnamentRecall90Percent": all(
            counts["ornamentsMatchedObservable"] >= .9 * counts["ornamentsObservable"]
            for counts in continuous
        ),
        "noExtraOrnaments": not any(counts["extraOrnaments"] for counts in continuous),
        "noGapBridges": not any(gap["bridged"] for gap in gaps if gap["method"] == "continuous"),
    }
    print(json.dumps({
        "scope": "synthetic known-pitch contours; no audio, recording, or independent music labels",
        "uniqueCases": 960,
        "byPeriod": [{"periodMs": p, "method": method, **values} for (p, method), values in overall.items()],
        "byMotif": [{"periodMs": p, "motif": name, "method": method, **values}
                    for (p, name, method), values in summary.items()],
        "gaps": gaps,
        "researchGate": {"checks": checks, "passed": all(checks.values())},
    }, indent=2))


if __name__ == "__main__":
    main()

"""Offline note-event evidence comparison, with synthetic fixtures."""
from dataclasses import dataclass
import json
from math import isfinite, log2, sin, tau
from statistics import median


@dataclass(frozen=True)
class Frame:
    center_ms: float
    pitch_hz: float | None


def pitch_cents(hz):
    return 1200 * log2(hz / 440)


def eventify(frames, period_ms, quantized=False):
    def summarize(points):
        times, values = zip(*points)
        start = max(0, times[0] - period_ms / 2)
        stop = times[-1] + period_ms / 2
        return {
            "startMs": start, "endMs": stop, "durationMs": stop - start,
            "pitchCents": median(values), "frames": len(times),
        }

    assert isfinite(period_ms) and period_ms > 0
    groups = []
    notes = []
    series = []
    previous = None
    for frame in frames:
        assert isfinite(frame.center_ms) and (previous is None or frame.center_ms > previous)
        voiced = frame.pitch_hz is not None and isfinite(frame.pitch_hz) and frame.pitch_hz > 0
        broken = previous is not None and frame.center_ms - previous > period_ms * 1.5
        if not voiced or broken:
            if series:
                notes.append(summarize(series))
                series = []
            if notes:
                groups.append(notes)
                notes = []
        previous = frame.center_ms
        if not voiced:
            continue
        pitch = pitch_cents(frame.pitch_hz)
        if quantized:
            pitch = 50 * round(pitch / 50)
        if series:
            distance = abs(pitch - median(value for _, value in series))
            if distance > (0 if quantized else 38):
                notes.append(summarize(series))
                series = []
        series.append((frame.center_ms, pitch))
    if series:
        notes.append(summarize(series))
    if notes:
        groups.append(notes)

    for group in groups:
        for note in group:
            note["role"] = ("insufficient" if note["frames"] < 2 else
                            "stable" if note["durationMs"] >= 120 else "short")
        for left, middle, right in zip(group, group[1:], group[2:]):
            if (left["role"] == right["role"] == "stable" and middle["role"] == "short"
                    and abs(left["pitchCents"] - right["pitchCents"]) <= 35
                    and abs(middle["pitchCents"] - left["pitchCents"]) >= 55):
                middle["role"] = "returnOrnamentCandidate"
    return groups


def measure(groups, reference, period):
    guesses = [note for group in groups for note in group if note["role"] != "insufficient"]
    matches = 0
    for start, end, cents in reference:
        nearby = [(i, note) for i, note in enumerate(guesses)
                  if abs(note["pitchCents"] - cents) <= 25
                  and abs(note["startMs"] - start) <= period and abs(note["endMs"] - end) <= period]
        if nearby:
            winner, _ = min(nearby, key=lambda pair: abs(pair[1]["startMs"] - start) + abs(pair[1]["endMs"] - end))
            guesses.pop(winner)
            matches += 1
    return {"expected": len(reference), "hits": matches, "missed": len(reference) - matches,
            "extra": len(guesses), "phraseGroups": len(groups),
            "returnOrnamentCandidates": sum(note["role"] == "returnOrnamentCandidate" for group in groups for note in group)}


def fixture():
    segments = [(230, 24), (220, 174), (200, 324), (80, 399), (180, 324),
                (230, 174), (240, 24), (180, None), (210, 524), (10, 599), (240, 524)]
    frames, references = [], []
    start_ms = 0
    for duration, cents in segments:
        end_ms = start_ms + duration
        if cents is not None and duration > 10:
            references.append((start_ms, end_ms, cents))
        for t in range(start_ms, end_ms, 10):
            vibrato = 16 * sin(tau * t / 160)
            hz = 440 * 2 ** ((cents + vibrato) / 1200) if cents is not None else None
            frames.append(Frame(t + 5, hz))
        start_ms = end_ms
    return frames, references


def main():
    frames, reference = fixture()
    grid = eventify(frames, 10, quantized=True)
    continuous = eventify(frames, 10)
    ornaments = [n for group in continuous for n in group if n["role"] == "returnOrnamentCandidate"]
    assert len(ornaments) == 1 and ornaments[0]["durationMs"] == 80
    assert len(continuous) == 2
    assert [n["durationMs"] for n in continuous[1] if n["role"] == "insufficient"] == [10]
    coarse = eventify(frames[2::5], 50)
    counts = {"grid50Cents": measure(grid, reference, 10),
              "continuous10Ms": measure(continuous, reference, 10),
              "continuous50Ms": measure(coarse, reference, 50)}
    print(json.dumps({"scope": "synthetic event timing only", "counts": counts, "continuousEvents": continuous}, indent=2))


if __name__ == "__main__":
    main()

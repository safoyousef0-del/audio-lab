"""Compare tonic evidence on historical contours and test an ordered phrase representation."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

GRID = np.arange(240) * 5


def cents(hz):
    return 1200 * np.log2(hz / 440)


def distance(a, b):
    return abs((a - b + 600) % 1200 - 600)


def stable_blocks(track, period):
    width = max(1, round(200 / period))
    blocks = []
    for start in range(0, len(track) - width + 1, width):
        region = track[start:start + width]
        hit = region[(region >= 54.5) & (region <= 1507.5)]
        if len(hit) < .8 * width:
            continue
        values = cents(hit)
        if np.quantile(values, .9) - np.quantile(values, .1) <= 45:
            blocks.append((start * period, (start + width) * period, float(np.median(values))))
    return blocks


def smooth(evidence, width=20):
    peaks = np.asarray(evidence)
    if not len(peaks):
        return np.zeros(len(GRID))
    fit = np.exp(-.5 * (distance(GRID[:, None], peaks[None, :]) / width)**2).mean(axis=1)
    return fit / fit.max()


def tonic_hypotheses(raw, period):
    blocks = stable_blocks(raw, period)
    if not blocks:
        return {"dwell": None, "lastStable": None, "allEvidence": None, "agreementGate": None}
    end = max(1, round(250 / period))
    endings = []
    for _, finish, pitch in blocks:
        index = round(finish / period)
        if len(raw) >= index + end and np.all(raw[index:index + end] == 0):
            endings.append(pitch)
    dwell = smooth([p for _, _, p in blocks])
    rest = smooth(endings)
    last_pitch = blocks[-1][-1] % 1200
    last = smooth([last_pitch])
    total = dwell + .5 * rest + .25 * last
    index = total.argmax()
    tonic = int(GRID[index])
    outside = total[distance(GRID, tonic) > 50].max()
    supported = (len(endings) >= 3 and distance(GRID[dwell.argmax()], tonic) <= 25
                 and distance(GRID[rest.argmax()], tonic) <= 25 and distance(last_pitch, tonic) <= 25
                 and (total[index] - outside) / total[index] >= .15)
    return {"dwell": int(GRID[dwell.argmax()]), "lastStable": round(last_pitch, 2),
            "allEvidence": tonic, "agreementGate": tonic if supported else None}


def phrase(blocks, tonic_hz, pivot_cents):
    """Report ordered interval evidence from one human-delimited phrase."""
    if not blocks or not 0 < pivot_cents < 1200:
        raise ValueError("Expected ordered notes and a pivot above tonic")
    if any(start >= end or (index and start < blocks[index - 1][1])
           for index, (start, end, _) in enumerate(blocks)):
        raise ValueError("Invalid or overlapping note times")
    tonic_cents = float(cents(tonic_hz))
    pitches = [x[2] for x in blocks]
    relative = [round(p - tonic_cents) for p in pitches]
    steps = [b - a for a, b in zip(relative, relative[1:])]
    tonic_visits = [t for (t, _, p) in blocks if distance(p, tonic_cents) <= 25]
    pivot_visits = [t for (t, _, p) in blocks if distance(p, tonic_cents + pivot_cents) <= 25]
    return {
        "startMs": blocks[0][0], "endMs": blocks[-1][1], "tonicHz": tonic_hz, "localPivotCents": pivot_cents,
        "relativeToTonicCents": relative, "signedStepsCents": steps,
        "tonicVisitsMs": tonic_visits, "localPivotVisitsMs": pivot_visits,
        "terminalTonicArrivalMs": blocks[-1][0] if (steps and abs(steps[-1]) > 25
                                                    and distance(pitches[-1], tonic_cents) <= 25) else None,
    }


def verify_representation():
    def notes(order):
        return [(200*i, 200*(i + 1), value) for i, value in enumerate(order)]
    ascent = phrase(notes([0, 150, 300, 500]), 440, 500)
    descent = phrase(notes([500, 300, 150, 0]), 440, 500)
    assert ascent["signedStepsCents"] == [150, 150, 200]
    assert descent["signedStepsCents"] == [-200, -150, -150]
    assert sorted(ascent["relativeToTonicCents"]) == sorted(descent["relativeToTonicCents"])
    assert ascent["localPivotVisitsMs"] == [600] and descent["localPivotVisitsMs"] == [0]
    assert ascent["terminalTonicArrivalMs"] is None and descent["terminalTonicArrivalMs"] == 600
    assert distance(1190, 10) == 20
    return {"ascending": ascent, "descending": descent, "wrappedDistance": 20}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pinned_cairo", type=Path)
    args = cli.parse_args()
    folder = args.pinned_cairo
    metadata = (folder / "manifest.json").read_bytes()
    manifest = json.loads(metadata)
    results = {}
    for entry in manifest["tracks"]:
        data = (folder / (entry["id"] + ".f32le")).read_bytes()
        assert sha256(data).hexdigest() == entry["contourSha256"]
        contour = np.frombuffer(data, dtype="<f4")
        assert len(contour) == entry["frames"]
        gold = float(cents(entry["tonicHz"])) % 1200
        candidates = tonic_hypotheses(contour, manifest["periodMs"])
        for method, estimate in candidates.items():
            row = results.setdefault(method, Counter(proposed=0, within25c=0, within50c=0, abstained=0))
            if estimate is None:
                row["abstained"] += 1
            else:
                error = distance(estimate, gold)
                row["proposed"] += 1
                row["within25c"] += error <= 25
                row["within50c"] += error <= 50
    print(json.dumps({"scope": "historical diagnostics, no performer holdout",
                      "manifestSha256": sha256(metadata).hexdigest(), "tracks": len(manifest["tracks"]),
                      "results": results, "syntheticOrderedEvidence": verify_representation()}, indent=2))


if __name__ == "__main__":
    main()

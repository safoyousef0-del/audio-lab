"""Offline abstention comparison. The historical transfer set is diagnostic only."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess

import numpy as np

from_tools = runpy.run_path(str(Path(__file__).with_name("maqam-models.py")))
MODES = from_tools["MODES"]
BINS = from_tools["BINS"]
UPSTREAM = from_tools["UPSTREAM"]


def training_examples(repo):
    folder = repo / "data" / "arabic_oud"
    examples, digest = [], sha256()
    with (folder / "metadata.csv").open(encoding="utf-8", newline="") as metadata:
        for row in csv.DictReader(metadata):
            name = row["filename"]
            artist = name.split("--")[1]
            if sha256(artist.encode()).digest()[0] % 5 == 0:
                continue
            path = folder / "histograms" / (name + ".npz")
            digest.update(name.encode() + b"\0" + sha256(path.read_bytes()).digest())
            with np.load(path, allow_pickle=False) as data:
                f = from_tools["features"](data["pc_hist_240"], data["window_hist_wrapped"])
            examples.append((from_tools["label"](row["maqam"]), artist, f))
    return examples, digest.hexdigest()


def example_gap(records, examples):
    supported = np.array([target in MODES for target, _, _ in examples])
    spectra = np.stack([f[0] for _, _, f in examples])
    output = []
    for _, _, f in records:
        correlations = np.fft.irfft(f[0] * spectra.conj(), n=BINS).max(axis=-1)
        def similarity(selection):
            return np.sort(correlations[selection])[-3:].mean()
        output.append(similarity(supported) - similarity(~supported))
    return np.array(output)


def summarize(records, predictions, accepted):
    result = {}
    for (label, _, _), predicted, keep in zip(records, predictions, accepted, strict=True):
        counts = result.setdefault(label, dict(correct=0, incorrect=0, abstained=0))
        key = "abstained" if not keep else "correct" if MODES[predicted] == label else "incorrect"
        counts[key] += 1
    return result


def groups(modes):
    inside = Counter()
    outside = Counter()
    for label, counts in modes.items():
        (inside if label in MODES else outside).update(counts)
    return {"supported": inside, "unsupported": outside}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pinned_maqamnet", type=Path)
    args = cli.parse_args()
    checkout = args.pinned_maqamnet.resolve()
    revision = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    if revision != UPSTREAM or subprocess.check_output(["git", "-C", checkout, "status", "--porcelain", "--", "data"]):
        raise ValueError("Expected clean data at the pinned revision")
    training, calibration, diagnostic, digests = from_tools["read_data"](checkout)
    examples, digests["allOudTrainingHistograms"] = training_examples(checkout)
    assert {r[1] for r in examples}.isdisjoint(r[1] for r in calibration)
    assert Counter(x[0] for x in examples if x[0] in MODES) == Counter(x[0] for x in training)
    assert sum(target not in MODES for target, _, _ in examples) >= 3
    scores_cal = from_tools["histogram_scores"](calibration)
    scores_diag = from_tools["histogram_scores"](diagnostic)
    margins = from_tools["margins"]
    cutoff = float(np.median(margins(scores_cal)))
    absolute = float(np.quantile(scores_cal.max(axis=1), .1))
    example_cutoff = float(np.quantile(example_gap(calibration, examples), .1))
    margin_ok = margins(scores_diag) > cutoff
    absolute_ok = scores_diag.max(axis=1) >= absolute
    reference_ok = example_gap(diagnostic, examples) >= example_cutoff
    results = {}
    for name, accepted in {"margin": margin_ok, "absoluteAndMargin": margin_ok & absolute_ok,
                           "exampleGapAndMargin": margin_ok & reference_ok,
                           "combined": margin_ok & absolute_ok & reference_ok}.items():
        counts = summarize(diagnostic, scores_diag.argmax(axis=1), accepted)
        grouped = groups(counts)
        passed = (grouped["unsupported"]["incorrect"] <= 49 and grouped["supported"]["correct"] >= 80
                  and grouped["supported"]["incorrect"] <= 7)
        results[name] = {"byLabel": counts, **grouped, "diagnosticGatePassed": passed}
    print(json.dumps({
        "referenceCommit": revision, "sha256": digests, "scope": "historical diagnostic only",
        "trainingByLabel": Counter(r[0] for r in examples), "calibrationByLabel": Counter(r[0] for r in calibration),
        "thresholds": {"marginMedian": cutoff, "absoluteQ10": absolute, "exampleGapQ10": example_cutoff},
        "results": results,
    }, indent=2))


if __name__ == "__main__":
    main()

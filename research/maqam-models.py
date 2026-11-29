"""Bounded offline comparison on released derived features. No audio or network I/O."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter
import warnings

import numpy as np
import sklearn
from sklearn.exceptions import ConvergenceWarning
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

UPSTREAM = "a6554e4f4cfa0ed741fffddfb6b7ccdc291ba5e8"
MODES = ("bayati", "hijaz", "nahawand", "rast")
DEGREES = ((0, 150, 300, 500, 700, 800, 1000), (0, 100, 400, 500, 700, 800, 1000),
           (0, 200, 300, 500, 700, 800, 1000), (0, 200, 350, 500, 700, 900, 1050))
EXPOSED = {f"{mode}_{number:02}" for mode in ("Bayat", "Hijaz", "Nahawand", "Rast")
           for number in (10, 17, 25, 30, 38)}
EXPOSED.update(f"Nahawand_{number}" for number in (51, 54, 55))
BINS = 240
STEPS = 24
WINDOWS = 20
SEED = 47


def label(raw):
    standard = raw.strip().lower()
    return {"bayat": "bayati", "seka": "sikah", "segah": "sikah"}.get(standard, standard)


def histograms(track):
    def histogram(samples):
        valid = samples[np.isfinite(samples) & (samples > 0)]
        bins = np.floor(BINS * np.mod(np.log2(valid / 110.0), 1)).astype(int) % BINS
        return np.bincount(bins, minlength=BINS)
    return histogram(track), np.stack([histogram(chunk) for chunk in np.array_split(track, WINDOWS)])


def normalize(array):
    return array / np.maximum(np.linalg.norm(array, axis=-1, keepdims=True), 1e-12)


def features(hist, windows):
    assert hist.shape == (BINS,) and windows.shape == (WINDOWS, BINS)
    magnitude = np.fft.rfft(normalize(hist))
    autocorr = np.fft.irfft(abs(magnitude) ** 2)[1:121:5]
    # Only adjacent voiced windows contribute. A window maximum is a proxy, not a note or a phrase.
    maxima = windows.argmax(axis=1)
    voiced = windows.sum(axis=1) > 0
    adjacent = voiced[1:] & voiced[:-1]
    steps = ((np.diff(maxima, prepend=maxima[0]) + 5) // 10) % STEPS
    sequence = np.where(np.r_[False, adjacent], steps, -1)
    return magnitude, autocorr, sequence


def read_data(repo):
    src = repo / "data"
    oud = src / "arabic_oud"
    with (oud / "metadata.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    digest = {"oud": sha256(), "maqam478": sha256()}
    digest["oud"].update((oud / "metadata.csv").read_bytes())
    train, calibration, transfer = [], [], []
    for row in rows:
        target = label(row["maqam"])
        if target not in MODES:
            continue
        name = row["filename"]
        artist = name.split("--")[1]
        is_calibration = sha256(artist.encode()).digest()[0] % 5 == 0
        input_path = oud / "histograms" / (name + ".npz")
        digest["oud"].update(name.encode() + b"\0" + sha256(input_path.read_bytes()).digest())
        with np.load(input_path, allow_pickle=False) as cached:
            f = features(cached["pc_hist_240"], cached["window_hist_wrapped"])
        (calibration if is_calibration else train).append((target, artist, f))
    for input_path in sorted((src / "maqam478" / "pitch_cache").glob("*.npy")):
        mode, _, number = input_path.stem.split("_")
        if f"{mode}_{number}" in EXPOSED:
            continue
        digest["maqam478"].update(input_path.name.encode() + b"\0" + sha256(input_path.read_bytes()).digest())
        track = np.load(input_path, allow_pickle=False)
        transfer.append((label(mode), input_path.stem, features(*histograms(track))))
    if not all((train, calibration, transfer)):
        raise ValueError("Expected all three input splits")
    assert set(x[1] for x in train).isdisjoint(x[1] for x in calibration)
    assert set(x[0] for x in train) == set(MODES)
    return train, calibration, transfer, {key: value.hexdigest() for key, value in digest.items()}


def histogram_scores(records):
    grid = np.arange(BINS) * 5
    distance = np.abs(grid[None, :, None] - np.array(DEGREES)[:, None, :])
    circular = np.minimum(distance, 1200 - distance)
    profiles = normalize(np.exp(-0.5 * (circular / 28) ** 2).sum(axis=-1))
    cross = np.fft.irfft(np.stack([x[2][0] for x in records])[:, None, :] *
                         np.fft.rfft(profiles).conj(), n=BINS)
    return cross.max(axis=-1)


def sequence_vectors(records):
    return np.stack([np.bincount(seq[seq >= 0], minlength=STEPS) / max(1, np.count_nonzero(seq >= 0))
                     for _, _, (_, _, seq) in records])


def markov_scores(train, records):
    counts = np.ones((len(MODES), STEPS, STEPS))
    for target, _, (_, _, seq) in train:
        keep = (seq[:-1] >= 0) & (seq[1:] >= 0)
        np.add.at(counts[MODES.index(target)], (seq[:-1][keep], seq[1:][keep]), 1)
    logp = np.log(counts / counts.sum(axis=-1, keepdims=True))
    rows = []
    for _, _, (_, _, seq) in records:
        keep = (seq[:-1] >= 0) & (seq[1:] >= 0)
        terms = logp[:, seq[:-1][keep], seq[1:][keep]]
        rows.append(terms.sum(axis=-1) / max(1, keep.sum()))
    return np.stack(rows)


def margins(scores):
    runner_up, best = np.sort(scores, axis=-1)[:, -2:].T
    return best - runner_up


def summarize(scores, records, cutoff):
    by_mode = {}
    for pred, margin, (target, _, _) in zip(scores.argmax(axis=-1), margins(scores), records, strict=True):
        row = by_mode.setdefault(target, Counter(tracks=0, correct=0, wrong=0, abstained=0, forcedCorrect=0))
        row["tracks"] += 1
        correct = MODES[pred] == target
        row["forcedCorrect"] += int(correct)
        row["abstained" if margin <= cutoff else "correct" if correct else "wrong"] += 1
    return by_mode


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("maqamnet_checkout", type=Path)
    args = cli.parse_args()
    repo = args.maqamnet_checkout.resolve()
    revision = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    if revision != UPSTREAM or subprocess.check_output(["git", "-C", repo, "status", "--porcelain", "--", "data"]):
        raise ValueError("Expected a clean checkout of the pinned data")
    started = perf_counter()
    train, calibration, transfer, digests = read_data(repo)
    records = train + calibration + transfer
    distribution = np.stack([r[2][1] for r in records])
    melodic_steps = sequence_vectors(records)
    templates = histogram_scores(records)
    training_y = np.array([MODES.index(r[0]) for r in train])
    stop_train, stop_cal = len(train), len(train) + len(calibration)

    scaled = StandardScaler().fit(distribution[:stop_train]).transform(distribution)
    centroids = np.stack([np.mean(scaled[:stop_train][training_y == i], axis=0) for i in range(len(MODES))])
    centroid = -np.linalg.norm(scaled[:, None, :] - centroids, axis=2)
    models = {"rulesTemplate": templates, "statisticalCentroid": centroid,
              "orderedMarkov": markov_scores(train, records)}
    model_warnings = {}
    for name, matrix, hidden in (
        ("linear", distribution, ()),
        ("mlp", np.c_[distribution, melodic_steps], (24, 12)),
        ("hybrid", np.c_[distribution, melodic_steps, templates], (24, 12)),
    ):
        scaled = StandardScaler().fit(matrix[:stop_train]).transform(matrix)
        model = MLPClassifier(hidden_layer_sizes=hidden, random_state=SEED, solver="lbfgs", max_iter=300, alpha=.2)
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter("always", ConvergenceWarning)
            model.fit(scaled[:stop_train], training_y)
        model_warnings[name] = [warning.category.__name__ for warning in seen]
        models[name] = model.predict_proba(scaled)

    results = {}
    for name, scores in models.items():
        calibration_scores = scores[stop_train:stop_cal]
        cutoff = float(np.median(margins(calibration_scores)))
        results[name] = {"developmentMarginCutoff": cutoff, "warnings": model_warnings.get(name, []),
                         "developmentCalibration": summarize(calibration_scores, calibration, cutoff),
                         "crossCorpusTransfer": summarize(scores[stop_cal:], transfer, cutoff)}
    print(json.dumps({
        "dataCommit": revision, "sha256": digests, "seed": SEED,
        "splits": {name: Counter(r[0] for r in rows) for name, rows in
                   [("oudTraining", train), ("oudCalibration", calibration), ("recitationTransfer", transfer)]},
        "oudArtists": {"training": len({r[1] for r in train}), "calibration": len({r[1] for r in calibration})},
        "priorRecitationIDsExcluded": sorted(EXPOSED), "versions": {"numpy": np.__version__, "sklearn": sklearn.__version__},
        "seconds": perf_counter() - started, "models": results
    }, indent=2))


if __name__ == "__main__":
    main()

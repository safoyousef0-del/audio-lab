"""Frozen V6 F0 and four offline boundary methods on held-out real singing."""
import argparse
import csv

from collections import Counter
from hashlib import sha256

import json
from math import ceil
from pathlib import Path
import re
import subprocess

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching

from v6_music_models import fit_rankers, scores


REVISION = "77248fc69fd93c40a69d49c0cade4144c5d7a9f4"
ROOT = Path(__file__).resolve().parent
SR = 44100
METHODS = ("rule", "logistic", "mlp", "hybrid")


def features_of(pitch, period):
    width = max(2, ceil(60 / period))
    padded = np.pad(pitch, (width, width), constant_values=np.nan)
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * width)[:len(pitch)]
    left, right = windows[:, :width], windows[:, width:]
    left_voiced = np.isfinite(left).mean(axis=1)
    right_voiced = np.isfinite(right).mean(axis=1)

    def median_mad(block, voiced):
        safe = np.where(voiced[:, None] == 0, 0, block)
        center = np.nanmedian(safe, axis=1)
        return center, np.nanmedian(abs(safe - center[:, None]), axis=1)

    left_mid, left_mad = median_mad(left, left_voiced)
    right_mid, right_mad = median_mad(right, right_voiced)
    both = (left_voiced > 0) & (right_voiced > 0)
    shift = np.where(both, np.clip((right_mid - left_mid) / 100, -4, 4), 0)
    entered = np.maximum(right_voiced - left_voiced, 0)
    raw_jump = np.diff(pitch, prepend=np.nan) / 100
    raw_jump = np.nan_to_num(np.clip(raw_jump, -4, 4))
    matrix = np.column_stack([shift, abs(shift), raw_jump, abs(raw_jump), left_voiced, right_voiced,
                              entered, left_mad / 100, right_mad / 100, np.isfinite(pitch)])
    stable_change = np.clip((abs(shift) - .38) / .65, 0, 1) * np.minimum(left_voiced, right_voiced)
    rule = np.maximum(stable_change, entered)
    return matrix, rule, right_voiced > 0


def generated(period, seed, count):
    rng = np.random.default_rng(seed)
    for _ in range(count):
        start = int(rng.integers(70, 201))
        events = []
        center = float(rng.uniform(-300, 500))
        for index in range(int(rng.integers(5, 13))):
            prior = center
            sign = rng.choice([-1, 1])
            center += sign * rng.choice([0, 42, 50, 75, 100, 150, 200, 325])
            duration = int(rng.integers(55, 380))
            glide = int(rng.integers(0, min(55, duration)))
            events.append((start, start + duration, prior, center, glide))
            start += duration + int(rng.choice([0, 0, 0, 40, 70, 120, 180]))
        time = np.arange(0, start + 150, period)
        pitch = np.full(len(time), np.nan)
        for onset, end, prior, target, glide in events:
            inside = (time >= onset) & (time < end)
            t = time[inside]
            vibrato = rng.uniform(0, 24) * np.sin(2 * np.pi * t / rng.uniform(135, 210))
            pitch[inside] = target + vibrato + rng.normal(0, 4, len(t))
            if glide:
                pitch[inside] += (prior - target) * np.maximum(1 - (t - onset) / glide, 0)
        pitch[rng.random(len(time)) < .04] = np.nan
        references = np.array([event[0] for event in events])
        label = np.any(abs(time[:, None] - references) <= max(period / 2, 20), axis=1)
        matrix, rule, voiced = features_of(pitch, period)
        short = np.array([end - onset < 120 for onset, end, _, _, _ in events])
        close = np.array([index > 0 and 25 <= abs(prior - target) <= 75
                          for index, (_, _, prior, target, _) in enumerate(events)])
        yield time, references, matrix, rule, voiced, label, short, close


def peak_times(time, score, voiced, threshold):
    possible = np.flatnonzero((score >= threshold) & voiced)
    ranked = possible[np.argsort(-score[possible], kind="stable")]
    selected = []
    for index in ranked:
        if all(abs(time[index] - time[other]) >= 40 for other in selected):
            selected.append(index)
    return np.sort(time[selected])


def matches(reference_time, found_time, condition=None):
    adjacency = abs(reference_time[:, None] - found_time) <= 50
    if condition is not None:
        adjacency &= condition
    if not adjacency.size:
        return 0
    return int(np.count_nonzero(maximum_bipartite_matching(csr_matrix(adjacency), perm_type="column") >= 0))


def f1(hit, refs, predictions):
    return 2 * hit / (refs + predictions) if refs + predictions else 0


def learn(period):
    train = list(generated(period, 72060, 160))
    fitted = fit_rankers(np.concatenate([r[2] for r in train]), np.concatenate([r[5] for r in train]), 72060)
    del train
    calibration = []
    for t, labels, matrix, rule, active, *_ in generated(period, 40821, 48):
        calibration.append((t, labels, scores(matrix, rule, fitted), active))
    threshold = {}
    for method in METHODS:
        candidates = []
        for value in np.arange(.15, .851, .05):
            hit, refs, predicted = 0, 0, 0
            for t, labels, beliefs, active in calibration:
                estimated = peak_times(t, beliefs[method], active, value)
                hit += matches(labels, estimated)
                refs += len(labels)
                predicted += len(estimated)
            candidates.append((f1(hit, refs, predicted), float(value)))
        threshold[method] = max(candidates)[1]
    return fitted, threshold


def synthetic_diagnostics(period, fitted, threshold):
    values = {method: Counter() for method in METHODS}
    for time, reference, matrix, rule, voiced, _, short, close in generated(period, 98107, 60):
        for method, belief in scores(matrix, rule, fitted).items():
            found = peak_times(time, belief, voiced, threshold[method])
            values[method].update(
                references=len(reference), predicted=len(found), onsetMatches=matches(reference, found),
                shortReferences=int(short.sum()), shortOnsetMatches=matches(reference[short], found),
                closeReferences=int(close.sum()), closeOnsetMatches=matches(reference[close], found),
            )
    return values


def compare_real(pitch, reference, special, period):
    time = np.arange(len(pitch)) * period
    fitted, threshold = learn(period)
    matrix, rule, voiced = features_of(pitch, period)
    output = {}
    reference_time, duration, reference_pitch = reference.T
    short = duration < 120
    close = np.r_[False, (abs(np.diff(reference_pitch)) >= 25) & (abs(np.diff(reference_pitch)) <= 75)]
    for method, beliefs in scores(matrix, rule, fitted).items():
        all_onsets = peak_times(time, beliefs, voiced, threshold[method])
        inside_special = np.zeros(len(all_onsets), dtype=bool)
        for start, end, _ in special:
            inside_special |= (all_onsets >= start) & (all_onsets < end)
        estimated = all_onsets[~inside_special]
        ends = [all_onsets[i + 1] if i + 1 < len(all_onsets) else time[-1] + period
                for i in np.flatnonzero(~inside_special)]
        estimated_pitch = []
        for start, stop in zip(estimated, ends):
            preferred = pitch[(time >= start + min(30, (stop - start) / 3)) & (time < min(stop, start + 180))]
            valid = preferred[np.isfinite(preferred)]
            estimated_pitch.append(float(np.median(valid)) if len(valid) else np.nan)
        difference = abs(reference_pitch[:, None] - estimated_pitch)
        folded_difference = abs((difference + 600) % 1200 - 600)
        hit = matches(reference_time, estimated)
        output[method] = {
            "thresholdFromSyntheticCalibration": threshold[method], "estimatedOnsets": len(estimated),
            "onsetMatches": hit, "onsetF1": f1(hit, len(reference), len(estimated)),
            "onsetAndPitchWithin25c": matches(reference_time, estimated, difference <= 25),
            "onsetAndFoldedPitchWithin25c": matches(reference_time, estimated, folded_difference <= 25),
            "shortOnsetMatches": matches(reference_time[short], estimated),
            "closeIntervalOnsetMatches": matches(reference_time[close], estimated),
            "detectedOnsetsInsideSpecialMarkers": int(inside_special.sum()),
        }
    return {"periodMs": period, "referenceNotes": len(reference), "shortReferenceNotes": int(short.sum()),
            "closeIntervalReferenceNotes": int(close.sum()), "training": fitted[-1],
            "oracleIntervalRoles": describe_roles(time, pitch, special),
            "oracleOrdinaryPitch": labeled_core_pitch(time, pitch, reference),
            "syntheticDiagnostics": synthetic_diagnostics(period, fitted, threshold),
            "results": output}


def labeled_core_pitch(time, pitch, references):
    errors = []
    for start, duration, expected in references:
        inside = (time >= start + duration * .25) & (time < start + duration * .75)
        valid = inside & np.isfinite(pitch)
        if valid.sum() >= 3 and valid.sum() >= .7 * inside.sum():
            errors.append(float(np.median(pitch[valid])) - expected)
    errors = np.array(errors)
    folded = abs((errors + 600) % 1200 - 600)
    return {"usable": len(errors), "within25c": int((abs(errors) <= 25).sum()),
            "within50c": int((abs(errors) <= 50).sum()),
            "foldedWithin25c": int((folded <= 25).sum()), "foldedWithin50c": int((folded <= 50).sum())}


def describe_roles(time, pitch, special):
    result = {}
    for start, end, label in special:
        inside = (time >= start + 100) & (time < end - 100)
        valid = inside & np.isfinite(pitch)
        if valid.sum() < .7 * inside.sum() or valid.sum() < 3:
            role = "unknown"
        else:
            values = pitch[valid]
            lo, hi = np.percentile(values, [10, 90])
            if hi - lo <= 45:
                role = "stable"
            elif hi - lo >= 65 and abs(np.corrcoef(time[valid], values)[0, 1]) >= .65:
                role = "glide"
            else:
                role = "variable"
        result.setdefault(label, Counter())[role] += 1
    return result


def source_files(directory):
    revision = subprocess.check_output(["git", "-C", directory, "rev-parse", "HEAD"], text=True).strip()
    if revision != REVISION:
        raise ValueError("Unrecognized Vocobox source revision")
    audio, = directory.glob("data/voices/*/notes/sources/notes.mp3")
    annotations = audio.with_name("notes-markers.txt")
    for file in (audio, annotations):
        expected = subprocess.check_output(["git", "-C", directory, "show", REVISION + ":" + str(file.relative_to(directory))])
        if file.read_bytes() != expected:
            raise ValueError("Vocobox data differs from the source revision")
    return audio, annotations


def get_reference(path):
    output = []
    special = []
    with path.open(newline="") as handle:
        for start, end, label in csv.reader(handle, delimiter="\t"):
            onset, offset = float(start) * 1000, float(end) * 1000
            if label.endswith("bended") or label.endswith("instable"):
                special.append((onset, offset, label.rsplit("-", 1)[-1]))
                continue
            letter, alteration, octave = re.fullmatch(r"([A-G])([#b]?)(\d+)(?:-\d+)?", label).groups()
            midi = 12 * (int(octave) + 1) + {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[letter]
            midi += {"": 0, "#": 1, "b": -1}[alteration]
            output.append((onset, offset - onset, (midi - 69) * 100))
    return np.array(output), special


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("vocobox", type=Path)
    args = cli.parse_args()
    audio, annotations = source_files(args.vocobox.resolve())
    reference, special = get_reference(annotations)
    pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", audio, "-ac", "1", "-ar", str(SR),
                                   "-f", "f32le", "pipe:1"])
    duration_ms = len(pcm) * 1000 / (4 * SR)
    if not (np.all((reference[:, 1] > 0) & (reference[:, 0] + reference[:, 1] <= duration_ms))
            and all(0 <= start < end <= duration_ms for start, end, _ in special)):
        raise ValueError("The marker timestamps do not align with the source recording")
    raw = json.loads(subprocess.check_output(["node", ROOT / "v6-pitch-frames.cjs", str(SR), "10"], input=pcm))
    hz = np.array(raw["values"], dtype=float)
    pitch = 1200 * np.log2(hz / 440)
    print(json.dumps({
        "sourceRevision": REVISION,
        "sha256": {"audio": sha256(audio.read_bytes()).hexdigest(), "markers": sha256(annotations.read_bytes()).hexdigest()},
        "reference": "one held-out recording of publicly distributed source with one singer; Audacity markers",
        "training": "synthetic contours only",
        "frozenPitchRevision": raw["revision"], "decodedAudioSampleRate": SR,
        "audioDurationMs": duration_ms,
        "comparisons": [compare_real(pitch[::period // 10], reference, special, period) for period in (10, 50)],
    }, indent=2))


if __name__ == "__main__":
    main()

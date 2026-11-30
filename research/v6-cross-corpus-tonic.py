"""Fit on historical Cairo contours and test on a fixed, corrected OTMM cohort."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d

from v6_music_models import fit_rankers, scores

BINS = np.arange(0, 1200, 10)
CAIRO_MANIFEST_SHA = "67cb5846e8d205f6601dcfd8354f72d420c10f266ecad8d5ade347c6803afdc4"
OTMM_REVISION = "55ce75a486b01306880a4cf406b79e46b6cbcf76"
OTMM_LABEL_REVISION = "d0102d8b31ef5fc002e1419b8a57b2e4cb51379d"
OTMM_MANIFEST_SHA = "58862d7b7464b9ba9f0d5428e7f78a771fcf5ef2f1dd8855ffbaa032feea3935"


def distance(a, b):
    return abs((a - b + 600) % 1200 - 600)


def checked(path, digest):
    content = path.read_bytes()
    if sha256(content).hexdigest() != digest:
        raise ValueError(f"Unverified input: {path.name}")
    return content


def feature_rows(hz, frame_ms):
    if 10 != frame_ms:
        indices = np.rint(np.arange(0, len(hz) * frame_ms - frame_ms / 2, 10) / frame_ms).astype(int)
        hz = hz[indices]
    valid = np.isfinite(hz) & (hz >= 45) & (hz <= 2000)
    if valid.sum() < 50:
        raise ValueError("The contour is too sparse for the recorded protocol")
    note = np.full(len(hz), np.nan)
    note[valid] = 1200 * np.log2(hz[valid] / 440)
    stable = np.r_[False, abs(np.diff(note)) <= 25]
    voiced_indices = np.flatnonzero(valid)
    ends = voiced_indices[:-1][np.diff(voiced_indices) >= 25]
    pause = np.zeros(len(hz), dtype=bool)
    pause[ends] = True
    final_fraction = np.arange(len(hz)) >= len(hz) * .8

    def density(mask, width):
        bins = (np.rint(note[mask] / 10).astype(int)) % len(BINS)
        smoothed = gaussian_filter1d(np.bincount(bins, minlength=len(BINS)).astype(float), width, mode="wrap")
        maximum = smoothed.max()
        return smoothed / maximum if maximum else smoothed

    global_tone = density(valid, 2)
    dwell = density(stable, 2)
    final_tone = density(valid & final_fraction, 2)
    pause_tone = density(pause, 2)
    rule = .25 * global_tone + .45 * dwell + .20 * final_tone + .10 * pause_tone
    harmonies = [np.roll(global_tone, -cents // 10) for cents in (150, 300, 500, 700, 1000)]
    features = np.column_stack((global_tone, dwell, final_tone, pause_tone, density(valid, 4),
                                *harmonies, global_tone * dwell, final_tone * pause_tone))
    return features, rule


def cairo(directory):
    manifest = json.loads(checked(directory / "manifest.json", CAIRO_MANIFEST_SHA))
    fit, cal, sets = [], [], (set(), set())
    for record in manifest["tracks"]:
        artist = record["artist"].strip().lower()
        if not artist:
            raise ValueError("The registered split requires identified artists")
        holdout = sha256(artist.encode()).digest()[0] % 4 == 0
        sets[holdout].add(artist)
        data = checked(directory / (record["id"] + ".f32le"), record["contourSha256"])
        pitch = np.frombuffer(data, dtype="<f4")
        if len(pitch) != record["frames"]:
            raise ValueError("Cairo frame count differs from its manifest")
        cents = (1200 * np.log2(record["tonicHz"] / 440)) % 1200
        features, rule = feature_rows(pitch, manifest["periodMs"])
        (cal if holdout else fit).append((features, rule, cents))
    if sets[0] & sets[1] or min(len(fit), len(cal)) < 4:
        raise ValueError("Cairo split does not satisfy the protocol")
    return fit, cal, [len(values) for values in sets]


def otmm(directory):
    raw = checked(directory / "manifest.json", OTMM_MANIFEST_SHA)
    manifest = json.loads(raw)
    if (manifest["pitchRevision"] != OTMM_REVISION or manifest["tonicRevision"] != OTMM_LABEL_REVISION
            or len(manifest["records"]) != 26):
        raise ValueError("Unexpected OTMM evaluation cohort")
    rows = []
    for record in manifest["records"]:
        path = directory / (record["recording"] + ".pitch")
        data = checked(path, record["sha256"])
        notes = 1200 * np.log2(np.array(record["tonicsHz"]) / 440)
        if len(notes) < 2 or np.any(distance(notes[:, None], notes) > 20):
            raise ValueError("Expected consistent corrected tonic annotations")
        # Circular mean keeps annotator agreement valid across an octave boundary.
        cents = float(np.angle(np.mean(np.exp(2j * np.pi * notes / 1200))) * 1200 / (2 * np.pi)) % 1200
        pitch = np.loadtxt(BytesIO(data), dtype=float)
        matrix, rule = feature_rows(pitch, manifest["frameMs"])
        rows.append((matrix, rule, cents))
    return rows, sha256(raw).hexdigest()


def rank(records, fitted):
    estimates = {}
    for matrix, rule, gold in records:
        for method, curve in scores(matrix, rule, fitted).items():
            top = int(curve.argmax())
            distinct = distance(BINS[top], BINS) > 50
            margin = float(curve[top] - curve[distinct].max())
            estimates.setdefault(method, []).append((margin, float(distance(BINS[top], gold))))
    return {method: np.array(rows) for method, rows in estimates.items()}


def counts(errors, total):
    proposed = len(errors)
    hits50 = int((errors <= 50).sum())
    return {
        "proposed": proposed, "within25c": int((errors <= 25).sum()), "within50c": hits50,
        "coverage": proposed / total,
        "precisionWithin50c": hits50 / proposed if proposed else None,
        "medianErrorCents": float(np.median(errors)) if proposed else None,
        "meets90PercentAt20PercentCoverage": proposed >= 4 and proposed / total >= .2 and hits50 / proposed >= .9,
    }


def threshold_from_calibration(predictions):
    for threshold in np.unique(predictions[:, 0]):
        included = predictions[predictions[:, 0] >= threshold, 1]
        if counts(included, len(predictions))["meets90PercentAt20PercentCoverage"]:
            return float(threshold)
    return None


def using_threshold(rows, threshold):
    return counts(rows[rows[:, 0] >= threshold, 1], len(rows)) if threshold is not None else counts(np.array([]), len(rows))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cairo", type=Path)
    cli.add_argument("otmm", type=Path)
    args = cli.parse_args()
    fit, cal, artists = cairo(args.cairo)
    fitted = fit_rankers(np.concatenate([r[0] for r in fit]),
                         np.concatenate([distance(BINS, r[2]) <= 25 for r in fit]), 72060)
    calibration = rank(cal, fitted)
    cutoffs = {name: threshold_from_calibration(rows) for name, rows in calibration.items()}
    held_out, digest = otmm(args.otmm)
    results = {}
    for name, rows in rank(held_out, fitted).items():
        threshold = cutoffs[name]
        results[name] = {
            "calibrationThreshold": threshold,
            "calibrationSelective": using_threshold(calibration[name], threshold),
            "heldOutForced": counts(rows[:, 1], len(rows)),
            "heldOutSelective": using_threshold(rows, threshold),
        }
    print(json.dumps({
        "scope": "octave-folded tonic on published predominant pitch contours from real recordings",
        "trainingCairo": len(fit), "calibrationCairo": len(cal), "artistGroups": artists,
        "heldOutOttomanTurkish": len(held_out), "heldOutManifestSha256": digest,
        "training": fitted[-1], "results": results,
    }, indent=2))


if __name__ == "__main__":
    main()

"""Diagnose octave disagreement without changing the candidate or the source labels."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
from xml.etree import ElementTree

import librosa
import numpy as np
import parselmouth
from scipy.signal import resample_poly


ROOT = Path(__file__).resolve().parent
source = runpy.run_path(str(ROOT / "v6-real-note-onsets.py"))
SR = source["SR"]


def original_labels(repo, markers):
    with markers.open(newline="") as handle:
        exported = [(float(a), float(b), label) for a, b, label in csv.reader(handle, delimiter="\t")]
    result = {}
    for name in ("notes.aup", "notes2.aup"):
        relative = markers.with_name(name).relative_to(repo).as_posix()
        data = subprocess.check_output(["git", "-C", repo, "show", source["REVISION"] + ":" + relative])
        xml = ElementTree.fromstring(data)
        labels = [(float(e.attrib["t"]), float(e.attrib["t1"]), e.attrib["title"])
                  for e in xml.iter() if e.tag.split("}")[-1] == "label"]
        if len(labels) != len(exported):
            raise ValueError("The Audacity marker count differs from its text export")
        labels_match = all(a[2] == b[2] for a, b in zip(exported, labels, strict=True))
        max_difference = max(abs(a[i] - b[i]) for a, b in zip(exported, labels, strict=True) for i in (0, 1))
        if not labels_match or max_difference > .000001:
            raise ValueError("The Audacity project differs from its text export")
        result[name] = {"matchingLabels": len(labels), "maxTimingDifferenceMs": max_difference * 1000}
    return result


def independent(pcm):
    praat = parselmouth.Sound(pcm.astype(float), sampling_frequency=SR).to_pitch_ac(
        time_step=.01, pitch_floor=50, pitch_ceiling=1100)
    ac = praat.selected_array["frequency"].copy()
    ac[ac <= 0] = np.nan
    reduced = resample_poly(pcm, 1, 2)
    hop, sr = 220, SR // 2
    spans = []
    for start in range(0, len(reduced), hop * 1500):
        end = min(len(reduced), start + hop * 1500)
        left = max(0, start - hop * 20)
        right = min(len(reduced), end + hop * 20)
        pitch, _, _ = librosa.pyin(reduced[left:right], fmin=50, fmax=1100, sr=sr,
                                   frame_length=1024, hop_length=hop)
        index = np.arange(len(pitch)) * hop + left
        keep = (index >= start) & (index < end)
        spans.append((index[keep] * 1000 / sr, pitch[keep]))
    return {"praat": (praat.xs() * 1000, ac),
            "pyin": tuple(np.concatenate([pair[i] for pair in spans]) for i in (0, 1))}


def interior(time, estimate, start, duration):
    window = (time >= start + duration * .25) & (time < start + duration * .75)
    voiced = window & np.isfinite(estimate) & (estimate > 0)
    if voiced.sum() >= 3 and voiced.sum() >= .7 * window.sum():
        return float(np.median(estimate[voiced]))
    return None


def cents(a, b):
    return float(1200 * np.log2(a / b))


def octave_delta(error):
    return abs(abs(error) - 1200) <= 50


def odd_evidence(pcm, center_ms, low):
    middle, radius = round(center_ms * SR / 1000), round(.11 * SR)
    signal = pcm[max(0, middle - radius):middle + radius]
    nfft = 2 ** int(np.ceil(np.log2(len(signal) * 4)))
    mag = abs(np.fft.rfft((signal - signal.mean()) * np.hanning(len(signal)), nfft))
    freq = np.fft.rfftfreq(nfft, 1 / SR)
    count = 0
    for harmonic in (1, 3, 5):
        distance = abs(freq - harmonic * low)
        peak = mag[distance <= 5].max()
        noise = np.median(mag[(distance >= 8) & (distance <= 18)])
        count += peak >= max(noise, 1e-12) * 10 ** (12 / 20)
    return int(count)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("vocobox", type=Path)
    args = cli.parse_args()
    audio, markers = source["source_files"](args.vocobox)
    annotations = original_labels(args.vocobox, markers)
    notes, special = source["get_reference"](markers)
    payload = subprocess.check_output(["ffmpeg", "-v", "error", "-i", audio, "-ac", "1", "-ar", str(SR), "-f", "f32le", "pipe:1"])
    pcm = np.frombuffer(payload, dtype="<f4")
    v6 = json.loads(subprocess.check_output(["node", ROOT / "v6-pitch-frames.cjs", str(SR), "10"], input=payload))
    estimates = independent(pcm)
    estimates["v6"] = (np.arange(len(v6["values"])) * 10, np.array(v6["values"], dtype=float))
    individual = {name: Counter() for name in estimates}
    categories, evidence = Counter(), Counter()
    for start, duration, nominal in notes:
        label = 440 * 2 ** (nominal / 1200)
        freq = {name: interior(time, hz, start, duration) for name, (time, hz) in estimates.items()}
        for name, result in freq.items():
            if result is None:
                continue
            error = cents(result, label)
            individual[name].update(usable=1, within25c=int(abs(error) <= 25),
                                    octave=int(octave_delta(error)))
        if freq["v6"] is None or not octave_delta(cents(freq["v6"], label)):
            continue
        evidence["v6SignedOctaveAbove" if freq["v6"] > label else "v6SignedOctaveBelow"] += 1
        a, b = freq["praat"], freq["pyin"]
        if a is None or b is None or abs(cents(a, b)) > 30:
            categories["externalDisagreementOrMissing"] += 1
            continue
        consensus = np.sqrt(a * b)
        v6_error, label_error = cents(freq["v6"], consensus), cents(label, consensus)
        if octave_delta(v6_error) and abs(label_error) <= 50:
            kind = "externalSupportsLabel"
            other = freq["v6"]
        elif abs(v6_error) <= 50 and octave_delta(label_error):
            kind = "externalSupportsV6"
            other = label
        else:
            categories["otherRelationship"] += 1
            continue
        categories[kind] += 1
        odd = odd_evidence(pcm, start + duration / 2, min(consensus, other))
        direction = "Lower" if consensus < other else "Higher"
        evidence[f"{kind}_consensus{direction}_oddEvidence{odd >= 2}"] += 1
    print(json.dumps({
        "sourceRevision": source["REVISION"], "audioSha256": sha256(audio.read_bytes()).hexdigest(),
        "markersSha256": sha256(markers.read_bytes()).hexdigest(),
        "versions": {"praat": parselmouth.PRAAT_VERSION, "parselmouth": parselmouth.__version__, "librosa": librosa.__version__},
        "audacityProjectChecks": annotations, "ordinaryMarkers": len(notes), "specialExcluded": len(special),
        "byEstimator": individual, "v6OctaveComparison": categories, "spectralAndDirection": evidence,
    }, indent=2))


if __name__ == "__main__":
    main()

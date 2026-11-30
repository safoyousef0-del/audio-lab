"""Download the complete, verified intersection of two pinned CompMusic datasets."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from math import isfinite, log2
from pathlib import Path
import re
from urllib.parse import quote
from urllib.request import urlopen

PITCH_REVISION = "55ce75a486b01306880a4cf406b79e46b6cbcf76"
TONIC_REVISION = "d0102d8b31ef5fc002e1419b8a57b2e4cb51379d"
PITCH_SOURCE = f"https://raw.githubusercontent.com/MTG/otmm_makam_recognition_dataset/{PITCH_REVISION}"
TONIC_SOURCE = f"https://raw.githubusercontent.com/MTG/otmm_tonic_dataset/{TONIC_REVISION}"
INDEX_SHA = "aaa62f70182226cd8d488ddbb6cc4bc3bb53e49af9320e35f0ed81389b8fc656"
LABEL_SHA = "c4192ee1d7343087bf1bcbc31b3923bb1f00ab6cb39bed954e183a4752ad981b"


def download(url, ceiling):
    with urlopen(url, timeout=35) as response:
        if response.status != 200:
            raise ValueError(f"Unexpected HTTP status {response.status}")
        data = response.read(ceiling + 1)
    if not data or len(data) > ceiling:
        raise ValueError("Unexpected remote file size")
    return data


def load_metadata(url, digest):
    data = download(url, 10_000_000)
    if sha256(data).hexdigest() != digest:
        raise ValueError("Metadata does not match its pinned SHA-256")
    return json.loads(data)


def select(index, verified):
    for row in index:
        key = row["mbid"].rsplit("/", 1)[-1]
        gold = verified.get(key)
        if not gold or gold["verified"] is not True:
            continue
        annotations = gold["annotations"]
        if any(annotation.get("time_interval") for annotation in annotations):
            continue
        frequencies = [a["value"] for a in annotations if isinstance(a["value"], (int, float))
                       and isfinite(a["value"]) and a["value"] > 0]
        if len(frequencies) < 2 or any(abs((1200 * log2(a / b) + 600) % 1200 - 600) > 20
                                      for a in frequencies for b in frequencies):
            continue
        if not re.fullmatch(r"[0-9a-f-]{36}", key) or "/" in row["makam"]:
            raise ValueError("Unexpected source path format")
        yield key, row["makam"], frequencies


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("destination", type=Path)
    args = cli.parse_args()
    dest = args.destination.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    idx = load_metadata(PITCH_SOURCE + "/annotations.json", INDEX_SHA)
    labels = load_metadata(TONIC_SOURCE + "/annotations.json", LABEL_SHA)
    rows = sorted(select(idx, labels))
    if len(rows) != 26 or len({key for key, _, _ in rows}) != len(rows):
        raise ValueError("Unexpected eligible recording set")

    def fetch(row):
        key, makam, tones = row
        data = download(f"{PITCH_SOURCE}/data/{quote(makam, safe='')}/{key}.pitch", 9_000_000)
        for line in data.splitlines():
            float(line)
        (dest / (key + ".pitch")).write_bytes(data)
        return {"recording": key, "tonicsHz": tones, "sha256": sha256(data).hexdigest()}

    with ThreadPoolExecutor(max_workers=5) as pool:
        records = list(pool.map(fetch, rows))
    manifest = {
        "pitchRevision": PITCH_REVISION, "tonicRevision": TONIC_REVISION,
        "sourceIndexSha256": INDEX_SHA, "sourceLabelsSha256": LABEL_SHA,
        "frameMs": 128 / 44.1, "records": records,
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()

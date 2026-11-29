"""Fetch pinned audit inputs explicitly. Requires curl and NumPy for Cairo only."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import pickle
import re
import subprocess
from urllib.parse import quote
from unicodedata import normalize

MIR = "https://raw.githubusercontent.com/andabi/music-source-separation/ba9aa531ccca08437f1efe5dec1871faebf5c840/dataset/mir-1k/"
CAIRO = "https://raw.githubusercontent.com/josephbakarji/maqamnet/a6554e4f4cfa0ed741fffddfb6b7ccdc291ba5e8/data/cairo_congress/"
ROOT = Path(__file__).resolve().parents[1]


def get(url):
    return subprocess.check_output(["curl", "-fsSL", "--retry", "2", "--max-time", "45",
                                    "--max-filesize", "16000000", url])


def fetch_mir(destination, variable):
    script = (ROOT / "tests" / "final-v5.cjs").read_text()
    ids = re.findall(r"'(\w+_\d+_\d+)'", script.split("const " + variable + " = [", 1)[1].split("];", 1)[0])

    def pair(name):
        for folder, extension in [("Wavfile", ".wav"), ("PitchLabel", ".pv")]:
            target = destination / (name + extension)
            target.write_bytes(get(MIR + folder + "/" + target.name))

    with ThreadPoolExecutor(5) as work:
        list(work.map(pair, ids))


def fetch_cairo(destination):
    import numpy as np
    from numpy.core.multiarray import _reconstruct

    class ArraysOnly(pickle.Unpickler):
        allowed = {("numpy", "dtype"): np.dtype, ("numpy", "ndarray"): np.ndarray,
                   ("numpy.core.multiarray", "_reconstruct"): _reconstruct}

        def find_class(self, module, name):
            try:
                return self.allowed[(module, name)]
            except KeyError as exc:
                raise pickle.UnpicklingError("Unexpected global in contour file") from exc

    metadata = get(CAIRO + "allfiles_metadata.csv")
    # All single-mode tracks with a tonic annotation. Selection uses metadata alone.
    eligible = [row for row in csv.DictReader(io.StringIO(metadata.decode("utf-8-sig")))
                if row["tonic_Hz"] and row["mode"] and "," not in row["mode"] and "/" not in row["mode"]]

    def extract(row):
        raw = get(CAIRO + quote(normalize("NFC", row["path"]) + ".pickle"))
        mbid = row["link"].split("/")[-1]
        if not re.fullmatch(r"[a-f0-9-]{36}", mbid):
            raise ValueError("Invalid recording identifier")
        data = ArraysOnly(io.BytesIO(raw)).load()
        contour = data["pitch_makam"]
        if not isinstance(contour, np.ndarray) or contour.dtype.kind != "f" or contour.ndim != 1:
            raise ValueError("Expected a 1D predominant-melody contour")
        clean = np.where(np.isfinite(contour) & (contour > 0), contour, 0).astype("<f4")
        (destination / (mbid + ".f32le")).write_bytes(clean.tobytes())
        return {"id": mbid, "path": row["path"], "mode": row["mode"], "tonicHz": float(row["tonic_Hz"]),
                "artist": row["artist"], "region": row["region"], "frames": len(clean),
                "originalSha256": hashlib.sha256(raw).hexdigest(), "contourSha256": hashlib.sha256(clean.tobytes()).hexdigest()}

    with ThreadPoolExecutor(5) as work:
        entries = list(work.map(extract, eligible))
    (destination / "manifest.json").write_text(json.dumps(
        {"source": CAIRO, "periodMs": 10, "metadataSha256": hashlib.sha256(metadata).hexdigest(), "tracks": entries},
        ensure_ascii=False, indent=2) + "\n")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("dataset", choices=["mir1k", "mir1k-confirmation", "cairo"])
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if args.dataset == "cairo":
        fetch_cairo(args.directory)
    else:
        fetch_mir(args.directory, "confirmationFiles" if args.dataset.endswith("confirmation") else "mirFiles")


if __name__ == "__main__":
    main()

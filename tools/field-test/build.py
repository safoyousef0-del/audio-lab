"""Build the local Windows field kit from the immutable V6 candidate."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

CANDIDATE = "b732a75a0e8a0427f6913deee0f112f5b81ad114"
APP_SHA256 = "52aeb5f0d21cbee8003aa0a583f7318b7609cff2f66001d881bcfa5e867d16b9"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCHIVE = "Audio-Lab-V6-b732a75-Windows.zip"


def build(source, go, output, target_os, arch):
    env = {**os.environ, "GOOS": target_os, "GOARCH": arch, "CGO_ENABLED": "0",
           "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOWORK": "off"}
    subprocess.run([go, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w -buildid=",
                    "-o", output, "main.go"], cwd=source, env=env, check=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--go", default=shutil.which("go"), required=not shutil.which("go"))
    cli.add_argument("--linux-test-binary", action="store_true")
    args = cli.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    html = subprocess.check_output(["git", "show", f"{CANDIDATE}:audio_lab.html"], cwd=ROOT)
    if sha256(html).hexdigest() != APP_SHA256:
        raise ValueError("Frozen candidate HTML does not match the expected SHA-256")
    go_version = subprocess.check_output([args.go, "version"], text=True).strip()
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        for name in ("main.go", "guide.html"):
            shutil.copyfile(HERE / name, source / name)
        (source / "audio_lab.html").write_bytes(html)
        files = {}
        for arch, label in (("amd64", "x64"), ("arm64", "arm64")):
            binary = source / f"AudioLabV6-{label}.exe"
            build(source, args.go, binary, "windows", arch)
            files[f"bin/{binary.name}"] = binary.read_bytes()
        if args.linux_test_binary:
            build(source, args.go, output / "audio-lab-field-linux", "linux", "amd64")
        files["START-WINDOWS.cmd"] = (HERE / "START-WINDOWS.cmd").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        files["ابدأ-هنا.txt"] = (HERE / "ابدأ-هنا.txt").read_text().replace("\n", "\r\n").encode("utf-8-sig")
        files["BUILD.txt"] = (f"Candidate: {CANDIDATE}\r\nEmbedded audio_lab.html SHA-256: {APP_SHA256}\r\n"
                              f"Build toolchain: {go_version}\r\n").encode()
        files["SHA256SUMS.txt"] = "".join(f"{sha256(data).hexdigest()}  {name}\n"
                                          for name, data in files.items()).encode()
        archive = output / ARCHIVE
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as zipped:
            for name, data in files.items():
                item = ZipInfo("Audio-Lab-V6/" + name, date_time=(2026, 11, 29, 0, 0, 0))
                item.compress_type = ZIP_DEFLATED
                zipped.writestr(item, data, compresslevel=6)
        (output / (ARCHIVE + ".sha256")).write_text(f"{sha256(archive.read_bytes()).hexdigest()}  {ARCHIVE}\n")


if __name__ == "__main__":
    main()

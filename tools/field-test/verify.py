"""Verify Windows archive packaging and exercise the same server on Linux."""
import argparse
import base64
import csv
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import ssl
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.request import urlopen
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

PHONE_HOST = "v6-test.private-network.ts.net:8443"
PROXY_HEADERS = {"Host": PHONE_HOST, "X-Forwarded-Proto": "https", "Tailscale-User-Login": "test-only"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_archive(archive, app):
    prefix = "Audio-Lab-V6/"
    names = {"bin/AudioLabV6-x64.exe", "bin/AudioLabV6-arm64.exe", "START-WINDOWS.cmd", "ابدأ-هنا.txt", "BUILD.txt"}
    with ZipFile(archive) as zip_:
        assert zip_.testzip() is None
        assert set(zip_.namelist()) == {prefix + name for name in names | {"SHA256SUMS.txt"}}
        hashes = (line.split("  ", 1) for line in zip_.read(prefix + "SHA256SUMS.txt").decode().splitlines())
        assert {name: sha for sha, name in hashes} == {name: digest(zip_.read(prefix + name)) for name in names}
        assert digest(app) in zip_.read(prefix + "BUILD.txt").decode()
        for arch, machine in (("x64", 0x8664), ("arm64", 0xAA64)):
            executable = zip_.read(prefix + f"bin/AudioLabV6-{arch}.exe")
            assert executable[:2] == b"MZ"
            header_offset, = struct.unpack_from("<I", executable, 0x3C)
            assert executable[header_offset:header_offset + 4] == b"PE\x00\x00"
            assert struct.unpack_from("<H", executable, header_offset + 4)[0] == machine
            assert app in executable
    return {"archiveSha256": digest(archive.read_bytes()), "appSha256": digest(app), "PE": ["x64", "arm64"]}


def request(path, headers=None, method="GET"):
    connection = HTTPConnection("127.0.0.1", 8765, timeout=2)
    try:
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.getheaders(), response.read()
    finally:
        connection.close()


def check_http(app):
    status, header_list, page = request("/audio_lab.html")
    assert status == 200 and page == app
    headers = dict(header_list)
    assert headers["Content-Security-Policy"].startswith("default-src 'none'; script-src 'sha256-")
    assert headers["Permissions-Policy"] == "microphone=(self), camera=(), geolocation=()"
    assert headers["Cache-Control"] == "no-store"
    assert request("/")[0] == request("/", method="HEAD")[0] == 200
    for path in ("/.git/config", "/bin/AudioLabV6-x64.exe", "/%2faudio_lab.html"):
        assert request(path)[0] == 404
    assert request("/", method="POST")[0] == 405
    assert request("/", {"Host": "outside.example"})[0] == 421
    assert request("/", {"Host": PHONE_HOST, "X-Forwarded-Proto": "https"})[0] == 421
    assert request("/", {**PROXY_HEADERS, "Tailscale-Funnel-Request": "?1"})[0] == 421
    assert request("/audio_lab.html", PROXY_HEADERS)[2] == app
    return {"loopbackCandidateExact": True, "privacyHeaders": True, "validPrivateProxy": True,
            "rejectForeignHost": True, "rejectAnonymousProxy": True, "rejectFunnel": True}


def test_proxy(cert, key):
    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = request(self.path, PROXY_HEADERS)
            self.send_response(status)
            for name, value in headers:
                if name.lower() not in ("date", "server", "transfer-encoding"):
                    self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    Thread(target=server.serve_forever, daemon=True).start()
    return server


def browse(executable, directory, app):
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-keyout", key, "-out", cert], check=True, capture_output=True)
    public = subprocess.check_output(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"])
    pin = base64.b64encode(hashlib.sha256(public).digest()).decode()
    server = test_proxy(cert, key)
    https = f"https://localhost:{server.server_port}"
    try:
        with urlopen(https + "/audio_lab.html", context=ssl.create_default_context(cafile=str(cert))) as response:
            assert response.read() == app
        args = ["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                "--ignore-certificate-errors-spki-list=" + pin]
        with sync_playwright() as playwright, playwright.chromium.launch(executable_path=executable, args=args) as browser:
            runs = {}
            for origin, width, mobile in (("http://127.0.0.1:8765", 1280, False), (https, 390, True)):
                page = browser.new_page(accept_downloads=True, permissions=["microphone"],
                                        viewport={"width": width, "height": 800},
                                        is_mobile=mobile, has_touch=mobile)
                errors, external = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda msg: errors.append(msg.text) if "Content Security Policy" in msg.text else None)
                page.on("request", lambda req: external.append(req.url) if not req.url.startswith(origin + "/") else None)
                page.goto(origin)
                expect(page.get_by_role("heading", name="اختبار Audio Lab V6")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("link", name="افتح مختبر الصوت").click()
                assert page.evaluate("isSecureContext")
                page.click("#demo")
                assert abs(float(page.locator("#hz").inner_text().split()[0]) - 440) < .1
                page.click("#start")
                expect(page.locator("#traceRows tr")).to_have_count(5)
                page.click("#stop")
                with page.expect_download() as download:
                    page.click("#save")
                payload = json.loads(download.value.path().read_text())
                with page.expect_download() as download:
                    page.click("#saveCsv")
                csv_data = download.value.path().read_text(encoding="utf-8-sig")
                assert len(payload["timeline"]) >= 5 and payload["engineVersion"] == 6
                assert len(list(csv.DictReader(io.StringIO(csv_data)))) == len(payload["timeline"])
                assert not errors and not external, (errors, external)
                runs["simulatedPrivateHttpsMobile" if mobile else "loopbackDesktop"] = {
                    "width": width, "rowsExported": len(payload["timeline"]), "nonLocalRequests": len(external)}
                page.close()
            return {"chromium": browser.version, **runs}
    finally:
        server.shutdown()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("linux_binary", type=Path)
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    app = subprocess.check_output(["git", "show", "b732a75:audio_lab.html"], cwd=root)
    archive = check_archive(args.archive, app)
    proc = subprocess.Popen([str(args.linux_binary.resolve()), "--no-browser"], stdout=subprocess.PIPE, text=True)
    try:
        until = monotonic() + 5
        while monotonic() < until:
            assert proc.poll() is None
            try:
                if request("/")[0] == 200:
                    break
            except OSError:
                pass
            sleep(.05)
        http = check_http(app)
        with TemporaryDirectory() as directory:
            browser = browse(args.chromium, Path(directory), app)
        print(json.dumps({"archive": archive, "http": http, "browser": browser}, indent=2))
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.communicate(timeout=3)


if __name__ == "__main__":
    main()

"""Serve only Audio Lab over TLS or behind a private HTTPS proxy."""
import argparse
import base64
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import ssl


def content_policy(page):
    def hashes(tag):
        blocks = re.findall(rb"<" + tag + rb"\b[^>]*>(.*?)</" + tag + rb">", page, re.DOTALL)
        return " ".join("'sha256-" + base64.b64encode(sha256(block).digest()).decode() + "'" for block in blocks)

    return (f"default-src 'none'; script-src {hashes(b'script')}; style-src {hashes(b'style')}; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


def serve(page, cert=None, key=None, bind="127.0.0.1", port=8765):
    page = page.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    policy = content_policy(page)
    if (cert is None) != (key is None):
        raise ValueError("Supply both a certificate and its key")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond(write_body=True)

        def do_HEAD(self):
            self.respond(write_body=False)

        def respond(self, write_body):
            if self.path.partition("?")[0] not in ("/", "/audio_lab.html"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Content-Security-Policy", policy)
            self.send_header("Permissions-Policy", "microphone=(self), camera=(), geolocation=()")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if write_body:
                self.wfile.write(page)

    tls = None
    if cert is not None:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key)
    server = ThreadingHTTPServer((bind, port), Handler)
    try:
        if tls is not None:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
    except BaseException:
        server.server_close()
        raise
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--behind-https-proxy", action="store_true", help="Plain HTTP backend for an authenticated HTTPS frontend")
    parser.add_argument("--bind", default="127.0.0.1", help="Defaults to loopback. Use a private interface for a remote proxy or device.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--page", type=Path, default=Path(__file__).resolve().parents[1] / "audio_lab.html")
    args = parser.parse_args()
    if args.behind_https_proxy and (args.cert or args.key):
        parser.error("--behind-https-proxy cannot be combined with --cert or --key")
    if not args.behind_https_proxy and not (args.cert and args.key):
        parser.error("supply --cert and --key for TLS, or use --behind-https-proxy")
    with serve(args.page.read_bytes(), args.cert, args.key, args.bind, args.port) as server:
        scheme = "HTTP backend" if args.behind_https_proxy else "HTTPS"
        print(f"Audio Lab {scheme} listening on {args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

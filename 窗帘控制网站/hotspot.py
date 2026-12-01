"""Serve the control page on a private interface using an existing serial gateway."""
import argparse
from http.client import HTTPConnection, HTTPException
from http.server import ThreadingHTTPServer
from ipaddress import IPv4Address
from pathlib import Path
from urllib.parse import urlsplit

import segno
from gateway import Handler


class HotspotHandler(Handler):
    def do_GET(self):
        if self.path == "/":
            self.send_index()
        elif self.path in ("/api/state", "/api/private-pairing", "/api/lan-pairing"):
            self.forward()
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/api/command":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 128:
                raise ValueError
        except ValueError:
            self.send_error(400)
            return
        self.forward(self.rfile.read(length))

    def forward(self, body=None):
        gateway = HTTPConnection(*self.server.gateway_address, timeout=5)
        headers = {key: self.headers[key] for key in ("Authorization", "Content-Type")
                   if key in self.headers}
        try:
            gateway.request(self.command, self.path, body=body, headers=headers)
            response = gateway.getresponse()
            content = response.read()
            self.send_response(response.status)
            for key in ("Content-Type", "Cache-Control", "Referrer-Policy",
                        "Content-Security-Policy", "X-Content-Type-Options"):
                if response.getheader(key):
                    self.send_header(key, response.getheader(key))
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (OSError, HTTPException):
            self.send_error(502, "Curtain gateway unavailable")
        finally:
            gateway.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=IPv4Address, required=True)
    parser.add_argument("--gateway-log", type=Path, required=True)
    parser.add_argument("--pair-qr", type=Path, required=True)
    parser.add_argument("--http-port", type=int,
                        help="Web port on this interface (default: upstream port)")
    args = parser.parse_args()
    if not args.host.is_private or args.host.is_unspecified or args.host.is_loopback:
        parser.error("Choose the private IPv4 address of the mobile hotspot.")
    lines = args.gateway_log.read_bytes().decode("ascii", errors="ignore").splitlines()
    links = [urlsplit(line) for line in lines if line.startswith("http://") and "/#token=" in line]
    if len(links) != 1:
        parser.error("Use the session log of a gateway bound to one interface.")
    upstream = links[0]
    upstream_port = upstream.port or 80
    port = upstream_port if args.http_port is None else args.http_port
    if not 1 <= port <= 65535:
        parser.error("Choose a web port from 1 to 65535.")
    if upstream.hostname == str(args.host) and upstream_port == port:
        parser.error("The serial gateway already uses this address and port.")
    with ThreadingHTTPServer((str(args.host), port), HotspotHandler) as server:
        server.gateway_address = (upstream.hostname, upstream_port)
        link = f"http://{args.host}:{port}/#{upstream.fragment}"
        segno.make_qr(link, error="m").save(str(args.pair_qr), scale=8, border=4)
        server.serve_forever()


if __name__ == "__main__":
    main()

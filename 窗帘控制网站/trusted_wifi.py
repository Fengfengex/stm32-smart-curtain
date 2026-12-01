"""Allow dashboard use on an explicitly selected Wi-Fi network."""
from ipaddress import IPv4Address

from gateway import dashboard_request
from private_access import PrivateHandler
from private_pairing import pairing_image


class TrustedWifiHandler(PrivateHandler):
    def hotspot_client(self):
        host, port = self.server.server_address
        return (self.server.open_wifi
                and IPv4Address(self.client_address[0]) in self.server.lan_network
                and dashboard_request(self, {f"{host}:{port}"}))

    def end_headers(self):
        if self.command == "HEAD" and self.path == "/" and self.server.open_wifi:
            self.send_header("X-Curtain-Wifi-Access", "open")
        super().end_headers()

    def do_GET(self):
        if self.path == "/api/access":
            if self.hotspot_client():
                self.send_data(200, {"access": "wifi"})
            else:
                self.send_data(404, {"error": "NOT_FOUND"})
            return
        if (self.path == "/api/lan-pairing" and not self.headers.get("Authorization")
                and self.hotspot_client()):
            host, port = self.server.server_address
            self.send_data(200, {"image": pairing_image(None, host, port)})
            return
        super().do_GET()

    def forward(self, body=None):
        if (self.path in ("/api/state", "/api/command") and not self.headers.get("Authorization")
                and self.hotspot_client()):
            self.headers["Authorization"] = self.server.upstream_authorization
        super().forward(body)

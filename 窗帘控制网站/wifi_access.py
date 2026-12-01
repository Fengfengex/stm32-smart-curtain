"""Keep the curtain website on the connected Windows Wi-Fi, including phone hotspots."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from io import BytesIO
from ipaddress import IPv4Address, IPv4Interface
import json
import os
from pathlib import Path
from queue import Empty, Queue
import socket
from socketserver import TCPServer
import subprocess
import tempfile
import threading
import time

import segno
from private_access import gateway_session
from private_pairing import LAN_NETWORKS
from trusted_wifi import TrustedWifiHandler


# Read the association's SSID, not the display name of a saved Windows profile.
# Matching adapter GUIDs keeps VPN and virtual Ethernet interfaces out of the result.
WLAN_WATCH = r"""
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Get-WlanAddresses {
    $profiles = [Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetConnectionProfiles()
    $adapters = [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()
    foreach ($p in $profiles) {
        if (-not $p.IsWlanConnectionProfile -or $p.GetNetworkConnectivityLevel() -eq 'None') {continue}
        foreach ($a in $adapters) {
            if ($a.OperationalStatus -ne 'Up' -or $a.NetworkInterfaceType -ne 'Wireless80211' -or ([guid]$a.Id) -ne $p.NetworkAdapter.NetworkAdapterId) {continue}
            foreach ($u in $a.GetIPProperties().UnicastAddresses) {
                if ($u.Address.AddressFamily -eq 'InterNetwork') {
                    [pscustomobject]@{ssid=$p.WlanConnectionProfileDetails.GetConnectedSsid();ip=$u.Address.ToString();mask=$u.IPv4Mask.ToString()}
                }
            }
        }
    }
}
while ($true) {
    try { [Console]::WriteLine((ConvertTo-Json -InputObject @(Get-WlanAddresses) -Compress)) }
    catch { [Console]::WriteLine('[]') }
    Start-Sleep -Milliseconds 1500
}
"""


@dataclass(frozen=True)
class Wifi:
    ssid: str
    interface: IPv4Interface


def select_wifi(line):
    for item in json.loads(line):
        addr = IPv4Interface(f"{item['ip']}/{item['mask']}")
        if item['ssid'] and any(addr.ip in network for network in LAN_NETWORKS):
            return Wifi(item['ssid'], addr)
    return None


def wifi_changes():
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    while True:
        messages = Queue()
        proc = subprocess.Popen([str(shell), '-NoProfile', '-NonInteractive', '-Command', WLAN_WATCH],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW)
        def read(stream, q):
            try:
                for line in stream:
                    q.put(line)
            finally:
                q.put(None)
        threading.Thread(target=read, args=(proc.stdout, messages), daemon=True).start()
        try:
            while True:
                try:
                    line = messages.get(timeout=8)
                    while not messages.empty():
                        line = messages.get_nowait()
                except Empty:
                    break
                if line is None:
                    break
                try:
                    wifi = select_wifi(line)
                except (ValueError, TypeError, KeyError):
                    wifi = None
                yield wifi
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()
        yield None
        time.sleep(1)


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_bytes(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class WifiServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # A phone hotspot need not provide reverse DNS for its clients.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class WifiEntry:
    def __init__(self, record, qr, open_ssid, ports=(8765, 8766)):
        self.record, self.qr = record, qr
        self.open_ssid, self.ports = open_ssid, ports
        self.listeners = {}
        self.current = self.advertised = None

    def close(self):
        for server in self.listeners.values():
            server.open_wifi = False
        self.record.unlink(missing_ok=True)
        self.qr.unlink(missing_ok=True)
        for server in self.listeners.values():
            server.shutdown()
            server.server_close()
        self.listeners.clear()
        self.current = self.advertised = None

    def update(self, wifi, session):
        desired = (wifi, session) if wifi and session else None
        if desired != self.current:
            self.close()
            self.current = desired
        if desired is None:
            return
        upstream, token = session
        host = str(wifi.interface.ip)
        public = bool(self.open_ssid and wifi.ssid == self.open_ssid)
        for port in self.ports:
            if port in self.listeners:
                continue
            try:
                server = WifiServer((host, port), TrustedWifiHandler)
            except OSError:
                continue  # DHCP may still be settling; retry even if the SSID is unchanged.
            server.gateway_address = upstream
            server.pairing_token = token
            server.upstream_authorization = 'Bearer ' + token
            server.lan_network = wifi.interface.network
            server.open_wifi = public
            threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True).start()
            self.listeners[port] = server
        if not self.listeners:
            return
        port = next(p for p in self.ports if p in self.listeners)
        endpoint = f'{host}:{port}'
        if self.advertised == endpoint:
            return
        url = f'http://{endpoint}/' + ('' if public else '#token=' + token)
        png = BytesIO()
        segno.make_qr(url, error='m').save(png, kind='png', scale=8, border=4)
        atomic_write(self.qr, png.getvalue())
        atomic_write(self.record, endpoint.encode('ascii'))
        self.advertised = endpoint
        print(f'Wi-Fi entrance http://{endpoint}/', flush=True)


@contextmanager
def single_watcher(path):
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def main():
    data = Path(os.environ['LOCALAPPDATA']) / 'CurtainControl'
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--gateway-log', type=Path, default=data / 'gateway-session.log')
    cli.add_argument('--qr-dir', type=Path, default=data)
    cli.add_argument('--open-ssid', help='Allow direct control only on this exact Wi-Fi SSID')
    args = cli.parse_args()
    entry = WifiEntry(data / 'wifi-endpoint', args.qr_dir / '01-同一WiFi.png', args.open_ssid)
    with single_watcher(data / 'wifi-watch.lock'):
        entry.close()
        stamp = session = None
        try:
            for wifi in wifi_changes():
                try:
                    change = args.gateway_log.stat().st_mtime_ns
                    if not session or change != stamp:
                        upstream, token, _ = gateway_session(args.gateway_log)
                        if not IPv4Address(upstream[0]).is_loopback:
                            raise ValueError('Expected a loopback serial gateway')
                        stamp, session = change, (upstream, token)
                    entry.update(wifi, session)
                except (OSError, ValueError):
                    session = None
                    entry.close()
        finally:
            entry.close()


if __name__ == '__main__':
    main()

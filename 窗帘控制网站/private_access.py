"""通过 Tailscale 访问自己的或经设备共享授权的窗帘网关。"""
import argparse
from http.client import HTTPConnection, HTTPException
from http.server import ThreadingHTTPServer
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import socket
import tempfile

import segno
from hotspot import HotspotHandler
from private_pairing import endpoint_proof, publish_port, tailscale_ipv4


class PrivateHandler(HotspotHandler):
    def do_HEAD(self):
        host, port = self.server.server_address
        challenge = self.headers.get("X-Curtain-Challenge", "")
        if self.path != "/" or self.client_address[0] != host or not re.fullmatch(r"[a-f0-9]{32}", challenge):
            self.send_error(404)
            return
        self.send_response(204)
        self.send_header("X-Curtain-Proof", endpoint_proof(self.server.pairing_token, host, port, challenge))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def gateway_session(log):
    # A wildcard-bound gateway prints its loopback URL as well as LAN interfaces.
    lines = log.read_bytes().decode("ascii", errors="ignore").splitlines()
    endpoints = []
    for line in lines:
        match = re.fullmatch(r"http://([0-9.]+):(\d+)/#token=([A-Za-z0-9_-]+)", line)
        if match:
            host, port, token = match.groups()
            addr = IPv4Address(host)
            if addr.is_private and not addr.is_unspecified and 1 <= int(port) <= 65535:
                endpoints.append((host, int(port), token))
    for host, port, token in sorted(endpoints, key=lambda item: not IPv4Address(item[0]).is_loopback):
        # Verify the logged IP is still assigned to this PC before sending the token.
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as check:
                check.bind((host, 0))
        except OSError:
            continue
        conn = HTTPConnection(host, port, timeout=3)
        try:
            conn.request("GET", "/api/state", headers={"Authorization": "Bearer " + token})
            response = conn.getresponse()
            if response.status == 200:
                data = json.loads(response.read(65536))
                if isinstance(data, dict) and isinstance(data.get("online"), bool):
                    return (host, port), token, data
        except (ValueError, OSError, HTTPException):
            pass
        finally:
            conn.close()
    raise ValueError("当前日志无法配对到本机网关。请先启动串口网关并指定本次 gateway-session.log。")


def serve_private(host, port, upstream, token, qr_path):
    with ThreadingHTTPServer((host, port), PrivateHandler) as server:
        server.gateway_address = upstream
        server.pairing_token = token
        qr_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=qr_path.parent, suffix=".png", delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            url = f"http://{host}:{server.server_port}/#token={token}"
            segno.make_qr(url, error="m").save(str(temp_path), scale=8, border=4)
            temp_path.replace(qr_path)
        finally:
            temp_path.unlink(missing_ok=True)
        publish_port(server.server_port)
        print(f"私网控制页 http://{host}:{server.server_port}/  配对二维码 {qr_path}", flush=True)
        server.serve_forever()


def main():
    data_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CurtainControl"
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--gateway-log", type=Path, default=data_dir / "gateway-session.log")
    cli.add_argument("--pair-qr", type=Path, default=data_dir / "私网手机配对.png")
    cli.add_argument("--http-port", type=int, help="私网网页端口，默认与串口网关一致")
    cli.add_argument("--check-gateway", action="store_true", help="单独检查电脑与控制板的连接")
    args = cli.parse_args()
    if args.http_port is not None and not 1 <= args.http_port <= 65535:
        cli.error("端口范围为 1–65535。")
    try:
        host = None if args.check_gateway else tailscale_ipv4()
        upstream, token, data = gateway_session(args.gateway_log)
        if data["online"]:
            print(f"本机网关已连接控制板，串口 {data.get('port') or '未知'}。", flush=True)
        else:
            print(f"本机网关在线，控制板离线。{data.get('reason', '')}", flush=True)
        if args.check_gateway:
            return 0 if data["online"] else 1
        serve_private(host, args.http_port or upstream[1], upstream, token, args.pair_qr)
    except FileNotFoundError:
        cli.exit(2, "找不到所需文件，请确认网关运行且本次会话日志存在。\n")
    except (ValueError, OSError) as exc:
        cli.exit(2, f"{exc}\n")
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

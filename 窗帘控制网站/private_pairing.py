"""Locate this computer's live private curtain entry without sending a pairing token to it."""
import base64
import hashlib
import hmac
from http.client import HTTPConnection, HTTPException
from io import BytesIO
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile


def tailscale_ipv4():
    executable = shutil.which("tailscale")
    if executable is None:
        candidates = (Path(r"D:\Tailscale\tailscale.exe"),
                      Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale/tailscale.exe")
        executable = next((str(path) for path in candidates if path.is_file()), None)
        if executable is None:
            raise ValueError("未找到 Tailscale 客户端。请在电脑安装并登录 Tailscale。")
    try:
        result = subprocess.run([executable, "status", "--json"], capture_output=True, timeout=3,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        status = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ValueError("未取得 Tailscale 状态。请检查电脑的连接。") from exc
    if not isinstance(status, dict) or result.returncode or status.get("BackendState") != "Running":
        raise ValueError("Tailscale 尚未连接。")
    local = status.get("Self")
    for candidate in (local.get("TailscaleIPs") or []) if isinstance(local, dict) else []:
        try:
            addr = IPv4Address(candidate)
        except ValueError:
            continue
        if addr in IPv4Network("100.64.0.0/10"):
            return str(addr)
    raise ValueError("Tailscale 未分配本机私网 IPv4。")


def port_record():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CurtainControl/private-access-port"


def publish_port(port):
    record = port_record()
    record.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=record.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(str(port).encode("ascii"))
    try:
        tmp.replace(record)
    finally:
        tmp.unlink(missing_ok=True)


def endpoint_proof(token, host, port, challenge):
    message = f"private-curtain-v1/{host}/{port}/{challenge}".encode("ascii")
    return hmac.new(token.encode("ascii"), message, hashlib.sha256).hexdigest()


def verify_local_proxy(token, host, port):
    if not 1 <= port <= 65535:
        raise ValueError("入口端口无效。")
    # Binding the request to the advertised address fails if this PC lost it.
    # The response proves the listener still serves this session, without sending it the token.
    challenge = secrets.token_hex(16)
    conn = HTTPConnection(host, port, timeout=1, source_address=(host, 0))
    try:
        conn.request("HEAD", "/", headers={"X-Curtain-Challenge": challenge})
        response = conn.getresponse()
        proof = response.getheader("X-Curtain-Proof", "").encode("latin-1")
        expected = endpoint_proof(token, host, port, challenge).encode("ascii")
        if response.status != 204 or not hmac.compare_digest(proof, expected):
            raise ValueError("入口尚未连接到本次网关会话。")
        return response.getheader("X-Curtain-Wifi-Access") == "open"
    except HTTPException as exc:
        raise ValueError("窗帘入口不可用。") from exc
    finally:
        conn.close()


def pairing_image(token, host, port):
    import segno
    png = BytesIO()
    url = f"http://{host}:{port}/"
    if token is not None:
        url += f"#token={token}"
    segno.make_qr(url, error="m").save(
        png, kind="png", scale=8, border=4)
    return base64.b64encode(png.getvalue()).decode("ascii")


LAN_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def lan_qr(token, gateway_address, connected_host):
    host, port = gateway_address
    local_backend = IPv4Address(host).is_loopback
    if local_backend:
        record = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CurtainControl/wifi-endpoint"
        host, port_text = record.read_text(encoding="ascii").strip().split(":")
        port = int(port_text)
    elif host == "0.0.0.0":
        # getsockname() supplies the local side of this accepted connection.
        host = connected_host
        if not any(IPv4Address(host) in network for network in LAN_NETWORKS):
            # UDP connect selects the OS route without transmitting a datagram.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                route.connect(("192.0.2.1", 9))
                host = route.getsockname()[0]
    addr = IPv4Address(host)
    if not any(addr in network for network in LAN_NETWORKS):
        raise ValueError("网关未监听可分享的局域网地址。")
    if local_backend and verify_local_proxy(token, str(addr), port):
        return pairing_image(None, str(addr), port)
    return pairing_image(token, str(addr), port)


def private_qr(token, gateway_address):
    host = tailscale_ipv4()
    bind_host, port = gateway_address
    if bind_host not in (host, "0.0.0.0"):
        port = int(port_record().read_text(encoding="ascii"))
        verify_local_proxy(token, host, port)
    return pairing_image(token, host, port)

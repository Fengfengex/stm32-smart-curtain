"""Start or reuse the Windows curtain services and open the local dashboard."""
import ctypes
from contextlib import ExitStack
import errno
import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time

from private_pairing import tailscale_ipv4, verify_local_proxy
from wifi_access import single_watcher


SITE = Path(__file__).resolve().parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "CurtainControl"
SESSION = DATA / "loopback-session.log"
QR = DATA / "手机二维码"
OPEN_SSID = os.environ.get("CURTAIN_OPEN_SSID")
HOST, PORT = "127.0.0.1", 8765
URL = f"http://{HOST}:{PORT}/"


def start(script, *args):
    python = DATA / "python-env/Scripts/python.exe"
    with (DATA / "dashboard-startup-errors.log").open("ab") as errors:
        return subprocess.Popen(
            [str(python), "-B", "-u", str(SITE / script), *map(str, args)],
            cwd=SITE, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
        )


def gateway_ready(token):
    conn = HTTPConnection(HOST, PORT, timeout=1)
    try:
        conn.request("GET", "/api/access", headers={"X-Curtain-Client": "dashboard"})
        answer = conn.getresponse()
        data = json.loads(answer.read(4096)) if answer.status == 200 else {}
        if (not isinstance(data, dict) or data.get("access") != "local" or not isinstance(data.get("token"), str)
                or not hmac.compare_digest(token, data["token"])):
            raise RuntimeError("本机 8765 端口上的服务与当前窗帘配对记录不一致。")
        return True
    except (ConnectionRefusedError, TimeoutError):
        if port_available(HOST):
            return False
        raise
    finally:
        conn.close()


def port_available(host):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((host, PORT))
        except OSError:
            return False
        return True


def watcher_running():
    try:
        with single_watcher(DATA / "wifi-watch.lock"):
            return False
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EDEADLK):
            return True
        raise


def wait_ready(process, check, name):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if check():
            return
        if process.poll() is not None:
            break
        time.sleep(.25)
    raise RuntimeError(f"{name}未就绪，可在 {DATA / 'dashboard-startup-errors.log'} 查看详情。")


def open_dashboard():
    try:
        content = SESSION.read_bytes().splitlines()
    except FileNotFoundError:
        raise RuntimeError(f"缺少本机窗帘配对记录 {SESSION}。") from None
    prefix = (URL + "#token=").encode("ascii")
    tokens = {line[len(prefix):] for line in content if line.startswith(prefix)}
    if len(tokens) != 1 or not re.fullmatch(rb"[A-Za-z0-9_-]{32}", next(iter(tokens))):
        raise RuntimeError("本机网关配对记录无效。")
    token = tokens.pop().decode("ascii")

    if not gateway_ready(token):
        process = start("gateway.py", "--host", HOST, "--http-port", PORT, "--reuse-session", SESSION)
        wait_ready(process, lambda: gateway_ready(token), "串口网关")
    os.startfile(URL)

    if not watcher_running():
        wifi_args = ["--gateway-log", SESSION, "--qr-dir", QR]
        if OPEN_SSID:
            wifi_args.extend(["--open-ssid", OPEN_SSID])
        process = start("wifi_access.py", *wifi_args)
        wait_ready(process, watcher_running, "局域网入口")
    try:
        host = tailscale_ipv4()
    except ValueError:
        return  # The local and Wi-Fi pages are already available.

    def private_ready():
        try:
            verify_local_proxy(token, host, PORT)
            return True
        except (ConnectionRefusedError, TimeoutError):
            if port_available(host):
                return False
            raise

    if not private_ready():
        process = start("private_access.py", "--gateway-log", SESSION,
                        "--pair-qr", QR / "02-Tailscale私网.png")
        wait_ready(process, private_ready, "Tailscale 私网入口")


def main():
    with ExitStack() as locks:
        try:
            locks.enter_context(single_watcher(DATA / "dashboard-start.lock"))
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EDEADLK):
                return  # The previous double-click is already starting the services.
            raise
        open_dashboard()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, HTTPException) as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), "窗帘控制台", 0x30)

"""LAN web control for the smart curtain. Run: python gateway.py --help"""
import argparse
from collections import deque
from dataclasses import dataclass, field
import hmac
import ipaddress
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import queue
import re
import secrets
import socket
import threading
import time

from private_pairing import lan_qr, private_qr

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None

COMMANDS = {"OPEN", "CLOSE", "MODE AUTO", "MODE MANUAL", "STATUS"}
LIGHT_COMMAND = re.compile(r"SET LIGHT (?:0|[1-9][0-9]?|100)")
EVENT_KINDS = (
    "RAIN_ON", "RAIN_OFF", "RAIN_CLOSE", "AUTO_OPEN", "AUTO_CLOSE",
    "KEY_OPEN", "KEY_CLOSE", "KEY_BLOCKED", "REMOTE_OPEN", "REMOTE_CLOSE",
    "REMOTE_BLOCKED", "MODE_AUTO", "MODE_MANUAL", "MODE_SET",
)
EVENT_FRAMES = {f"EVENT kind={kind}".encode("ascii"): kind for kind in EVENT_KINDS}
EVENT_LIMIT = 20
STALE_AFTER = 3.0
ACK_TIMEOUT = 1.5


def parse_state(line):
    """Reject incomplete/malformed frames, including an old device's protocol."""
    if not line.startswith("STATE "):
        return None
    try:
        pairs = [word.split("=", 1) for word in line[6:].split()]
        values = dict(pairs)
        if len(values) != len(pairs):
            return None
        mode, curtain = values["mode"], values["curtain"]
        light, rain = int(values["light"]), int(values["rain"])
        wet = values["wet"]
        if mode not in ("AUTO", "MANUAL", "SET") or curtain not in ("OPEN", "CLOSE", "CLOSED"):
            return None
        if not 0 <= light <= 100 or not 0 <= rain <= 4095 or wet not in ("0", "1"):
            return None
        state = {"mode": mode, "curtain": "OPEN" if curtain == "OPEN" else "CLOSE",
                 "light": light, "rain": rain, "wet": wet == "1"}
        for field_name, maximum in (("light_adc", 4095), ("light_threshold", 100)):
            if field_name not in values:
                continue
            raw = values[field_name]
            if not raw.isascii() or not raw.isdecimal():
                return None
            reading = int(raw)
            if reading > maximum:
                return None
            state[field_name] = reading
        if "light_edit" in values:
            if values["light_edit"] not in ("0", "1") or "light_threshold" not in state:
                return None
            state["light_edit"] = values["light_edit"] == "1"
        return state
    except (KeyError, ValueError):
        return None


@dataclass
class Command:
    text: str
    generation: int
    expires: float
    done: threading.Event = field(default_factory=threading.Event)
    result: str = "TIMEOUT"

    def finish(self, result):
        self.result = result
        self.done.set()


class Gateway:
    def __init__(self, port):
        self.configured_port = port
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.commands = queue.Queue(maxsize=1)
        self.stop = threading.Event()
        self.state = None
        self.seen = 0.0
        self.received_at = None
        self.events = deque(maxlen=EVENT_LIMIT)
        self.generation = 0
        self.port_name = None
        self.reason = "正在查找串口"

    def available_port(self):
        if self.configured_port:
            return self.configured_port
        devices = [d.device for d in list_ports.comports()
                   if (d.vid == 0x1A86 and d.pid in (0x7523, 0x5523))
                   or "CH340" in f"{d.description} {d.product}".upper()]
        if len(devices) == 1:
            return devices[0]
        if devices:
            raise OSError("检测到多个 USB 串口模块，请用 --port 指定 HW-597 的串口")
        raise OSError("未检测到 HW-597 USB 串口模块，接入后会自动重连")

    def disconnected(self, reason):
        with self.lock:
            self.generation += 1
            self.state = None
            self.port_name = None
            self.reason = reason

    def snapshot(self):
        with self.lock:
            online = self.state is not None and time.monotonic() - self.seen < STALE_AFTER
            return {"online": online, "port": self.port_name,
                    "reason": "" if online else self.reason,
                    "state": self.state.copy() if online else None,
                    "received_at": self.received_at,
                    "events": list(self.events)}

    def command(self, text):
        # Serialize operations so an ACK always corresponds to one user command.
        if not self.busy.acquire(blocking=False):
            return "BUSY"
        try:
            with self.lock:
                if self.state is None or time.monotonic() - self.seen >= STALE_AFTER:
                    return "OFFLINE"
                if LIGHT_COMMAND.fullmatch(text) and not self.state.get("light_edit"):
                    return "UNSUPPORTED"
                request = Command(text, self.generation, time.monotonic() + ACK_TIMEOUT)
            try:
                self.commands.put_nowait(request)
            except queue.Full:
                return "BUSY"
            request.done.wait(ACK_TIMEOUT + 0.4)
            return request.result
        finally:
            self.busy.release()

    def run(self):
        if serial is None:
            self.disconnected("缺少 pyserial。请在电脑运行 python -m pip install pyserial 后重启网关")
            return
        while not self.stop.is_set():
            try:
                name = self.available_port()
                with serial.Serial(name, 115200, timeout=.05, write_timeout=.3) as port:
                    port.reset_input_buffer()
                    with self.lock:
                        self.port_name = name
                        self.reason = "串口已连接，等待 STM32 回传"
                    self.read_loop(port)
            except (OSError, serial.SerialException) as exc:
                self.disconnected(str(exc) or "串口已断开")
            self.stop.wait(1.0)

    def read_loop(self, port):
        connected = time.monotonic()
        last_state = connected
        next_query = connected
        pending = None
        buffer = bytearray()
        try:
            while not self.stop.is_set():
                now = time.monotonic()
                if now - last_state >= STALE_AFTER:
                    raise OSError("未收到 STM32 状态，正在重连")
                if pending and now >= pending.expires:
                    pending.finish("TIMEOUT")
                    pending = None
                    raise OSError("设备确认超时，正在重新同步")
                if pending is None:
                    try:
                        request = self.commands.get_nowait()
                    except queue.Empty:
                        request = None
                    if request:
                        if request.generation != self.generation or now >= request.expires:
                            request.finish("OFFLINE")
                        else:
                            pending = request
                            port.write((request.text + "\n").encode("ascii"))
                    elif now >= next_query:
                        # STATUS replies with a STATE line, never an untagged OK.
                        port.write(b"STATUS\n")
                        next_query = now + 0.8

                buffer.extend(port.read(max(1, min(1024, port.in_waiting))))
                while b"\n" in buffer:
                    end = buffer.index(b"\n")
                    frame = bytes(buffer[:end]).removesuffix(b"\r")
                    del buffer[:end + 1]
                    kind = EVENT_FRAMES.get(frame)
                    if kind is not None:
                        with self.lock:
                            self.events.appendleft({"kind": kind, "at": time.time_ns() // 1_000_000})
                        continue
                    line = frame.strip().decode("ascii", errors="replace")
                    state = parse_state(line)
                    if state is not None:
                        last_state = time.monotonic()
                        with self.lock:
                            self.state = state
                            self.seen = last_state
                            self.received_at = time.time_ns() // 1_000_000
                        if pending and pending.text == "STATUS":
                            pending.finish("OK")
                            pending = None
                    elif pending and pending.text != "STATUS":
                        if line in ("OK", "ERR MODE", "ERR RAIN_LOCK", "ERR COMMAND"):
                            pending.finish(line.removeprefix("ERR "))
                            pending = None
                            next_query = time.monotonic()
                if len(buffer) > 1024:
                    raise OSError("串口数据缺少换行，正在重新同步")
        finally:
            if pending:
                pending.finish("OFFLINE")


def dashboard_request(handler, allowed_hosts):
    """Only same-origin dashboard fetches may use an ambient local session."""
    host = handler.headers.get("Host", "")
    origin = handler.headers.get("Origin")
    return (host in allowed_hosts
            and handler.headers.get("X-Curtain-Client") == "dashboard"
            and handler.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            and origin in (None, "http://" + host))


class Handler(BaseHTTPRequestHandler):
    server_version = "Curtain"

    def log_message(self, *_):
        pass

    def send_data(self, status, data, kind="application/json; charset=utf-8"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def authorized(self):
        actual = self.headers.get("Authorization", "").encode("utf-8")
        if hmac.compare_digest(actual, self.server.authorization):
            return True
        self.send_data(HTTPStatus.UNAUTHORIZED, {"error": "UNAUTHORIZED"})
        return False

    def send_index(self):
        try:
            content = Path(__file__).with_name("index.html").read_bytes()
        except OSError:
            self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "Control page unavailable")
            return
        self.send_data(HTTPStatus.OK, content, "text/html; charset=utf-8")

    def do_GET(self):
        if self.path == "/":
            self.send_index()
        elif self.path == "/api/access":
            host, port = self.server.server_address
            if (host == "127.0.0.1" and self.client_address[0] == host and
                    dashboard_request(self, {f"{host}:{port}", f"localhost:{port}"})):
                token = self.server.authorization.removeprefix(b"Bearer ").decode("ascii")
                self.send_data(HTTPStatus.OK, {"access": "local", "token": token})
            else:
                self.send_data(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
        elif self.path == "/api/state":
            if self.authorized():
                self.send_data(HTTPStatus.OK, self.server.gateway.snapshot())
        elif self.path in ("/api/lan-pairing", "/api/private-pairing"):
            if not self.authorized():
                return
            lan = self.path == "/api/lan-pairing"
            try:
                token = self.server.authorization.removeprefix(b"Bearer ").decode("ascii")
                if lan:
                    image = lan_qr(token, self.server.server_address, self.connection.getsockname()[0])
                else:
                    image = private_qr(token, self.server.server_address)
            except (OSError, ValueError, ImportError):
                self.send_data(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "LAN_UNAVAILABLE" if lan else "PRIVATE_UNAVAILABLE"})
                return
            self.send_data(HTTPStatus.OK, {"image": image})
        else:
            self.send_data(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})

    def do_POST(self):
        if self.path != "/api/command":
            self.send_data(HTTPStatus.NOT_FOUND, {"error": "NOT_FOUND"})
            return
        if not self.authorized():
            return
        if self.headers.get_content_type() != "application/json":
            self.send_data(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON_REQUIRED"})
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 1 <= n <= 128:
                raise ValueError
            payload = json.loads(self.rfile.read(n))
            cmd = payload["command"]
            if not isinstance(cmd, str) or (cmd not in COMMANDS and not LIGHT_COMMAND.fullmatch(cmd)):
                raise ValueError
        except (KeyError, TypeError, ValueError, UnicodeError):
            self.send_data(HTTPStatus.BAD_REQUEST, {"error": "COMMAND"})
            return
        result = self.server.gateway.command(cmd)
        statuses = {"OK": 200, "RAIN_LOCK": 409, "MODE": 409, "BUSY": 409,
                    "TIMEOUT": 504, "OFFLINE": 503, "COMMAND": 400, "UNSUPPORTED": 409}
        self.send_data(statuses[result], {"result": result})


def main():
    cli = argparse.ArgumentParser(description="智能窗帘局域网手机控制页和串口网关")
    cli.add_argument("--port", default=None, help="串口，如 COM4；默认自动查找 HW-597 等 CH340 串口模块")
    cli.add_argument("--host", default="0.0.0.0", help="监听 IPv4 地址")
    cli.add_argument("--http-port", type=int, default=8765, help="网页端口，默认 8765")
    cli.add_argument("--pair-qr", type=Path, help="将当前手机配对二维码写入指定的本地 PNG 文件")
    cli.add_argument("--reuse-session", type=Path,
                     help="从当前用户的网关会话日志沿用此地址和端口的原配对")
    args = cli.parse_args()
    try:
        ipaddress.IPv4Address(args.host)
    except ValueError:
        cli.error("--host 需要 IPv4 地址")
    if not 0 <= args.http_port <= 65535:
        cli.error("--http-port 必须在 0 到 65535 之间")
    gateway = Gateway(args.port)
    if args.reuse_session:
        if args.host == "0.0.0.0" or args.http_port == 0:
            cli.error("复用配对时须指定原监听地址和端口。")
        prefix = f"http://{args.host}:{args.http_port}/#token=".encode("ascii")
        try:
            lines = args.reuse_session.read_bytes().splitlines()
        except OSError:
            cli.error("无法读取原网关会话日志。")
        tokens = {line[len(prefix):] for line in lines if line.startswith(prefix)}
        if len(tokens) != 1 or not re.fullmatch(rb"[A-Za-z0-9_-]{32}", next(iter(tokens))):
            cli.error("会话日志缺少该地址和端口的唯一有效配对。")
        token = tokens.pop().decode("ascii")
    else:
        token = secrets.token_urlsafe(24)
    with ThreadingHTTPServer((args.host, args.http_port), Handler) as server:
        server.gateway = gateway
        server.authorization = ("Bearer " + token).encode("ascii")
        if args.host == "0.0.0.0":
            addresses = {"127.0.0.1"}
            for addr in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                addresses.add(addr[4][0])
        else:
            addresses = {args.host}
        print("手机和电脑连接同一局域网，使用电脑局域网 IP 的完整链接。按 Ctrl+C 停止。", flush=True)
        for host in sorted(addresses):
            url = f"http://{host}:{server.server_port}/#token={token}"
            if args.reuse_session:
                print(f"已沿用原有配对 http://{host}:{server.server_port}/", flush=True)
            else:
                print(url, flush=True)
            if args.pair_qr and host == args.host and not ipaddress.ip_address(host).is_loopback:
                import segno
                args.pair_qr.parent.mkdir(parents=True, exist_ok=True)
                segno.make_qr(url, error="m").save(str(args.pair_qr), scale=8, border=4)
        thread = threading.Thread(target=gateway.run, name="curtain-serial", daemon=True)
        thread.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            gateway.stop.set()
            thread.join(2)


if __name__ == "__main__":
    main()


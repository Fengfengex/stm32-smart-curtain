"""Open the paired dashboard on the Windows computer connected to the curtain."""
import ctypes
from html import escape
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlencode

from private_access import gateway_session


def open_pairing(data_dir):
    (host, port), token, _ = gateway_session(data_dir / "gateway-session.log")
    fragment = urlencode({"token": token, "view": "pairing"})
    url = escape(f"http://{host}:{port}/#{fragment}", quote=True)
    # Only the temporary filename goes to the Windows file association. Opening
    # the URL directly could put the pairing token on the browser command line.
    with TemporaryDirectory(prefix="open-", dir=data_dir) as temp_dir:
        page = Path(temp_dir) / "pairing.html"
        page.write_text(
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="referrer" content="no-referrer">'
            f'<meta http-equiv="refresh" content="0; url={url}">'
            f'<title>窗帘配对</title><a href="{url}">打开窗帘配对页面</a></html>',
            encoding="utf-8",
        )
        os.startfile(str(page))
        time.sleep(30)  # Allow a cold-started browser to read the redirect.


if __name__ == "__main__":
    try:
        open_pairing(Path(os.environ["LOCALAPPDATA"]) / "CurtainControl")
    except (OSError, ValueError, KeyError):
        ctypes.windll.user32.MessageBoxW(
            None, "请确认这台电脑的窗帘网关已启动，然后重新打开配对页面。", "窗帘配对", 0x30
        )

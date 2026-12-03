"""Verify the packaged EXE through Chromium DevTools.

Run with: py tests/smoke_exe.py
Launches the built EXE with a local debug port, checks that the bundled UI and
QWebChannel bridge work, exercises loadFile/getState, and writes a screenshot.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
EXE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "DownloadSongForLazyPipl.exe"
SAMPLE = ROOT / "muzik.sample.txt"
SHOT = Path(os.environ["TEMP"]) / "opencode" / "qt_app_screen.png"
TAB_SHOT = Path(os.environ["TEMP"]) / "opencode" / "qt_exe_tab.png"
PORT = 9333


def recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("socket closed")
        data += chunk
    return data


def send_text(sock: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    header = bytearray([0x81])
    if len(payload) < 126:
        header.append(0x80 | len(payload))
    elif len(payload) < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", len(payload)))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", len(payload)))
    header.extend(mask)
    header.extend(bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
    sock.sendall(header)


def recv_text(sock: socket.socket) -> str:
    while True:
        first, second = recv_exact(sock, 2)
        opcode = first & 0x0F
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", recv_exact(sock, 8))[0]
        masked = bool(second & 0x80)
        mask = recv_exact(sock, 4) if masked else b""
        payload = recv_exact(sock, length)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        if opcode == 0x1:
            return payload.decode("utf-8")
        if opcode == 0x8:
            raise ConnectionError("websocket closed")


def connect(ws_url: str) -> socket.socket:
    rest = ws_url.split("://", 1)[1]
    hostport, path = rest.split("/", 1)
    host, port = hostport.split(":", 1)
    sock = socket.create_connection((host, int(port)), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    request = (
        f"GET /{path} HTTP/1.1\r\n"
        f"Host: {hostport}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"Origin: http://{hostport}\r\n\r\n"
    )
    sock.sendall(request.encode())
    response = b""
    while b"\r\n\r\n" not in response:
        response += sock.recv(4096)
    if b" 101 " not in response.split(b"\r\n", 1)[0]:
        raise ConnectionError(response.decode(errors="replace"))
    expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
    if expected.lower() not in response.lower():
        raise ConnectionError("bad websocket accept")
    return sock


def evaluate(sock: socket.socket, expr: str, request_id: int) -> object:
    send_text(
        sock,
        json.dumps(
            {
                "id": request_id,
                "method": "Runtime.evaluate",
                "params": {"expression": expr, "returnByValue": True, "awaitPromise": True},
            }
        ),
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        message = json.loads(recv_text(sock))
        if message.get("id") == request_id:
            result = message.get("result", {}).get("result", {})
            return result.get("value")
    raise TimeoutError(expr)


def call(sock: socket.socket, method: str, params: dict, request_id: int) -> dict:
    send_text(sock, json.dumps({"id": request_id, "method": method, "params": params}))
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        message = json.loads(recv_text(sock))
        if message.get("id") == request_id:
            return message.get("result", {})
    raise TimeoutError(method)


def wait_ready(sock: socket.socket) -> dict:
    """The DevTools target appears before the bundled page is ready."""
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        raw = evaluate(
            sock,
            """(() => {
                const bg = document.querySelector('.app-bg-image');
                return JSON.stringify({
                    ready: document.readyState,
                    api: !!window.api,
                    cards: document.querySelectorAll('[data-glass]').length,
                    glass: Array.from(document.querySelectorAll('.glass-box')).filter(b => (b.style.backdropFilter || '').length > 0).length,
                    preblur: bg ? getComputedStyle(bg).filter : '',
                    status: document.getElementById('statusText')?.textContent
                });
            })()""",
            100,
        )
        if not isinstance(raw, str):
            time.sleep(0.4)
            continue
        data = json.loads(raw)
        if data.get("api") and data.get("cards", 0) >= 6:
            return data
        time.sleep(0.4)
    raise TimeoutError("UI/bridge did not become ready")


def wait_page() -> dict:
    deadline = time.monotonic() + 45
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=2) as response:
                pages = json.load(response)
            for page in pages:
                if page.get("type") == "page" and "index.html" in page.get("url", ""):
                    return page
        except Exception as exc:  # noqa: BLE001 - startup polling
            last = exc
        time.sleep(0.5)
    raise TimeoutError(f"debug page not ready: {last}")


def main() -> int:
    if not EXE.is_file():
        print(f"missing EXE: {EXE}", flush=True)
        return 1
    SHOT.parent.mkdir(parents=True, exist_ok=True)
    SHOT.unlink(missing_ok=True)
    env = os.environ.copy()
    env["QTWEBENGINE_REMOTE_DEBUGGING"] = str(PORT)
    env["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
    env["DSFL_SCREENSHOT"] = "1"

    proc = subprocess.Popen([str(EXE)], cwd=str(ROOT), env=env)
    sock: socket.socket | None = None
    checks: dict[str, bool] = {}
    try:
        page = wait_page()
        print(f"[page] {page.get('title')} {page.get('url')}", flush=True)
        sock = connect(page["webSocketDebuggerUrl"])

        bridge = wait_ready(sock)
        print("[bridge] " + json.dumps(bridge, ensure_ascii=False), flush=True)
        checks["api"] = bool(bridge.get("api"))
        checks["glass"] = (
            bridge.get("cards", 0) >= 6
            and bridge.get("glass", 0) == 0
            and "blur" in str(bridge.get("preblur", ""))
        )

        evaluate(sock, f"window.api.loadFile({json.dumps(str(SAMPLE))});", 2)
        time.sleep(0.5)
        evaluate(sock, "window.api.getState(s => { window.__exeState = s; });", 3)
        time.sleep(0.7)
        state_raw = evaluate(
            sock,
            "window.__exeState ? JSON.stringify({status: window.__exeState.status, tracks: window.__exeState.tracks.length}) : 'null'",
            4,
        )
        state = json.loads(state_raw)
        print("[state] " + json.dumps(state, ensure_ascii=False), flush=True)
        checks["load"] = state.get("tracks") == 3 and state.get("status") == "ready"

        call(sock, "Page.enable", {}, 5)
        evaluate(sock, "document.getElementById('tabYandexBtn').click();", 6)
        time.sleep(1.0)
        tab_state = json.loads(
            evaluate(
                sock,
                """JSON.stringify({
                    fileHidden: document.getElementById('tabFile').hidden,
                    yandexHidden: document.getElementById('tabYandex').hidden,
                    active: document.querySelector('.tab.is-active')?.id
                })""",
                7,
            )
        )
        checks["tabs"] = (
            tab_state.get("yandexHidden") is False
            and tab_state.get("fileHidden") is True
            and tab_state.get("active") == "tabYandexBtn"
        )
        print("[tabs] " + json.dumps(tab_state, ensure_ascii=False), flush=True)

        evaluate(sock, "document.getElementById('tabFileBtn').click();", 8)
        time.sleep(1.5)
        try:
            call(sock, "Page.bringToFront", {}, 9)
            shot = call(sock, "Page.captureScreenshot", {"format": "png"}, 10)
            if shot.get("data"):
                SHOT.write_bytes(base64.b64decode(shot["data"]))
        except TimeoutError:
            print("[screenshot] CDP capture timed out; checking native fallback", flush=True)
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and not SHOT.is_file():
                time.sleep(0.5)
        checks["screenshot"] = SHOT.is_file() and SHOT.stat().st_size > 10_000
        checks["alive"] = proc.poll() is None
        print(f"[screenshot] {SHOT} {SHOT.stat().st_size if SHOT.is_file() else 0} bytes", flush=True)
    except Exception as exc:  # noqa: BLE001 - report and fail
        print(f"[error] {type(exc).__name__}: {exc}", flush=True)
    finally:
        if sock is not None:
            sock.close()
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)

    for name, passed in checks.items():
        print(f"[check:{name}] {'PASS' if passed else 'FAIL'}", flush=True)
    ok = all(checks.get(k) for k in ("api", "glass", "tabs", "load", "screenshot", "alive"))
    print("[RESULT] " + ("PASS" if ok else "FAIL"), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

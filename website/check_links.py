#!/usr/bin/env python3
"""Verify generated website/dist/ links, fragments, search index, docs prose density, and optional CDP mobile overflow."""
from __future__ import annotations

import argparse
import base64
import functools
import http.server
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "website" / "dist"
DOCS_DIR = ROOT / "docs"

MAX_GUIDE_PROSE_WORDS = 320
MAX_GUIDE_PARA_CHARS = 360
MOBILE_CHECK_ROUTES = (
    "/",
    "/docs/getting-started/",
    "/docs/benchmarks/",
    "/docs/streaming-and-sse/",
)


class PageInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        if amap.get("id"):
            self.ids.add(amap["id"])
        for attr in ("href", "src", "data-index-url"):
            val = amap.get(attr)
            if val:
                self.links.append(val)


def resolve_local(url: str, current_file: Path, base: str) -> tuple[Path | None, str]:
    path_part, _, frag = url.partition("#")
    if not path_part:
        return current_file, frag
    if path_part.startswith(("http://", "https://", "mailto:", "javascript:", "data:")):
        return None, frag
    if base and path_part.startswith(base + "/"):
        rel = path_part[len(base) + 1 :]
    elif base and path_part == base:
        rel = ""
    elif path_part.startswith("/"):
        rel = path_part[1:]
    else:
        rel = os.path.normpath(os.path.join(os.path.relpath(current_file.parent, DIST), path_part))
    cand = DIST / rel
    if cand.is_dir():
        cand = cand / "index.html"
    return cand, frag


def check_docs_prose() -> list[str]:
    errs: list[str] = []
    if not DOCS_DIR.is_dir():
        return errs
    for md_file in sorted(DOCS_DIR.glob("*.md")):
        txt = md_file.read_text(encoding="utf-8")
        cleaned = re.sub(r"<!--.*?-->", "", txt, flags=re.S)
        cleaned = re.sub(r"```.*?```", "", cleaned, flags=re.S)
        prose_words = 0
        max_para_chars = 0
        for block in re.split(r"\n\s*\n", cleaned):
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            if all(
                ln.startswith(("#", "|", "---", "- ", "* ", "> "))
                or re.match(r"^\d+\. ", ln)
                for ln in lines
            ):
                for ln in lines:
                    if ln.startswith(("- ", "* ")) or re.match(r"^\d+\. ", ln):
                        prose_words += len(ln.split())
                continue
            para = " ".join(lines)
            prose_words += len(para.split())
            max_para_chars = max(max_para_chars, len(para))
        if prose_words > MAX_GUIDE_PROSE_WORDS:
            errs.append(
                f"docs/{md_file.name}: prose word count {prose_words} exceeds budget {MAX_GUIDE_PROSE_WORDS}"
            )
        if max_para_chars > MAX_GUIDE_PARA_CHARS:
            errs.append(
                f"docs/{md_file.name}: paragraph length {max_para_chars} chars exceeds budget {MAX_GUIDE_PARA_CHARS}"
            )
    return errs


def find_headless_browser() -> str | None:
    env_bin = os.environ.get("CHROME_BIN")
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    candidates = [
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("brave-browser"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return None


class _CDPClient:
    def __init__(self, ws_url: str) -> None:
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        self.sock = socket.create_connection((host, port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket handshake closed")
            buf += chunk
        header, self._buf = buf.split(b"\r\n\r\n", 1)
        if b"101 " not in header.splitlines()[0]:
            raise RuntimeError(f"CDP WebSocket upgrade failed: {header.splitlines()[0]!r}")
        self._id = 0

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP WebSocket EOF")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _recv_frame(self) -> str:
        while True:
            b1, b2 = self._read_exact(2)
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            payload = self._read_exact(length)
            if opcode == 0x8:
                raise RuntimeError("CDP WebSocket closed by peer")
            if opcode == 0x1:
                return payload.decode("utf-8")

    def _send_text(self, text: str) -> None:
        data = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def call(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        req_id = self._id
        self._send_text(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._recv_frame())
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result", {})

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def check_mobile_overflow_cdp(base: str) -> list[str]:
    browser = find_headless_browser()
    if not browser:
        return ["headless browser not found for --browser check (set CHROME_BIN)"]

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def translate_path(self, path: str) -> str:
            if base and path.startswith(base + "/"):
                path = path[len(base) :]
            elif base and path == base:
                path = "/"
            return super().translate_path(path)

    handler = functools.partial(QuietHandler, directory=str(DIST))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    http_port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        cdp_port = s.getsockname()[1]

    errs: list[str] = []
    profile_dir = tempfile.mkdtemp(prefix="aortix-cdp-")
    proc = subprocess.Popen(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={profile_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp: _CDPClient | None = None
    try:
        ws_url = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=1) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                time.sleep(0.15)
        if not ws_url:
            return ["timed out waiting for headless browser CDP endpoint"]

        cdp = _CDPClient(ws_url)
        cdp.call("Page.enable")
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
        )
        for route in MOBILE_CHECK_ROUTES:
            url = f"http://127.0.0.1:{http_port}{base}{route}"
            cdp.call("Page.navigate", {"url": url})
            wait_end = time.monotonic() + 5.0
            while time.monotonic() < wait_end:
                res = cdp.call(
                    "Runtime.evaluate",
                    {"expression": "document.readyState", "returnByValue": True},
                )
                if res.get("result", {}).get("value") == "complete":
                    break
                time.sleep(0.1)
            time.sleep(0.15)
            dims_res = cdp.call(
                "Runtime.evaluate",
                {
                    "expression": "JSON.stringify({innerW: window.innerWidth, scrollW: document.documentElement.scrollWidth})",
                    "returnByValue": True,
                },
            )
            dims = json.loads(dims_res["result"]["value"])
            if dims["innerW"] != 390:
                errs.append(f"CDP mobile check {route}: expected innerW=390, got {dims['innerW']}")
            elif dims["scrollW"] > dims["innerW"]:
                errs.append(
                    f"CDP mobile check {route}: horizontal overflow scrollW={dims['scrollW']} > innerW={dims['innerW']}"
                )
    finally:
        if cdp is not None:
            cdp.close()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(profile_dir, ignore_errors=True)
    return errs


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify generated website/dist links, prose density, and optional mobile layout.")
    parser.add_argument("--browser", action="store_true", help="Assert zero horizontal overflow at 390px mobile viewport via headless CDP")
    args = parser.parse_args()

    if not DIST.is_dir():
        print(f"FAIL: {DIST} does not exist; run python3 -u website/build.py first", file=sys.stderr)
        sys.exit(1)

    base = os.environ.get("SITE_BASE", "").rstrip("/")
    html_files = sorted(DIST.rglob("*.html"))
    if not html_files:
        print("FAIL: no HTML files found in website/dist", file=sys.stderr)
        sys.exit(1)

    inspectors: dict[Path, PageInspector] = {}
    errs: list[str] = []

    for hf in html_files:
        txt = hf.read_text(encoding="utf-8")
        if re.search(r"\{\{[A-Za-z0-9_.]+\}\}", txt):
            errs.append(f"{hf.relative_to(DIST)}: unexpanded template placeholder found")
        if "\x00TOK" in txt or "TOK0" in txt:
            errs.append(f"{hf.relative_to(DIST)}: unexpanded inline token placeholder found")
        banned_domain = "aortix" + ".dev"
        if banned_domain in txt:
            errs.append(f"{hf.relative_to(DIST)}: unprovisioned placeholder domain found")
        insp = PageInspector()
        insp.feed(txt)
        inspectors[hf.resolve()] = insp

    for hf, insp in inspectors.items():
        rel_src = hf.relative_to(DIST.resolve())
        for url in insp.links:
            target, frag = resolve_local(url, hf, base)
            if target is None:
                continue
            target_res = target.resolve()
            if not target_res.is_file():
                errs.append(f"{rel_src}: broken internal link {url!r} -> {target}")
                continue
            if frag and target_res in inspectors and frag not in inspectors[target_res].ids:
                errs.append(f"{rel_src}: missing anchor #{frag} in {target_res.relative_to(DIST.resolve())}")

    search_path = DIST / "search.json"
    if not search_path.is_file():
        errs.append("missing search.json")
    else:
        entries = json.loads(search_path.read_text(encoding="utf-8"))
        if not entries:
            errs.append("search.json is empty")
        for ent in entries:
            target, _ = resolve_local(ent["url"], DIST / "index.html", base)
            if target is None or not target.is_file():
                errs.append(f"search.json broken url: {ent['url']!r}")

    llms_dist = DIST / "llms.txt"
    if not llms_dist.is_file() or "aortix" not in llms_dist.read_text(encoding="utf-8"):
        errs.append("missing or invalid website/dist/llms.txt")

    errs.extend(check_docs_prose())
    if args.browser:
        errs.extend(check_mobile_overflow_cdp(base))

    if errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)

    total_links = sum(len(i.links) for i in inspectors.values())
    extra = f", CDP 390px mobile ({len(MOBILE_CHECK_ROUTES)} routes)" if args.browser else ""
    print(f"PASS: verified {len(html_files)} HTML pages, {total_links} links, docs prose density, search.json, llms.txt{extra}")


if __name__ == "__main__":
    main()

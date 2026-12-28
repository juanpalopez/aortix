#!/usr/bin/env python3
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(ROOT, "aortix")
DATE_RE = re.compile(rb"Date: [A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT\r\n")


def start_aortix(port: int, workers: int = 1, mode: str = "static") -> subprocess.Popen:
    env = os.environ.copy()
    env["BLOOD_THREADS"] = str(max(workers + 2, 4))
    p = subprocess.Popen(
        [BIN, f"127.0.0.1:{port}", str(workers), mode],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    t0 = time.time()
    while time.time() - t0 < 5.0:
        if p.poll() is not None:
            raise RuntimeError(f"aortix exited early: {p.stderr.read().decode()}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return p
        except OSError:
            time.sleep(0.05)
    p.terminate()
    raise RuntimeError(f"aortix failed to open port {port}")


def stop_aortix(p: subprocess.Popen) -> None:
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    if p.stderr is not None:
        p.stderr.close()


def probe(port: int, payload: bytes, timeout: float = 0.25) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=1.0) as s:
        s.settimeout(timeout)
        s.sendall(payload)
        out = b""
        try:
            while True:
                c = s.recv(65536)
                if not c:
                    out += b"<EOF>"
                    break
                out += c
        except socket.timeout:
            out += b"<OPEN>"
        return out


def parse_json_no_dup_keys(raw_bytes: bytes):
    def reject_dups(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise AssertionError(f"Duplicate JSON object key in OpenAPI output: {k!r}")
            obj[k] = v
        return obj

    return json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=reject_dups)


def validate_openapi_31_and_scalar(oa_raw: bytes, docs_raw: bytes) -> None:
    hdr_end = oa_raw.find(b"\r\n\r\n")
    assert hdr_end > 0, f"Malformed OpenAPI HTTP response: {oa_raw[:120]!r}"
    body = oa_raw[hdr_end + 4 :]
    if body.endswith(b"<OPEN>"):
        body = body[:-6]
    elif body.endswith(b"<EOF>"):
        body = body[:-5]
    spec = parse_json_no_dup_keys(body)

    assert spec.get("openapi") == "3.1.0", f"Expected openapi 3.1.0, got {spec.get('openapi')!r}"
    info = spec.get("info")
    assert isinstance(info, dict) and info.get("title") and info.get("version"), f"Invalid info: {info!r}"

    components = spec.get("components", {})
    comp_schemas = components.get("schemas", {}) if isinstance(components, dict) else {}
    sec_schemes = components.get("securitySchemes", {}) if isinstance(components, dict) else {}

    def check_schema(node, loc: str) -> None:
        if not isinstance(node, dict):
            return
        assert "nullable" not in node, f"OpenAPI 3.0 'nullable' keyword forbidden in 3.1 at {loc}: {node!r}"
        assert "example" not in node, f"Deprecated singular 'example' keyword at {loc}: {node!r}"
        if "$ref" in node:
            ref = node["$ref"]
            assert isinstance(ref, str) and ref.startswith("#/components/schemas/"), f"Bad $ref at {loc}: {ref!r}"
            target = ref[len("#/components/schemas/") :]
            assert target in comp_schemas, f"Unresolved $ref {ref!r} at {loc}"
        if "examples" in node:
            exs = node["examples"]
            assert isinstance(exs, list) and len(exs) > 0, f"Invalid examples at {loc}: {exs!r}"
            t = node.get("type")
            types = t if isinstance(t, list) else ([t] if isinstance(t, str) else [])
            if types:
                for ex in exs:
                    ok = False
                    for ty in types:
                        if ty == "null" and ex is None:
                            ok = True
                        elif ty == "boolean" and isinstance(ex, bool):
                            ok = True
                        elif ty == "integer" and isinstance(ex, int) and not isinstance(ex, bool):
                            ok = True
                        elif ty == "number" and isinstance(ex, (int, float)) and not isinstance(ex, bool):
                            ok = True
                        elif ty == "string" and isinstance(ex, str):
                            ok = True
                        elif ty == "array" and isinstance(ex, list):
                            ok = True
                        elif ty == "object" and isinstance(ex, dict):
                            ok = True
                    assert ok, f"Example {ex!r} does not match schema type {types!r} at {loc}"
        if "properties" in node and isinstance(node["properties"], dict):
            for k, v in node["properties"].items():
                check_schema(v, f"{loc}.properties.{k}")
        if "items" in node:
            check_schema(node["items"], f"{loc}.items")
        for comb in ("anyOf", "oneOf", "allOf"):
            if comb in node and isinstance(node[comb], list):
                for idx, sub in enumerate(node[comb]):
                    check_schema(sub, f"{loc}.{comb}[{idx}]")

    for name, s in comp_schemas.items():
        check_schema(s, f"components.schemas.{name}")

    paths = spec.get("paths")
    assert isinstance(paths, dict) and len(paths) > 0, f"Expected non-empty paths: {paths!r}"
    valid_methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    canonical_paths = {}
    for path_key, path_item in paths.items():
        assert isinstance(path_key, str) and path_key.startswith("/"), f"Invalid path key: {path_key!r}"
        canon = re.sub(r"\{[^}]+\}", "{}", path_key)
        assert canon not in canonical_paths, f"Duplicate canonical path template: {path_key!r} vs {canonical_paths[canon]!r}"
        canonical_paths[canon] = path_key
        assert isinstance(path_item, dict)
        for method, op in path_item.items():
            assert method in valid_methods, f"Invalid OpenAPI operation method {method!r} on {path_key}"
            assert isinstance(op, dict)
            resps = op.get("responses")
            assert isinstance(resps, dict) and len(resps) > 0, f"Missing responses on {method} {path_key}"
            for status_code, resp_obj in resps.items():
                content = resp_obj.get("content", {}) if isinstance(resp_obj, dict) else {}
                for ct, media in content.items():
                    if isinstance(media, dict) and "schema" in media:
                        check_schema(media["schema"], f"paths.{path_key}.{method}.responses.{status_code}.{ct}")
            req_body = op.get("requestBody")
            if isinstance(req_body, dict):
                for ct, media in req_body.get("content", {}).items():
                    if isinstance(media, dict) and "schema" in media:
                        check_schema(media["schema"], f"paths.{path_key}.{method}.requestBody.{ct}")
            for sec_req in op.get("security", []):
                if isinstance(sec_req, dict):
                    for scheme_name in sec_req:
                        assert scheme_name in sec_schemes, f"Undefined securityScheme {scheme_name!r} on {method} {path_key}"

    docs_hdr_end = docs_raw.find(b"\r\n\r\n")
    assert docs_hdr_end > 0, "Malformed Scalar docs HTTP response"
    docs_html = docs_raw[docs_hdr_end + 4 :].decode("utf-8")
    assert "Scalar.createApiReference('#app'" in docs_html, "Scalar docs must use modern Scalar.createApiReference mount"
    assert 'id="api-reference"' not in docs_html, "Scalar docs must not use legacy script#api-reference mount"
    assert "javascript:" not in docs_html.lower() and "data:" not in docs_html.lower(), "Unsafe URL scheme in Scalar docs HTML"


def main() -> None:
    # 1. Static mode: full API + HostHandler + HTTP/1.1 hardening
    p = start_aortix(18501, 1, "static")
    try:
        # Static /plaintext (exact 126B)
        r = probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        raw = r[:-6]
        assert len(raw) == 126, f"Expected 126B, got {len(raw)}: {raw!r}"
        assert raw.startswith(b"HTTP/1.1 200 OK\r\nServer: A\r\n")
        assert DATE_RE.search(raw)
        assert b"Content-Length: 13\r\nContent-Type: text/plain\r\n\r\nHello, World!" in raw
        print("PASS 1: static /plaintext (126B exact parity)")

        # Static JSON /health
        rh = probe(18501, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert b"Content-Type: application/json\r\n" in rh and b'{"ok":true,"framework":"aortix"}' in rh

        # Dynamic :param + ?query
        ru = probe(18501, b"GET /users/42?page=7 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert b'"id":42' in ru and b'"page":"7"' in ru and b'"framework":"aortix"' in ru
        assert probe(18501, b"GET /users/abc HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 400 ")

        # POST JSON /echo
        body = b'{"message":"hello aortix"}'
        recho = probe(18501, f"POST /echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        assert recho.startswith(b"HTTP/1.1 200 OK\r\n") and b'"echoed":"hello aortix"' in recho

        # Group + *wildcard + plugin percent-decoded param & query
        rf = probe(18501, b"GET /api/v1/files/a/b/c.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rf.startswith(b"HTTP/1.1 200 OK\r\n") and rf.endswith(b"\r\n\r\na/b/c.txt<OPEN>")
        rg = probe(18501, b"GET /api/v1/greet/John%20Doe?msg=hello+aortix%21 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rg.startswith(b"HTTP/1.1 200 OK\r\n") and rg.endswith(b"\r\n\r\nJohn Doe:hello aortix!<OPEN>")

        # HostHandler: Clock + Fs + traversal block + 404
        rt = probe(18501, b"GET /api/v1/time HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rt.startswith(b"HTTP/1.1 200 OK\r\n") and b'"unix_ns":' in rt
        rpkg = probe(18501, b"GET /api/v1/read/packages/aortix/package.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rpkg.startswith(b"HTTP/1.1 200 OK\r\n") and b'name: "aortix"' in rpkg
        assert probe(18501, b"GET /api/v1/read/../secret HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")
        assert probe(18501, b"GET /api/v1/read/does_not_exist.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
        print("PASS 2: dynamic params, query, url decode, plugin, JSON echo, groups, wildcard, and HostHandler (Clock + Fs)")

        # HTTP/1.1 RFC compliance & smuggling defense
        smuggle = (
            b"POST /other HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 44\r\n\r\n"
            b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        )
        rsm = probe(18501, smuggle)
        assert rsm.count(b"HTTP/1.1") == 1 and rsm.startswith(b"HTTP/1.1 404 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost:\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: evil host\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /plaintext HTTP/1.1\r\nHost : a\r\n\r\n").startswith(b"HTTP/1.1 400 ")
        assert probe(18501, b"GET /users/42/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
        assert probe(18501, b"GET /users///42 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 404 ")
        rhead = probe(18501, b"HEAD /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert rhead.startswith(b"HTTP/1.1 200 OK\r\n") and b"Content-Length: 13\r\n" in rhead and rhead.endswith(b"\r\n\r\n<OPEN>")
        r405 = probe(18501, b"POST /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")
        assert r405.startswith(b"HTTP/1.1 405 ") and b"Allow: GET, HEAD\r\n" in r405
        rcl = probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: keep-alive, close\r\n\r\n")
        assert b"Connection: close\r\n" in rcl and rcl.endswith(b"<EOF>")
        rvb = probe(18501, b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\nGARBAGE\r\n\r\n")
        assert rvb.startswith(b"HTTP/1.1 200 OK\r\n") and b"HTTP/1.1 400 Bad Request\r\n" in rvb and rvb.endswith(b"<EOF>")
        print("PASS 3: RFC 9110/9112 smuggling, Host, HEAD, 405 Allow, Connection list, pipeline flush")

        # Oversized >128KiB -> 431 + 0% CPU
        s = socket.create_connection(("127.0.0.1", 18501), timeout=2.0)
        s.settimeout(1.5)
        s.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Pad: " + b"A" * 140000 + b"\r\n\r\n")
        resp431 = b""
        while True:
            try:
                c = s.recv(4096)
                if not c:
                    break
                resp431 += c
            except socket.timeout:
                break
        s.close()
        time.sleep(1.5)
        cpu = float(subprocess.check_output(["ps", "-p", str(p.pid), "-o", "%cpu="], text=True).strip())
        assert resp431.startswith(b"HTTP/1.1 431 ") and cpu < 5.0, f"431 failed: {resp431!r} cpu={cpu}"
        print(f"PASS 4: oversized >128KiB -> 431 ({len(resp431)}B), cpu_after={cpu:.1f}%")

        # Backpressure 7500 pipelined
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.connect(("127.0.0.1", 18501))
        s.settimeout(2.0)
        N = 7500
        pay = b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" * N
        t = threading.Thread(target=lambda: s.sendall(pay))
        t.start()
        time.sleep(0.15)
        tot = 0
        while tot < N * 126:
            d = s.recv(65536)
            if not d:
                break
            tot += len(d)
        t.join(timeout=2.0)
        s.close()
        assert tot == N * 126, f"Backpressure: {tot}/{N*126}"
        print(f"PASS 5: backpressure 7500/7500 ({tot}B)")

        # Half-close SHUT_WR 5000 pipelined
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.connect(("127.0.0.1", 18501))
        s.settimeout(2.0)
        N2 = 5000
        pay2 = b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" * N2
        t = threading.Thread(target=lambda: (s.sendall(pay2), s.shutdown(socket.SHUT_WR)))
        t.start()
        time.sleep(0.1)
        tot2 = 0
        while True:
            d = s.recv(65536)
            if not d:
                break
            tot2 += len(d)
        t.join(timeout=2.0)
        s.close()
        assert tot2 == N2 * 126, f"Half-close: {tot2}/{N2*126}"
        print(f"PASS 6: half-close SHUT_WR 5000/5000 ({tot2}B)")
    finally:
        stop_aortix(p)

    # 2. Demo mode: before auth short-circuit, locals, cookies, CORS, static_dir, idle timeout, custom 404
    pd = start_aortix(18502, 2, "demo")
    try:
        r_deny = probe(18502, b"GET /private/me HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_deny.startswith(b"HTTP/1.1 401 ") and b"X-Powered-By: aortix\r\n" in r_deny
        assert b"Access-Control-Allow-Origin: https://example.com\r\n" in r_deny

        r_ok = probe(18502, b"GET /private/me HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Api-Key: secret\r\nCookie: a=1\r\nCookie: sid=tok99\r\n\r\n")
        assert r_ok.startswith(b"HTTP/1.1 200 OK\r\n")
        assert b"X-Auth-Checked: 1\r\n" in r_ok
        assert b"X-Powered-By: aortix\r\n" in r_ok
        assert b"Set-Cookie: checked=1; Path=/\r\n" in r_ok
        assert b"Access-Control-Allow-Credentials: true\r\n" in r_ok
        assert b"Vary: Origin\r\n" in r_ok
        assert b"\r\n\r\nrole=admin sid=tok99" in r_ok

        # Binary non-UTF-8 POST preserved in /echo-bytes
        bin_body = b"\xff\xfe\x00\x80ABCD"
        r_bin = probe(18502, f"POST /echo-bytes HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(bin_body)}\r\n\r\n".encode() + bin_body)
        assert r_bin.startswith(b"HTTP/1.1 200 OK\r\n") and r_bin.endswith(b"\r\n\r\n" + bin_body + b"<OPEN>")

        r_opt = probe(18502, b"OPTIONS /private/me HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: https://example.com\r\n\r\n")
        assert r_opt.startswith(b"HTTP/1.1 204 No Content\r\n")
        assert b"Access-Control-Allow-Methods: " in r_opt
        assert b"Vary: Origin\r\n" in r_opt
        assert b"Content-Length:" not in r_opt

        r_st = probe(18502, b"GET /static/package.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_st.startswith(b"HTTP/1.1 200 OK\r\n") and b'name: "aortix"' in r_st
        assert probe(18502, b"GET /static/..%2Fworkspace.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")
        assert probe(18502, b"GET /static/. HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").startswith(b"HTTP/1.1 403 ")

        # Redirect CRLF protection
        r_red_ok = probe(18502, b"GET /redirect?to=%2Flogin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_red_ok.startswith(b"HTTP/1.1 302 Found\r\n") and b"Location: /login\r\n" in r_red_ok
        r_red_bad = probe(18502, b"GET /redirect?to=%2Flogin%0D%0ASet-Cookie%3A%20evil%3D1 HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_red_bad.startswith(b"HTTP/1.1 400 ") and b"Set-Cookie: evil=1" not in r_red_bad and b"Location:" not in r_red_bad

        # Real OS symlink escape -> 403 and oversized static file (>16 KiB in demo) -> 413
        tmp_dir = os.path.join(ROOT, ".tmp_verify_static")
        shutil.rmtree(tmp_dir, ignore_errors=True)
        os.makedirs(tmp_dir, exist_ok=True)
        try:
            with open(os.path.join(tmp_dir, "ok.txt"), "w") as f:
                f.write("inside-root")
            with open(os.path.join(tmp_dir, "huge.bin"), "wb") as f:
                f.write(b"X" * 20000)
            os.symlink(os.path.join(ROOT, "workspace.blood"), os.path.join(tmp_dir, "escape.txt"))
            r_tok = probe(18502, b"GET /tmp-static/ok.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_tok.startswith(b"HTTP/1.1 200 OK\r\n") and b"\r\n\r\ninside-root" in r_tok
            m_et = re.search(rb'ETag: ("[^"]+")\r\n', r_tok)
            assert m_et, f"Missing ETag header on static_dir response: {r_tok!r}"
            etag_val = m_et.group(1)
            r_304 = probe(18502, b"GET /tmp-static/ok.txt HTTP/1.1\r\nHost: 127.0.0.1\r\nIf-None-Match: " + etag_val + b"\r\n\r\n")
            assert r_304.startswith(b"HTTP/1.1 304 Not Modified\r\n"), f"Expected 304: {r_304!r}"
            assert b"Content-Length:" not in r_304 and r_304.endswith(b"\r\n\r\n<OPEN>"), f"Bad 304 wire framing: {r_304!r}"
            r_sym = probe(18502, b"GET /tmp-static/escape.txt HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_sym.startswith(b"HTTP/1.1 403 "), f"Symlink escape not blocked: {r_sym!r}"
            r_huge = probe(18502, b"GET /tmp-static/huge.bin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert r_huge.startswith(b"HTTP/1.1 413 "), f"Oversized static file not blocked: {r_huge!r}"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        r_nf = probe(18502, b"GET /nope HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_nf.startswith(b"HTTP/1.1 404 ") and b"\r\n\r\nroute not found" in r_nf

        # OpenAPI 3.1 (/openapi.json), Scalar UI (/docs), and automatic Schema 422 validation
        r_oa = probe(18502, b"GET /openapi.json HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_oa.startswith(b"HTTP/1.1 200 OK\r\n") and b'"openapi":"3.1.0"' in r_oa and b'"ValidatedInput"' in r_oa
        r_sc = probe(18502, b"GET /docs HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert r_sc.startswith(b"HTTP/1.1 200 OK\r\n") and b"@scalar/api-reference" in r_sc and b"Scalar.createApiReference('#app'" in r_sc
        validate_openapi_31_and_scalar(r_oa, r_sc)
        ok_body = b'{"name":"aortix","score":99}'
        r_vok = probe(18502, f"POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(ok_body)}\r\n\r\n".encode() + ok_body)
        assert r_vok.startswith(b"HTTP/1.1 201 Created\r\n") and ok_body in r_vok
        bad_body = b'{"name":"","score":200,"extra":1}'
        r_vbad = probe(18502, f"POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(bad_body)}\r\n\r\n".encode() + bad_body)
        assert r_vbad.startswith(b"HTTP/1.1 422 Unprocessable Entity\r\n") and b"validation_failed" in r_vbad
        dup_body = b'{"name":"","name":"ok","score":50}'
        r_vdup = probe(18502, f"POST /validated HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(dup_body)}\r\n\r\n".encode() + dup_body)
        assert r_vdup.startswith(b"HTTP/1.1 422 Unprocessable Entity\r\n") and b"duplicate key" in r_vdup
        print("PASS 7: multi-worker (2w) demo mode hooks, auth, multi-Cookie, binary body, CORS Vary, static_dir, symlink/413/redirect guards, OpenAPI+Scalar+422+dup-key, custom 404")

        # Test 12 (F1 regression): pipelined burst > 2 * max_write_buf on both keep-alive and SHUT_WR
        for half_close in (False, True):
            s_burst = socket.create_connection(("127.0.0.1", 18502), timeout=2.0)
            s_burst.settimeout(1.0)
            req_burst = b"GET /static/router.blood HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" * 80
            s_burst.sendall(req_burst)
            if half_close:
                s_burst.shutdown(socket.SHUT_WR)
            bdata = b""
            while True:
                try:
                    c = s_burst.recv(65536)
                    if not c:
                        break
                    bdata += c
                    if not half_close and bdata.count(b"HTTP/1.1 200 OK\r\n") >= 80:
                        break
                except socket.timeout:
                    break
            s_burst.close()
            got_200 = bdata.count(b"HTTP/1.1 200 OK\r\n")
            got_408 = bdata.count(b"HTTP/1.1 408 Request Timeout\r\n")
            assert got_200 == 80 and got_408 == 0, f"Burst (half_close={half_close}) failed: 200={got_200}, 408={got_408}"
        print("PASS 12: pipelined burst > 2*max_write_buf (80/80 on keep-alive and 80/80 on SHUT_WR, 0 stalls/drops)")

        # Idle timeout (demo sets idle_timeout_sec=2): silent socket must be closed within ~4s
        s_idle = socket.create_connection(("127.0.0.1", 18502), timeout=2.0)
        s_idle.settimeout(4.5)
        t_idle = time.time()
        chunk = s_idle.recv(16)
        dt_idle = time.time() - t_idle
        s_idle.close()
        assert chunk == b"", f"Expected EOF on idle timeout, got {chunk!r}"
        print(f"PASS 8: idle connection timeout closed silent socket in {dt_idle:.2f}s")

        # Slowloris defense (header_timeout_sec=2): 1-byte/sec trickle must receive 408 Request Timeout & close
        s_slow = socket.create_connection(("127.0.0.1", 18502), timeout=2.0)
        s_slow.settimeout(0.2)
        t_slow = time.time()
        slow_resp = b""
        for ch in [b"G", b"E", b"T", b" ", b"/"]:
            try:
                s_slow.sendall(ch)
            except OSError:
                break
            time.sleep(0.8)
            try:
                c = s_slow.recv(4096)
                if c:
                    slow_resp += c
                if c == b"" or b"408 Request Timeout" in slow_resp:
                    break
            except socket.timeout:
                pass
        if b"408 Request Timeout" not in slow_resp:
            s_slow.settimeout(2.0)
            try:
                slow_resp += s_slow.recv(4096)
            except (socket.timeout, OSError):
                pass
        dt_slow = time.time() - t_slow
        s_slow.close()
        assert slow_resp.startswith(b"HTTP/1.1 408 Request Timeout\r\n"), f"Slowloris not rejected: {slow_resp!r}"
        print(f"PASS 9: slowloris trickle rejected with 408 Request Timeout in {dt_slow:.2f}s")
    finally:
        stop_aortix(pd)

    # 3. Connection limit (cap mode: max_connections=2 on 1 worker)
    def open_ready_keepalive(port: int, timeout: float = 1.5) -> socket.socket:
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            s = None
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=1.0)
                s.settimeout(1.0)
                s.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                resp = s.recv(4096)
                if resp.startswith(b"HTTP/1.1 200 OK\r\n"):
                    return s
                s.close()
            except OSError as exc:
                last_err = exc
                if s is not None:
                    s.close()
            time.sleep(0.01)
        raise AssertionError(f"Failed to acquire live keep-alive slot on port {port} (last_err={last_err!r})")

    pc = start_aortix(18503, 1, "cap")
    try:
        # Deterministically acquire both allowed slots even if wait_port's probe FIN is still closing
        s1 = open_ready_keepalive(18503)
        s2 = open_ready_keepalive(18503)
        # 3rd concurrent socket must be closed immediately by max_connections=2
        s3 = socket.create_connection(("127.0.0.1", 18503), timeout=2.0)
        s3.settimeout(1.0)
        try:
            s3.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            r3 = s3.recv(4096)
        except OSError:
            r3 = b""
        s3.close()
        assert r3 == b"", f"Expected 3rd connection rejected, got {r3!r}"
        # Closing 1 active connection frees a slot deterministically
        s1.close()
        s4 = open_ready_keepalive(18503)
        s4.close()
        s2.close()
        print("PASS 10: max_connections=2 rejects 3rd socket and reclaims slot cleanly")
    finally:
        stop_aortix(pc)

    # 4. Graceful shutdown on SIGTERM (both 1-worker App.listen and 2-worker serve)
    for w_cnt, port in [(1, 18504), (2, 18505)]:
        pg = start_aortix(port, w_cnt, "static")
        try:
            idle_sock = socket.create_connection(("127.0.0.1", port), timeout=2.0)
            idle_sock.settimeout(2.0)
            idle_sock.sendall(b"GET /plaintext HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert idle_sock.recv(4096).startswith(b"HTTP/1.1 200 OK\r\n")
            t0 = time.time()
            pg.terminate()
            rc = pg.wait(timeout=3.0)
            dt = time.time() - t0
            idle_sock.close()
            assert rc == 0, f"Expected graceful exit code 0 for {w_cnt}w SIGTERM, got {rc}"
            print(f"PASS 11 ({w_cnt}w): graceful SIGTERM shutdown exited rc=0 in {dt:.2f}s with idle keep-alive socket")
        finally:
            stop_aortix(pg)

    print("\nALL AORTIX LIVE COMPLIANCE & FEATURE CHECKS PASSED!")


if __name__ == "__main__":
    main()

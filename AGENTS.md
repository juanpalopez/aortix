# AGENTS.md — aortix

Project instructions for coding agents working in this repository (`aortix`).

## Stack & Workspace Layout

- **Language:** Blood `0.0.26` (`workspace.blood` pins `toolchain: "0.0.26"`, zero external dependencies).
- **Packages:**
  - `packages/aortix` — pure library package (`aortix` v0.2.0, **no `entry`**, explicit `caps`). Never put a `fn main()` that provides host layers (`std.sys.Host` / `std.tasks.PoolTasks`) inside `packages/aortix`, or `blood pkg add` consumers will be refused by the compiler.
  - `examples/cli` — demo & benchmark binary (`aortix_cli`, `entry: "aortix_cli.main"`) depending on `aortix`.
- **Language reference:** Run `blood guide` for syntax/laws, `blood guide std` for typed stdlib signatures, and `blood guide list` for all topics. Do not guess Blood syntax or stdlib APIs.
- **Auto-sync:** `blood check` and `blood test` auto-sync disk files into the Blood store.

## Verification Gate (Run After Edits)

Always verify changes from the workspace root before reporting completion:

```sh
blood test && blood check && blood lint
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./aortix --self-check
```

- `blood test` must pass 100% (currently 27/27 tests across `aortix` and all examples).
- `blood lint` must report `0 lint findings`.
- For any change under `packages/aortix/` or `examples/cli/`, also run the live TCP compliance suite:

```sh
python3 verify_aortix.py
./scripts/check_pkg_consumer.sh
```

## Blood `0.0.26` Constraints (Architecture Boundaries)

Respect these verified compiler/runtime laws to avoid dead ends:

1. **Stored function pointers (`fn(T) -> R`) cannot capture outer variables and cannot declare `needs` or `fails`.**
   - Pass request-independent data through `App.with_state(move state)` (`ctx.state`) or declarative `App` fields (`CorsConfig`, `RouteTarget.StaticDir`).
   - Perform host I/O through `Res.file` (`resolve_file_body`) or the `shareable service HostHandler` (`.host_get`/`.host_post`/`.host_put`/`.host_delete`).
2. **`fn(T) -> R` is not `Portable`.**
   - Do not wrap `App<S>` in `Shared<App<S>>` across `fork { ... }`.
   - Multi-worker `serve` constructs a per-worker `App` inside each worker thread via `shareable service AppFactory` so the hot path has zero shared locks.
3. **No `dyn` trait objects and no default generic type parameters.**
   - Use function pointers, enums (`RouteTarget<S>`, `BodyKind`, `BeforeAction`), or `service`/`layer`.
4. **Non-shareable host services:** `std.sys.Env` and `std.sys.Signals` are non-shareable in Blood `0.0.26`. Read them at startup and pass values in via state/config.
5. **Zero-alloc map lookup:** Use `Map.index_of_slice_opt` on raw byte slices rather than allocating temporary `str` keys on the request hot path.

## Performance & Protocol Invariants (Do Not Regress)

- **Zero-alloc budgets:** Keep `@budget(max_heap_allocs: 0)` passing in `packages/aortix/router.blood` (exact lookup) and `packages/aortix/test_client.blood` (static, dynamic, AOT gzip, and AOT OpenAPI/Scalar dispatch).
- **Two-phase compilation:** `App.with_config`, `.static_text`, `.static_json`, `.with_cors`, `.before`, and `.after` mark `app.compiled = false`; `App.compile()` builds `errors`, `statics`, and `fast_statics` once so config order never causes stale `Server` headers.
- **HTTP/1.1 RFC 9110/9112 hardening:**
  - Validate header names against RFC `tchar` on both request parsing and response builders (`is_safe_header_name`); reject non-HTAB CTL bytes (`< 0x20`, `0x7F`) and blank/whitespace-only values in response headers and `redirect()` locations (`is_safe_header_part`); sanitize `AppConfig.server_name`; floor `max_read_buf >= max_body_bytes + 8192`.
  - Require a single non-empty, whitespace-free `Host` header in HTTP/1.1; scan all `Cookie` headers on raw bytes before per-cookie UTF-8 conversion (`find_cookie_in_header_bytes`) so non-UTF-8 sibling cookies never erase valid cookies or hide invalid ones.
  - Preserve raw binary bodies behind `Ctx.body_bytes()` / `HostCtx.body_bytes()` without silent UTF-8 loss (keep internal raw fields private on `Ctx`/`HostCtx`).
  - Enforce `Content-Length` framing (`max_body_bytes` -> `413`) and bounded RFC 9112 §7.1 `Transfer-Encoding: chunked` request decoding (validate RFC 9112 §7.1.1 `chunk-ext` grammar, reject `TE+CL`, duplicate/non-chunked `TE`, HTTP/1.0 `TE`, bare-LF terminators immediately, and CTL bytes in chunk-size lines/trailer values -> `400`; enforce `max_body_bytes`, bounded chunked wire cap, and overflowing hex chunk sizes -> `413`, never `431`).
  - Keep `Connection: close` sticky across repeated `Connection` headers.
  - Omit `Content-Length` on `204 No Content` and `304 Not Modified`; send 0-byte body on `HEAD`, `204`, and `304`; emit RFC 9110 `ETag` (`inode-mtime-len`) and support conditional `If-None-Match` (`304`) on `GET`/`HEAD` static files.
  - On oversized requests (`> max_read_buf` or `> 64` headers), send `431` and perform RFC 9112 §9.6 graceful `shutdown_write` + recv drain so clients do not hit `ECONNRESET` and CPU returns to 0%.
  - Resume `process_read_buf` after draining backpressured `write_buf`, drain buffered responses on `peer_eof` (`SHUT_WR`), enforce `max_connections` with oversized buffer shrink on `close_slot`, enforce both `idle_timeout_sec` and Slowloris `header_timeout_sec` (`408 Request Timeout`), handle graceful `SIGINT`/`SIGTERM` shutdown (`shutdown_timeout_sec`) in both `App.listen` and multi-worker `serve` (with non-blocking accept poller + worker shutdown sentinel), and sleep on non-`WouldBlock` accept errors in both `App.listen` and `serve`.
- **File safety & routing:** `is_safe_file_path` rejects empty paths, leading `/` or `\`, NUL bytes, `.`, and `..` segments (`403`); `resolve_file_body_conditional` enforces `std.sys.Fs.resolve` root containment (blocking symlink escapes -> `403`), rejects non-regular files and files exceeding `max_static_file_bytes` (`413`) before reading, and tries `<dir>/index.html` then `404` on `.Dir` (never `500`). Dynamic routes match single slashes strictly, and `fast_statics` only accelerates routes that win `Router.lookup` and have no matching scoped/global hooks, CORS, or access logging.
- **Scoped middleware & access logging:** `.before`/`.after` inside `.group(prefix)` match only that prefix (with `/` segment boundary) across `Matched`, `405`, and `404` responses without disabling `fast_statics` outside the group; access logging uses `shareable service AccessLogger` (default `AccessLogger.None`, built-in `AccessLogger.Stderr`) enabled via `.with_access_log()`.

## Module Map

| Path | Scope |
|---|---|
| `workspace.blood` | Workspace root (`packages/*`, `examples/*`, Blood `0.0.26`) |
| `packages/aortix/wire.blood` | Wire parser, `Span`, `Method`, URL percent-decode, cookie parser, `DateCache`, `StaticTemplate`, `Allow` |
| `packages/aortix/router.blood` | `Router` (`exact_index` + dynamic segment matcher) and `ParamSpan` |
| `packages/aortix/response.blood` | `Res`, `BodyKind`, `HttpError`, MIME table, `is_safe_file_path`, `resolve_file_body`, wire encoder |
| `packages/aortix/context.blood` | `Ctx<S>`, reusable `CtxScratch` (+ lazy `CompressScratch`), `HostCtx`, `HostHandler`, decoded params/query, cookies, `parse_json` |
| `packages/aortix/pipeline.blood` | `CompressionConfig`, RFC 9110 `Accept-Encoding`, AOT + dynamic `gzip`, `Vary` merge, `ETag` weakening, default/security headers |
| `packages/aortix/schema.blood` | JSON Schema Draft 2020-12 DSL, runtime `422` validator (`path`/`query`/`header`/`cookie`/`body`), Unicode code points, dup-key guard, formats |
| `packages/aortix/openapi.blood` | OpenAPI 3.1.0 spec builder, `RouteDoc` helpers, and hardened Scalar API Reference HTML generator |
| `packages/aortix/app.blood` | Two-phase `App<S>`, `AppConfig`, `CorsConfig`, `RouteValidator`, plugins, static dir, AOT OpenAPI/Scalar/gzip, `.on_error`, fast paths |
| `packages/aortix/test_client.blood` | In-memory `TestResponse`, `handle_raw`/`test_*` helpers, and core unit/budget tests |
| `packages/aortix/server.blood` | `AppFactory`, `kqueue`/`std.sys.Poll` event loop, idle sweep, accept backoff, `App.listen`/`listen_mut` (1w) & `serve` (Nw) |
| `examples/cli/main.blood` | Demo & benchmark CLI (`static`, `dynamic`, `demo`, `cap`, `--self-check`) |
| `examples/url_shortener/` | Showcase URL shortener with Web UI, `ETag`/`304`, thread-safe `Shared<Mutex>` clicks, scoped admin auth, `AccessLogger.Stderr` |
| `examples/tasks_api/` | Showcase REST CRUD API (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`) with full contract `422` validation, gzip, security headers, `.on_error`, atomic JSON |
| `verify_aortix.py` | Live socket regression suite (14 suites covering features, chunked, contract `422`, gzip, ETag/304, OpenAPI/Scalar, burst, timeouts, SIGTERM 1w+2w, live `tasks_api` + `url_shortener`) |
| `scripts/check_release_hygiene.sh` | Pre-release hygiene, toolchain pin parity, and README-vs-`bench_results.json` parity gate |
| `scripts/check_hotpath_spills.sh` | Static register-spill gate (`spills=0` on `aortix.App.dispatch_slow` via `blood profile --static`) |
| `scripts/check_pkg_consumer.sh` | External `blood pkg` consumer smoke check (v0.1 + v0.2 public APIs; catches library manifest/host-layer regressions) |
| `bench_aortix.py` | Interleaved benchmark script (`AORTIX_BENCH_DIR`, `--min-static-ratio`, `bench_results.json`) |
| `.github/workflows/ci.yml` | CI workflow enforcing tests, lint, live compliance, and consumer installability |

## Repository Hygiene

- Never commit the compiled `aortix` binary, `.blood/` store cache, `decisions.tsv`, `.DS_Store`, or `__pycache__/`.
- Keep `CLAUDE.md` as a thin pointer to `AGENTS.md` so agent instructions stay single-source.

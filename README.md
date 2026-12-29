# aortix

**Ergonomic, high-speed HTTP/1.1 web framework for [Blood](https://blood-lang.org) (`0.0.26`)** — fluent builder routing, zero-allocation static dispatch, and zero external dependencies.

## Highlights

- **Fluent builder API** — chain `.static_text`, `.static_json`, `.static_dir`, `.get`/`.post`/`.put`/`.patch`/`.delete`/`.options`, `.group`, `.plugin`, `.with_cors`, `.with_gzip`/`.with_compression`, `.with_security_headers`/`.with_default_header`, `.with_openapi`, `.with_schema`, `.doc`, `.before`, `.after`, `.on_error`, and `.on_not_found` on `App<S>`.
- **Zero-allocation static & dynamic hot paths** — two-phase AOT static templates with flat `O(1)` exact-match dispatch (`3.75M req/s` on `pipe16_1w`, `99.9%` of raw `blood-http` at `2.3 MB` RSS) plus zero-allocation reusable `CtxScratch` dynamic routing (`3.21M req/s`) and zero-alloc AOT gzip/OpenAPI/Scalar templates, all enforced in tests with `@budget(max_heap_allocs: 0)`.
- **Full Request Contract Validation + OpenAPI 3.1 + Scalar UI** — build schemas once with `Schema.object()` / `.string()` / `.integer()` / `.number()` / `.boolean()` / `.array()` / `.ref_name()`, get automatic `422 Unprocessable Entity` validation across **`path`, `query`, `header`, `cookie`, and JSON `body`** from one `RouteDoc` source of truth (OpenAPI 3.1 `style: form`/`simple` arrays, JSON `content` object params, scalar HPP duplicate rejection, strict percent/UTF-8 & 64-bit integer checks, Unicode code-point lengths, duplicate-key rejection, strict `email`/`uri`/`uuid` formats), AOT pre-rendered `/openapi.json` (OpenAPI `3.1.0`), and a built-in Scalar API Reference UI on `/docs` (`Scalar.createApiReference`).
- **Hardened HTTP/1.1 engine** — `kqueue`/`std.sys.Poll` non-blocking server with L1-hot per-worker scratch buffers (`~2.3 MB` RSS), RFC 9110/9112 validation (`tchar` bitmask, strict single `Host`, `Content-Length` framing, bounded `Transfer-Encoding: chunked` request decoding with strict RFC 9112 §7.1.1 `chunk-ext`/trailer/bare-LF validation and anti-smuggling guards blocking `TE+CL`/HTTP/1.0/duplicate/unsupported codings, `HEAD` 0-byte body, `405` + `Allow`, sticky `Connection: close`, `431` graceful drain per RFC 9112 §9.6, full pipelined backpressure & `SHUT_WR` drain, idle timeout, Slowloris `header_timeout_sec` -> `408`, `max_connections` cap, accept-error backoff, and graceful `SIGINT`/`SIGTERM` shutdown on both 1-worker and multi-worker modes).
- **AOT + dynamic gzip compression & security headers** — zero-dep `std.compress.gzip` compression honoring RFC 9110 `Accept-Encoding` `q`-values (including `identity` preference & `q=0` opt-out), `Cache-Control: no-transform` & `206`/`Content-Range` guards, multi-`Vary` merging, consistent `200`/`304` weak `ETag` (`W/"..."`), pre-compressing static/OpenAPI/Scalar templates AOT and reusing per-worker `CompressScratch` for dynamic responses; plus override-safe `.with_security_headers()` / `.with_default_header(...)` (including wire `400`/`408`/`413`/`431`/`500` error templates), `.on_error`, and `App.listen_mut` + `App.into_state()`.
- **Batteries-included web DX** — functional `.plugin(...)` composition, scoped `.group(...)` middleware (preserving zero-alloc static routes outside groups and guarding `405`/`404`), built-in CORS (automatic `OPTIONS` preflight + `Vary: Origin`), `.static_dir(...)` with MIME table, `ETag`/`If-None-Match` (`304 Not Modified`), `Fs.resolve` symlink containment, `max_static_file_bytes` cap (`413`), and traversal/percent-decode guards (`403`), URL percent-decoding (`param_decoded`/`query_decoded`), form body parsing (`form`/`form_or`), multi-header reading (`headers_all`), cookie parsing/setting (`cookie`/`with_cookie`), and declarative `AccessLogger` service (`AccessLogger.Stderr` / `AccessLogger.None`).
- **Host I/O without breaking purity** — declarative `file(path, content_type)` responses plus custom `HostHandler` shareable services for `std.sys.Fs` and `std.sys.Clock`.
- **In-memory testing** — test routes, params, query strings, JSON payloads, schema validation, OpenAPI/Scalar output, cookies, CORS, hooks, and mocked host layers inside `blood test` without opening TCP sockets.

## Install

`aortix` is published as a pure library package under `packages/aortix` (separate from the CLI example so `blood pkg` capability checks pass cleanly):

```sh
blood pkg add github:pichxyaponn/aortix@v0.2.0 --path packages/aortix --caps Clock,Fs,Net,Process,Scheduler,Stdio
```

Or inside a Blood workspace (`package.blood`):

```blood
Dep { name: "aortix", caps: [.Fs, .Net, .Clock, .Stdio, .Scheduler, .Process] }
```

## Quick start

```blood
namespace demo

@derive(std.Json)
struct CreateTask {
    pub title: str
}

@derive(std.Json)
struct TaskDto {
    pub id: u64
    pub title: str
}

@derive(std.Json)
struct ErrDto {
    pub status: u16
    pub error: str
}

layer DemoHost: aortix.HostHandler {
    fn handle(tag: u64, _ctx: aortix.HostCtx) -> aortix.Res fails { aortix.HttpError } {
        if tag == 1u64 {
            return aortix.text("host ok")
        }
        fail .NotFound { msg: "unknown host route" }
    }
}

pub fn main() -> u8 {
    provide { std.sys.Host, DemoHost, aortix.AccessLogger.Stderr } {
        let task_body = aortix.Schema.object()
            .prop("title", aortix.Schema.string().min_len(1u64).max_len(200u64))
            .strict()

        let app = aortix.App.new()
            .with_access_log()
            .with_gzip()
            .with_security_headers()
            .with_openapi(aortix.OpenApiConfig {
                title: "Aortix Demo API"
                version: "0.2.0"
                ..aortix.OpenApiConfig {}
            })
            .static_text("/plaintext", "Hello, World!")
            .static_json("/health", r#"{"ok":true}"#)
            .post("/api/v1/tasks/:id") { ctx =>
                let id = ctx.param_u64("id") ?? 0u64
                let .Ok(req) = aortix.parse_json<CreateTask>(ctx.body_str()) else {
                    return aortix.bad_request("invalid json")
                }
                aortix.json(TaskDto { id: id, title: req.title }).with_status(201u16)
            }
            .doc(
                aortix.RouteDoc.new("Create task")
                    .with_path_param("id", "Task ID", aortix.Schema.integer().min_i64(1i64))
                    .with_body(move task_body)
            )
            .host_get("/api/v1/host", 1u64)
            .on_error { _ctx, err =>
                aortix.json(ErrDto { status: err.status_code(), error: err.message() })
                    .with_status(err.status_code())
            }

        try {
            app.listen("127.0.0.1:8080")?
            0u8
        } catch {
            std.sys.IoError { path, .. } => {
                std.sys.Stdio.eprintln("io error: $path")
                1u8
            }
            std.Malformed { .. } => {
                std.sys.Stdio.eprintln("invalid listen address")
                2u8
            }
        }
    }
}
```

## Core API

### Routing, plugins & static files

| Method | Purpose |
|---|---|
| `.static_text(path, body)` / `.static_json(path, body)` | Two-phase AOT pre-rendered `GET` route (zero heap allocs on hot path when no hooks/CORS are attached) |
| `.static_dir(prefix, root_dir)` | Serve a directory with automatic `index.html`, MIME detection, percent-decode, and traversal/`..` blocking (`403`) |
| `.get` / `.post` / `.put` / `.patch` / `.delete` / `.options` | Register dynamic route handler `fn(Ctx<S>) -> Res` |
| `.route(method, path, handler)` | Register handler for an explicit `Method` |
| `.group(prefix) { move g => ... }` | Nest routes under a normalized path prefix |
| `.plugin(setup_fn)` | Compose modular route/middleware groups (`(move App<S>) -> App<S>`) |
| `:param` and `*wildcard` | Dynamic path parameters (`ctx.param`, `param_or`, `param_u64`, `param_decoded`) |

Exact paths match in `O(1)` before dynamic segment patterns. `HEAD` automatically falls back to `GET` with a 0-byte body, and unmatched methods return `405 Method Not Allowed` with an `Allow` header.

### State, configuration, CORS & hooks

- **Typed state:** `App.with_state(move my_state)` exposes `ctx.state` inside every handler (`S: std.Clone + std.Storable` for `App.listen`).
- **Order-independent config:** `.with_config(AppConfig { ... })` can be called before or after registering static routes; `App.compile()` sanitizes `server_name`, floors `max_read_buf >= max_body_bytes + 8192`, and builds all static/error templates once. `AppConfig` configures `server_name`, `backlog`, `max_read_buf` (128 KiB), `max_write_buf` (256 KiB), `max_body_bytes` (64 KiB), `max_static_file_bytes` (16 MiB), `max_connections` (`4096`), `idle_timeout_sec` (`60`), `header_timeout_sec` (`10`, Slowloris guard returning `408`), `shutdown_timeout_sec` (`5`), and `access_log` (`false`, enabled via `.with_access_log()`).
- **CORS, compression & security headers:**
  - `.with_cors(CorsConfig { ... })` automatically answers unmatched `OPTIONS` preflight requests with `204 No Content`, attaches `Access-Control-Allow-Origin` (+ `Vary: Origin` merged cleanly with `Accept-Encoding` when compression is also enabled).
  - `.with_gzip()` / `.with_compression(CompressionConfig { level, min_bytes, .. })` pre-compresses eligible static, `/openapi.json`, and `/docs` templates AOT and reuses a lazy per-worker `CompressScratch` for dynamic responses (honoring `Accept-Encoding` `q=0`, skipping incompressible binary MIME types, and weakening strong `ETag`s to `W/"..."`).
  - `.with_security_headers()` and `.with_default_header(name, value)` bake default headers AOT into static/OpenAPI templates and apply override-safely across dynamic, `404`, and `405` responses.
- **Error & state lifecycle:** `.on_error { ctx, err => ... }` customizes `HostHandler` `HttpError` responses (with `err.status_code()` and `err.message()`); `app.listen_mut(addr)?` paired with `app.into_state()` lets apps reclaim owned state after graceful shutdown.
- **Middleware hooks & access logging:**
  - `.before { mut ctx => ... }` and `.after { ctx, mut res => ... }` are global at the root and **automatically scoped to the group prefix** when registered inside `.group("/prefix") { ... }`. Scoped hooks guard matched routes, `405`, and `404` under their prefix while keeping static routes outside that prefix on the zero-alloc fast path.
  - Access logging uses the declarative `AccessLogger` service (`aortix.AccessLogger.Stderr`, `aortix.AccessLogger.None`, or a custom layer) enabled via `.with_access_log()`.
- **Request & response helpers:**
  - Request: `param`, `param_or`, `param_u64`, `param_decoded`, `query`, `query_or`, `query_u64`, `query_decoded`, `header("lowercase-name")`, `headers_all("lowercase-name")`, `cookie("name")` (scans multi-line `Cookie` headers), `form("key")`, `form_or("key", fallback)`, `body_bytes()` (raw binary safe), `body_len()`, `body_utf8()`, `body_str()`, `elapsed_ns()`, and `parse_json<T>(ctx.body_str())`.
  - Response: `text`, `html`, `json<T>`, `json_raw`, `raw_bytes`, `file`, `file_in`, `no_content` (`204`, omits `Content-Length`), `not_modified` (`304`, omits `Content-Length` & body), `redirect` (returns `400` if `location` contains CRLF/NUL), `status_text`, `bad_request`, `unauthorized`, `forbidden`, `not_found`, `internal_error`. Chain `.with_status`, `.with_header`, `.with_content_type`, `.with_cookie`, or mutate with `.add_header` (RFC `tchar` header names and CRLF/NUL-free values enforced).

### Schema validation, OpenAPI 3.1 & Scalar UI

Define reusable JSON Schema Draft 2020-12 schemas once to drive both runtime `422 Unprocessable Entity` request validation and AOT pre-rendered OpenAPI 3.1.0 documentation (`/openapi.json` + Scalar UI on `/docs`):

```blood
let create_task = aortix.Schema.object()
    .prop("title", aortix.Schema.string().min_len(1u64).max_len(200u64).example("Ship OpenAPI 3.1"))
    .optional("priority", aortix.Schema.integer().min_i64(1i64).max_i64(5i64).example("1"))
    .strict()

let app = aortix.App.new()
    .with_openapi(aortix.OpenApiConfig {
        title: "Tasks API"
        version: "1.0.0"
        ..aortix.OpenApiConfig {}
    })
    .with_api_key_auth("apiKey", "X-Api-Key")
    .with_schema("CreateTask", move create_task)
    .post("/api/v1/tasks") { ctx => aortix.json_raw(ctx.body_str()).with_status(201u16) }
    .doc(
        aortix.RouteDoc.new("Create task")
            .with_tag("tasks")
            .with_security("apiKey")
            .with_body(aortix.Schema.ref_name("CreateTask"))
            .with_response(201u16, "Created", aortix.Schema.ref_name("CreateTask"))
    )
```

- **Runtime validation:** validates `path`, `query`, `header`, `cookie`, and JSON `body` (including decoded `Transfer-Encoding: chunked` bodies) from one `RouteDoc` source of truth (opt out with `.with_params_doc_only()` / `.with_body_doc_only()`), checking Unicode code-point string lengths, duplicate JSON object keys (`422` parser-differential defense), JSON Schema integers, strict `email`/`uri`/`uuid` formats, arrays, `$ref`, and `strict()` unknown-key rejection, while keeping unvalidated routes on the zero-alloc `CtxScratch` fast path.
- **OpenAPI 3.1 & Scalar:** `/openapi.json` and `/docs` are compiled once in `App.compile()` as pre-rendered `StaticTemplate`s (zero runtime serialization overhead, zero impact on user static route caps), with URL scheme allowlisting and inline script escaping on Scalar's `Scalar.createApiReference('#app', ...)` mount.

### Host I/O in handlers

Because Blood `0.0.26` stored function pointers (`fn(Ctx<S>) -> Res`) cannot declare `needs` or `fails`, `aortix` provides two host-I/O patterns:

1. **Declarative file serving** — return `aortix.file("public/index.html", "text/html")` or register `.static_dir("/assets", "public")`. Files are read via `std.sys.Fs`, with absolute paths and `..` segments blocked (`403`).
2. **`HostHandler` shareable service** — register `.host_get` / `.host_post` / `.host_put` / `.host_delete` with a `u64` tag and provide a layer:

```blood
layer MyHost: aortix.HostHandler needs { std.sys.Fs, std.sys.Clock } {
    fn handle(tag: u64, ctx: aortix.HostCtx) -> aortix.Res fails { aortix.HttpError } {
        if tag == 1u64 {
            let now_ns = std.time.wall_ns()
            return aortix.json_raw("{\"unix_ns\":$now_ns}")
        }
        fail .NotFound { msg: "unknown host route" }
    }
}
```

`HttpError` variants (`.BadRequest`, `.Unauthorized`, `.Forbidden`, `.NotFound`, `.Internal`, `.Custom`) map automatically to HTTP status responses. Since `std.sys.Env` and `std.sys.Signals` are non-shareable in Blood `0.0.26`, read environment variables at startup and pass them into `App.with_state(...)`.

### Multi-worker serving

- **1 worker (supports custom `App<S>`):** `app.listen("127.0.0.1:8080")?`
- **N workers (per-worker `kqueue` loop & router, unified `AppConfig.backlog` + accept backoff):** implement `layer MyFactory: aortix.AppFactory` and call `aortix.serve("127.0.0.1:8080", workers)?` inside `provide { std.sys.Host, std.tasks.PoolTasks, MyHost, MyFactory }`.

### In-memory testing

Run full request/response assertions inside `blood test` with `std.sys.MemFs` and `std.sys.Clock.Fixed`:

```blood
provide { std.sys.MemFs, std.sys.Clock.Fixed, aortix.HostHandler.None, aortix.AccessLogger.None } {
    assert app.test_get("/users/42?page=3").status == 200u16
    assert app.test_post("/echo", "ping").status == 200u16
    assert app.test_method("OPTIONS", "/users/42", "").status == 204u16
    assert app.handle_raw("GET /plaintext HTTP/1.1\r\nHost: localhost\r\n\r\n").body == "Hello, World!"
}
```

## Showcase examples

Run either full-featured example directly from the workspace root, then open `/docs` in your browser for interactive Scalar API documentation:

```sh
# 1) URL Shortener (Web UI + ETag/304 + thread-safe clicks + scoped admin auth + OpenAPI/Scalar)
blood run aortix_url_shortener.main -- 127.0.0.1:8080

# 2) Tasks REST CRUD API (GET/POST/PUT/PATCH/DELETE + Schema 422 validation + atomic JSON + Scalar /docs)
blood run aortix_tasks_api.main -- 127.0.0.1:8081 tasks_db.json
```

## Build, run & verify

```sh
# Unit tests (27/27 across aortix + all examples), type check, and linter (0 lint findings)
blood test
blood check && blood lint

# Native optimized build of the workspace CLI example
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix

# Self-check and CLI modes: ./aortix [addr] [workers] [static|dynamic|demo|cap]
./aortix --self-check
./aortix 127.0.0.1:8080 1 demo

# Live HTTP/1.1 compliance, hardening, chunked, full 422 contract, gzip, ETag/304, OpenAPI/Scalar, burst, SIGTERM & showcase examples suite (14 suites)
python3 verify_aortix.py

# Release hygiene, hot-path register spill gate, and external `blood pkg` consumer installability checks
./scripts/check_release_hygiene.sh
./scripts/check_hotpath_spills.sh
./scripts/check_pkg_consumer.sh

# Interleaved 5-round Blood-framework benchmark runner with regression gate (set AORTIX_BENCH_DIR)
python3 bench_aortix.py 5 2 --cooldown 60 --round-cooldown 5 --min-static-ratio 0.93
```

## Measured performance (Blood `0.0.26` frameworks)

Measured on Apple M2 (macOS arm64), **1 worker / 1 core saturated**, **5 interleaved rounds** (2s/run + 1s warmup, 20s scenario cooldown + 5s round cooldown, `thermal_drift.detected: false` — `-0.31%` median drop on `pipe16_1w`, `0.08%` median drop on `oha_ka_1w`, `0/5` affected targets), **0 errors across all 50 runs**, with exact **126-byte HTTP/1.1 response parity** (`200 OK`, RFC 7231 `Date`, `Server`, `Content-Type: text/plain`, `Content-Length: 13`, body `"Hello, World!"`; raw data in [`bench_results.json`](bench_results.json)):

- **Workloads:**
  - `pipe16_1w` — HTTP/1.1 pipelined plaintext (`64` connections, pipeline depth `16`, `2` load-generator threads)
  - `oha_ka_1w` — HTTP/1.1 keep-alive non-pipelined plaintext (`oha`, `64` connections, no compression)

| Blood `0.0.26` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`) | **3,751,940** | **187,613** | **0.283 / 0.594 ms** | **2.3 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **3,213,794** | **186,318** | **0.285 / 0.599 ms** | **2.3 MB** |
| Blood `pkg/http` (`0.0.26`, first-party) | 2,470,523 | 179,844 | 0.296 / 0.652 ms | 2.0 MB |
| `Blust` `v0.4.0` | 1,513,044 | 171,379 | 0.316 / 0.673 ms | 2.0 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,755,064 req/s` (`pipe16_1w`), `188,839 req/s` (`oha_ka_1w`), `0.280 / 0.584 ms` (`p50/p99`), `6.1 MB` RSS.*

Key takeaways (same machine, same compiler `blood 0.0.26`, same interleaved harness):
- **`aortix` static** runs **1.52x** faster than Blood's first-party `pkg/http` and **2.48x** faster than `Blust v0.4.0` on `pipe16_1w` (**+4.3%** / **+9.5%** on `oha_ka_1w`), reaching **99.9%** of our raw TCP baseline at **2.3 MB RSS** (thanks to L1-hot per-worker scratch buffers and bitmask wire parsing).
- **`aortix` dynamic** (`.get` closure with full `O(1)` `ExactSlot` routing and zero-allocation `CtxScratch` reuse) runs **1.30x** faster than `Blood pkg/http` and **2.12x** faster than `Blust v0.4.0` on `pipe16_1w` (**+3.6%** / **+8.7%** on `oha_ka_1w`).

## Workspace structure

| Path | Responsibility |
|---|---|
| `workspace.blood` | Workspace manifest (`packages/*`, `examples/*`, pinned to Blood `0.0.26`) |
| `packages/aortix/package.blood` | Pure library package manifest (`aortix`, no `entry`, explicit `caps`) |
| `packages/aortix/wire.blood` | RFC 9110/9112 bitmask parser, bounded chunked request decoder, URL percent-decode, cookie parser, `DateCache`, `StaticTemplate`, `Allow` |
| `packages/aortix/router.blood` | `O(1)` zero-alloc `ExactSlot` route map plus `:param` / `*wildcard` segment matcher |
| `packages/aortix/response.blood` | `Res`, `HttpError`, MIME table, `resolve_file_body`, response helpers, fast wire encoder |
| `packages/aortix/context.blood` | `Ctx<S>`, reusable `CtxScratch` (+ lazy `CompressScratch`), `HostCtx`, `HostHandler` shareable service, `parse_json` |
| `packages/aortix/pipeline.blood` | `CompressionConfig`, RFC 9110 `Accept-Encoding` parser, AOT + dynamic `gzip`, `Vary` merge, `ETag` weakening, default/security headers |
| `packages/aortix/schema.blood` | JSON Schema Draft 2020-12 DSL, runtime `422` validator (`path`/`query`/`header`/`cookie`/`body`), Unicode code points, dup-key guard, formats |
| `packages/aortix/openapi.blood` | OpenAPI 3.1.0 spec builder, `RouteDoc` helpers, and hardened Scalar API Reference HTML generator |
| `packages/aortix/app.blood` | Two-phase `App<S>`, `AppConfig`, `CorsConfig`, `RouteValidator`, plugins, static dir, AOT OpenAPI/Scalar/gzip, `.on_error`, fast paths |
| `packages/aortix/test_client.blood` | In-memory `TestResponse`, `handle_raw` / `test_*` helpers, and core unit/budget test suite |
| `packages/aortix/server.blood` | `kqueue`/`std.sys.Poll` engine with L1-hot shared scratch buffers, timeouts, graceful `SIGINT`/`SIGTERM` (1w & Nw), `listen_mut` |
| `examples/cli/` | Standalone workspace binary (`aortix_cli`) demonstrating `static`, `dynamic`, `demo`, `cap`, `--self-check` |
| `examples/url_shortener/` | Real-world URL shortener with Web UI, `ETag`/`304`, thread-safe clicks, scoped admin auth, Schema + Scalar `/docs` |
| `examples/tasks_api/` | Full REST CRUD API (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`) with full contract `422` validation, gzip, security headers, `.on_error`, Scalar `/docs` |
| `verify_aortix.py` | End-to-end live TCP compliance, hardening, chunked, contract `422`, gzip, ETag/304, OpenAPI/Scalar, burst, SIGTERM & showcase examples suite (14 suites) |
| `scripts/check_release_hygiene.sh` | Pre-release hygiene, toolchain pin parity, and README-vs-`bench_results.json` parity gate |
| `scripts/check_hotpath_spills.sh` | Static register-spill gate (`spills=0` on arm64, `<=32` on x86_64 for `aortix.App.dispatch_slow`) |
| `scripts/check_pkg_consumer.sh` | External `blood pkg` consumer smoke check (v0.1 + v0.2 public APIs) against `packages/aortix` |
| `bench_aortix.py` | Interleaved Blood-framework benchmark harness with thermal-drift check and `--min-static-ratio` gate (`bench_results.json`) |
| `.github/workflows/ci.yml` | GitHub Actions CI matrix (`macos-15` + `ubuntu-latest`) running tests, lint, live suite, and consumer check |
| `LICENSE` | MIT License |

## Known limitations

- **Multi-worker `AppFactory`** returns `App<()>`; use `App.listen` / `App.listen_mut` for typed `App<S>`, or share cross-worker state through a user-defined `shareable service`.
- **HTTP/1.1 buffered responses:** TLS termination, SSE/chunked response streaming, WebSockets, and HTTP/2 are out of scope for core v0.2 (run behind a TLS/reverse proxy; SSE streaming is planned as a dedicated milestone).

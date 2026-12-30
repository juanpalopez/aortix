# Benchmarks

Head-to-head Blood `0.0.28` and cross-language (Rust & Bun) HTTP/1.1 benchmarks measured in one interleaved 4-scenario run: `/plaintext` (`pipe16_1w` + `oha_ka_1w`), real per-request `/json` serialization (`oha_json_1w`, exact `146B` parity), dynamic `/users/42?lang=en` routing + JSON (`oha_param_1w`, exact `140B` parity), and 10-run cold-start `startup_ms`.

## Results

<!-- BEGIN:BENCH_CHARTS -->
<!-- Rendered as interactive bars on the docs site directly from bench_results.json -->
<!-- END:BENCH_CHARTS -->

### Plaintext: Blood `0.0.28` frameworks

<!-- BEGIN:BENCH_TABLE -->
| Blood `0.0.28` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.5.0`) | **3,737,302** | **189,141** | **0.282 / 0.595 ms** | **2.5 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **3,117,858** | **187,071** | **0.285 / 0.599 ms** | **2.5 MB** |
| Blood `pkg/http` (`0.0.28`, first-party) | 2,536,360 | 182,286 | 0.294 / 0.625 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,659,050 | 173,066 | 0.312 / 0.664 ms | 2.1 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,735,875 req/s` (`pipe16_1w`), `190,981 req/s` (`oha_ka_1w`), `0.279 / 0.570 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.28`) | 126B | **3,737,302** | **189,141** | **0.282 / 0.595 ms** | **2.5 MB** |
| **`aortix` dynamic** (Blood `0.0.28`, 0 allocs) | 126B | **3,117,858** | **187,071** | **0.285 / 0.599 ms** | **2.5 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,686,403 | 170,617 | 0.319 / 0.681 ms | 41.3 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,591,007 | 173,196 | 0.363 / 0.519 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 530,594 | 156,616 | 0.403 / 0.482 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 235,963 | 149,914 | 0.373 / 0.807 ms | 56.7 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 217,618 | 147,623 | 0.382 / 0.824 ms | 52.3 MB |

### JSON & Dynamic `:id` + Query (exact `146B` / `140B` wire parity, real per-request JSON)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.28`) | **186,673** | **0.286 / 0.606 ms** | **182,409** | **0.292 / 0.630 ms** | 14.14 ms |
| Blood `pkg/http` (`0.0.28`, first-party) | 182,440 | 0.295 / 0.627 ms | 177,491 | 0.304 / 0.643 ms | 13.41 ms |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 171,773 | 0.365 / 0.557 ms | 172,192 | 0.366 / 0.512 ms | 44.45 ms |
| `Blust` `v0.6.0` (Blood `0.0.28`) | 171,447 | 0.316 / 0.674 ms | 166,197 | 0.328 / 0.708 ms | **12.37 ms** |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 155,765 | 0.406 / **0.509 ms** | 151,505 | 0.417 / **0.497 ms** | 13.85 ms |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 147,461 | 0.380 / 0.833 ms | 140,020 | 0.405 / 0.926 ms | 34.61 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 147,394 | 0.384 / 0.823 ms | 135,602 | 0.419 / 0.896 ms | 27.41 ms |
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine** | Apple M2 (macOS arm64), 1 worker / 1 CPU core saturated per target |
| **Blood flags** | Blood `0.0.28`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Rust / Bun flags** | Rust `1.101.0` (`RUSTFLAGS="-C target-cpu=native"`, `opt-level=3`, `lto="thin"`, `codegen-units=1`, `serde_json`, 1w); Bun `1.5.0` (`NODE_ENV=production`) |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 45s scenario cooldown, 8s round cooldown), **0 errors across 170 timed runs**, **`thermal_drift.detected: false`** across all 4 scenarios |
| **Workloads** | `pipe16_1w` (64 conns, depth 16), `oha_ka_1w` (`/plaintext`), `oha_json_1w` (`/json`, `{"message":"Hello, World!"}`), `oha_param_1w` (`/users/42?lang=en`, `{"id":42,"lang":"en"}`), `startup_ms` (10 cold spawns to first `200 OK`) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated in CI (`spills=0` on arm64 `macos-15`, `<=32` on x86_64 `ubuntu-latest` via `check_hotpath_spills.sh`).
- **Wire parity & honest tradeoffs:** On `/json` and `/users/42?lang=en`, all 7 dynamic frameworks emit byte-identical `146B` and `140B` responses with real per-request JSON serialization; `aortix` leads throughput and `p50` across all 4 workloads while Rust `axum`/`ntex` hold tighter `p99` tail latency (`0.497–0.557 ms` vs `0.606–0.630 ms`) and `Blust`/`pkg/http`/`axum` start `~0.3–1.8 ms` faster on cold spawn (`12.4–13.9 ms` vs `14.1 ms` because `aortix` pre-compiles AOT templates at startup).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --suite full --cooldown 45 --round-cooldown 8 --min-static-ratio 0.93
```

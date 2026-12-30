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
| **`aortix` static** (`.static_text`, `v0.4.2`) | **3,649,006** | **189,373** | **0.281 / 0.584 ms** | **2.5 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **3,071,698** | **184,966** | **0.286 / 0.611 ms** | **2.5 MB** |
| Blood `pkg/http` (`0.0.28`, first-party) | 2,491,169 | 181,539 | 0.292 / 0.626 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,669,234 | 172,217 | 0.312 / 0.665 ms | 2.1 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,742,968 req/s` (`pipe16_1w`), `190,905 req/s` (`oha_ka_1w`), `0.278 / 0.573 ms` (`p50/p99`), `6.1 MB` RSS.*

### Plaintext: Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS (`pipe16`) |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.28`) | 126B | **3,649,006** | **189,373** | **0.281 / 0.584 ms** | **2.5 MB** |
| **`aortix` dynamic** (Blood `0.0.28`, 0 allocs) | 126B | **3,071,698** | **184,966** | **0.286 / 0.611 ms** | **2.5 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,692,102 | 170,147 | 0.320 / 0.679 ms | 41.2 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,584,902 | 173,905 | 0.362 / 0.515 ms | 7.2 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 533,468 | 156,248 | 0.402 / 0.497 ms | 4.5 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 236,582 | 149,037 | 0.376 / 0.819 ms | 56.8 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 219,878 | 146,771 | 0.384 / 0.820 ms | 52.3 MB |

### JSON & Dynamic `:id` + Query (exact `146B` / `140B` wire parity, real per-request JSON)

| Framework (Runtime) | `oha_json_1w` (`/json`, `146B`) | JSON p50 / p99 | `oha_param_1w` (`/users/42?lang=en`, `140B`) | Param p50 / p99 | Cold Start (`10` runs) |
|---|---:|---|---:|---|---:|
| **`aortix` dynamic** (Blood `0.0.28`) | **185,043** | **0.288 / 0.607 ms** | **181,479** | **0.295 / 0.630 ms** | 14.34 ms |
| Blood `pkg/http` (`0.0.28`, first-party) | 181,365 | 0.296 / 0.630 ms | 177,054 | 0.305 / 0.647 ms | **12.59 ms** |
| `ntex` `4.13.4` (Rust `1.101.0`, `serde_json`) | 173,238 | 0.364 / 0.523 ms | 169,955 | 0.369 / 0.526 ms | 41.98 ms |
| `Blust` `v0.6.0` (Blood `0.0.28`) | 170,911 | 0.316 / 0.680 ms | 167,982 | 0.325 / 0.688 ms | 12.67 ms |
| `axum` `0.8.9` (Rust `1.101.0`, `serde_json`) | 156,678 | 0.404 / **0.481 ms** | 150,057 | 0.417 / **0.518 ms** | 12.73 ms |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 149,089 | 0.376 / 0.806 ms | 140,133 | 0.406 / 0.873 ms | 35.38 ms |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 147,311 | 0.385 / 0.823 ms | 140,639 | 0.407 / 0.869 ms | 27.29 ms |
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
- **Wire parity & honest tradeoffs:** On `/json` and `/users/42?lang=en`, all 7 dynamic frameworks emit byte-identical `146B` and `140B` responses with real per-request JSON serialization; `aortix` leads throughput and `p50` across all 4 workloads while Rust `axum`/`ntex` hold tighter `p99` tail latency (`0.481–0.526 ms` vs `0.607–0.630 ms`) and `pkg/http`/`Blust`/`axum` start `~1.7 ms` faster on cold spawn (`12.6–12.7 ms` vs `14.3 ms` because `aortix` pre-compiles AOT templates at startup).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --suite full --cooldown 45 --round-cooldown 8 --min-static-ratio 0.93
```

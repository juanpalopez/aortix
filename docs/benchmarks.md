# Benchmarks

Head-to-head Blood `0.0.27` and cross-language (Rust & Bun) HTTP/1.1 benchmarks measured in one interleaved 10-target run (`200 OK`, RFC 7231 `Date`, `Server`, `Content-Type: text/plain`, `Content-Length: 13`, `"Hello, World!"`).

## Results

<!-- BEGIN:BENCH_CHARTS -->
<!-- Rendered as interactive bars on the docs site directly from bench_results.json -->
<!-- END:BENCH_CHARTS -->

### Blood `0.0.27` frameworks

<!-- BEGIN:BENCH_TABLE -->
| Blood `0.0.27` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.4.0`) | **3,760,427** | **186,785** | **0.283 / 0.593 ms** | **2.5 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **3,055,797** | **186,706** | **0.283 / 0.594 ms** | **2.5 MB** |
| Blood `pkg/http` (`0.0.27`, first-party) | 2,526,673 | 181,024 | 0.294 / 0.623 ms | 2.0 MB |
| `Blust` `v0.6.0` | 1,658,553 | 171,643 | 0.314 / 0.674 ms | 2.1 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,751,673 req/s` (`pipe16_1w`), `188,818 req/s` (`oha_ka_1w`), `0.281 / 0.574 ms` (`p50/p99`), `6.1 MB` RSS.*

### Cross-language frameworks (Rust & Bun, 1 worker)

| Framework (Runtime) | Wire | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS |
|---|---:|---:|---:|---|---:|
| **`aortix` static** (Blood `0.0.27`) | 126B | **3,760,427** | **186,785** | **0.283 / 0.593 ms** | **2.5 MB** |
| **`aortix` dynamic** (Blood `0.0.27`, 0 allocs) | 126B | **3,055,797** | **186,706** | **0.283 / 0.594 ms** | **2.5 MB** |
| `Elysia` `1.4.34` static (Bun `1.5.0`) | 152B | 1,702,282 | 168,553 | 0.322 / 0.693 ms | 41.2 MB |
| `ntex` `4.13.4` (Rust `1.101.0`, `tokio`, 1w) | 126B | 1,566,211 | 171,567 | 0.368 / 0.510 ms | 6.4 MB |
| `axum` `0.8.9` (Rust `1.101.0`, `tokio`, 1w) | 126B | 522,928 | 155,792 | 0.405 / 0.495 ms | 4.4 MB |
| `Elysia` `1.4.34` dynamic (Bun `1.5.0`) | 126B | 239,690 | 149,899 | 0.373 / 0.809 ms | 56.6 MB |
| `Hono` `5.0.6` (Bun `1.5.0`, `Bun.serve`) | 141B | 217,152 | 145,146 | 0.387 / 0.841 ms | 51.2 MB |
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine** | Apple M2 (macOS arm64), 1 worker / 1 CPU core saturated per target |
| **Blood flags** | Blood `0.0.27`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Rust / Bun flags** | Rust `1.101.0` (`RUSTFLAGS="-C target-cpu=native"`, `opt-level=3`, `lto="thin"`, `codegen-units=1`, 1w); Bun `1.5.0` (`NODE_ENV=production`) |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 60s scenario cooldown, 12s round cooldown), **0 errors across 100 runs**, **0/10 thermal drift** |
| **Workloads** | `pipe16_1w` (64 conns, depth 16) and `oha_ka_1w` (64 conns keep-alive, no compression) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated in CI (`spills=0` on arm64 `macos-15`, `<=32` on x86_64 `ubuntu-latest` via `check_hotpath_spills.sh`).
- **Wire parity & honest tradeoffs:** Blood targets, Rust `ntex`/`axum`, and `Elysia` dynamic emit exact `126B` responses (`Elysia` static adds Bun's `etag` header = `152B`; `Hono` `c.text()` adds `; charset=UTF-8` = `141B`). Non-pipelined `oha_ka_1w` is bound by loopback syscall/RTT cost: `aortix` leads on throughput and `p50` (`0.283 ms`), while Rust `axum`/`ntex` hold tighter `p99` (`0.495–0.510 ms` vs `0.593 ms`).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --cooldown 60 --round-cooldown 12 --min-static-ratio 0.93
```

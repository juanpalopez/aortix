# Benchmarks

Head-to-head Blood `0.0.26` framework benchmarks with **126-byte exact HTTP/1.1 parity** (`200 OK`, RFC 7231 `Date`, `Server`, `Content-Type`, `Content-Length`, `"Hello, World!"`).

## Results

<!-- BEGIN:BENCH_CHARTS -->
<!-- Rendered as interactive bars on the docs site directly from bench_results.json -->
<!-- END:BENCH_CHARTS -->

<!-- BEGIN:BENCH_TABLE -->
| Blood `0.0.26` Framework | `pipe16_1w` median (req/s) | `oha_ka_1w` median (req/s) | `oha` p50 / p99 | RSS |
|---|---:|---:|---|---:|
| **`aortix` static** (`.static_text`, `v0.4.0`) | **3,808,108** | **187,056** | **0.285 / 0.606 ms** | **2.5 MB** |
| **`aortix` dynamic** (`.get` closure, 0 allocs) | **3,009,069** | **186,193** | **0.285 / 0.605 ms** | **2.5 MB** |
| Blood `pkg/http` (`0.0.26`, first-party) | 2,530,866 | 180,811 | 0.295 / 0.628 ms | 2.0 MB |
| `Blust` `v0.4.0` | 1,512,571 | 170,637 | 0.317 / 0.674 ms | 2.0 MB |

*Reference ceiling — raw hardcoded Blood TCP loop (`blood-http`, no router): `3,731,947 req/s` (`pipe16_1w`), `188,460 req/s` (`oha_ka_1w`), `0.282 / 0.578 ms` (`p50/p99`), `6.1 MB` RSS.*
<!-- END:BENCH_TABLE -->

## Test setup

| Setting | Value |
|---|---|
| **Machine & flags** | Apple M2 (arm64), Blood `0.0.26`, `--opt 3 --lto thin`, `BLOOD_CPU=native` |
| **Interleaving** | 5 rounds × 2s (+1s warmup, 60s scenario cooldown, 8s round cooldown), **0 errors**, **0 thermal drift** |
| **Workloads** | `pipe16_1w` (64 conns, depth 16) and `oha_ka_1w` (64 conns keep-alive, no compression) |
| **Raw data** | [`bench_results.json`](https://github.com/pichxyaponn/aortix/blob/main/bench_results.json) (SHA-256 source-hash checked in CI) |

## Why it stays fast

- **AOT templates:** Pre-rendered once in `App.compile()` with an in-place 29-byte `Date` stamp.
- **Zero-alloc dynamic path:** Reusable `CtxScratch` enforced by `@budget(max_heap_allocs: 0)`.
- **Zero arm64 spills:** `aortix.App.dispatch_slow` gated at `spills=0` in CI (`check_hotpath_spills.sh`).

## Reproduce

```sh
BLOOD_CPU=native blood build aortix_cli.main --opt 3 --lto thin -o aortix
./scripts/check_hotpath_spills.sh
python3 bench_aortix.py 5 2 --cooldown 60 --round-cooldown 8 --min-static-ratio 0.93
```

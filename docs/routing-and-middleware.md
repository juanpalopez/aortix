# Routing & Middleware

Routes compile once in `App.compile()`. Static and unhooked exact dynamic routes run with **0 heap allocations**.

## Route types

| Method | Path behavior | Best for |
|---|---|---|
| `.static_text` / `.static_json` | Pre-rendered AOT template (`0` allocs) | Health checks, fixed payloads |
| `.get` `.post` `.put` `.patch` `.delete` `.options` | `O(1)` exact map or `:param` / `*wildcard` | Dynamic JSON & HTML |
| `.route(method, path, fn)` | Explicit `Method` enum | Custom HTTP verbs |
| `.static_dir(prefix, root)` | `std.sys.Fs` + MIME + `ETag`/`304` + symlink guard | Static assets |

Exact routes always match before dynamic patterns. `HEAD` auto-falls back to `GET`, and unmatched verbs return `405` + `Allow`.

## Reading requests & building responses

```blood
app.get("/users/:id") { ctx =>
    let .Some(id) = ctx.param_u64("id") else {
        return aortix.bad_request("invalid id")
    }
    let page = ctx.query_u64("page") ?? 1u64
    let sid = ctx.cookie("sid") ?? "guest"
    aortix.text("id=$id page=$page sid=$sid").with_header("X-Page", "$page")
}
```

| Category | Helpers |
|---|---|
| **Params & query** | `param`, `param_or`, `param_u64`, `param_decoded`, `query`, `query_u64`, `query_decoded`, `query_all_decoded` |
| **Headers & cookies** | `header("lower")`, `headers_all("lower")`, `cookie("k")`, `cookies_all("k")`, `bearer_token()`, `basic_auth()`, `client_ip(hops)`, `request_id()`, `form("k")` |
| **Body & timing** | `body_bytes()`, `body_len()`, `body_utf8()`, `body_str()`, `multipart(cfg)`, `elapsed_ns()`, `parse_json<T>(...)` |
| **Responses** | `text`, `html`, `json<T>`, `json_raw`, `raw_bytes`, `file`, `no_content`, `not_modified`, `redirect`, `too_many_requests` |
| **Modifiers** | `.with_status`, `.with_header`, `.with_content_type`, `.with_cookie`, `.with_set_cookie(Cookie)`, `.add_header` |

## Scoped groups & plugins

Hooks inside `.group(...)` only run under that prefix (including `:param` and `*` segments) and guard `404`/`405` there too.

```blood
priv fn admin_plugin(move app: aortix.App<()>) -> aortix.App<()> {
    app.group("/orgs/:org/admin") { move g =>
        g.before { mut ctx =>
            if ctx.header("x-api-key") is .Some(k) {
                if k == "secret" {
                    ctx.set_local("role", "admin")
                    return .Next
                }
            }
            .Respond { res: aortix.unauthorized("missing api key") }
        }
        .after { _ctx, mut res => res.add_header("X-Scope", "admin") }
        .get("/members") { ctx =>
            aortix.text("org=${ctx.param_or("org", "")} role=${ctx.local("role") ?? "none"}")
        }
    }
}
```

- Compose modules with `.plugin(admin_plugin)`.
- Static routes outside a group stay on the zero-alloc fast path.

## State, CORS, gzip & security headers

```blood
struct AppState { pub env: str }

let app = aortix.App.with_state(AppState { env: "prod" })
    .with_config(aortix.AppConfig { max_body_bytes: 65536u64, ..aortix.AppConfig {} })
    .with_cors(aortix.CorsConfig { allow_origin: "https://app.example.com", ..aortix.CorsConfig {} })
    .with_gzip()
    .with_security_headers()
    .get("/env") { ctx => aortix.text(ctx.state.env) }
```

- **CORS:** Auto-answers `OPTIONS` preflight (`204`) and merges `Vary: Origin`.
- **Gzip:** Pre-compresses static/OpenAPI/Scalar AOT, skips binary MIME, `206` ranges & SSE, honors `Accept-Encoding` `q`-values.
- **Rate limiting:** `.with_rate_limit(RateLimitConfig { ... })` runs globally or scoped inside `.group(...)` (shared across workers in `serve`), emitting `RateLimit-*` and `429` + `Retry-After`.
- **Request ID & cookies:** `.with_request_id(RequestIdConfig {})` echoes validated or generated hex IDs; `Cookie.new(...).secure().http_only()` enforces RFC 6265bis `__Host-`/`__Secure-`/`Partitioned` rules.
- **Reclaim state:** Use `app.listen_mut(addr)?` then `let st = app.into_state()`.

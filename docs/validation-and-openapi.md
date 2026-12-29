# Validation & OpenAPI 3.1

Declare `.doc(RouteDoc.new(...)...)` once to get **automatic `422` validation**, **AOT `/openapi.json` (3.1.0)**, and **Scalar UI on `/docs`**.

## Schema DSL

```blood
let create_task = aortix.Schema.object()
    .prop("title", aortix.Schema.string().min_len(1u64).max_len(200u64).example("Ship v0.3"))
    .optional("priority", aortix.Schema.integer().min_i64(1i64).max_i64(5i64))
    .optional("email", aortix.Schema.string().format("email").nullable())
    .optional("tags", aortix.Schema.array(aortix.Schema.string()).max_items(10u64))
    .strict()
```

| Builder | Constraints |
|---|---|
| `Schema.string()` | `.min_len`, `.max_len` (Unicode code points), `.format("email" \| "uri" \| "uuid")`, `.enum_values` |
| `Schema.integer()` | `.min_i64`, `.max_i64` (exact 64-bit JSON int; rejects `-0` and overflow) |
| `Schema.number()` | `.min_f64`, `.max_f64` (finite numbers only) |
| `Schema.array(item)` | `.min_items`, `.max_items` |
| `Schema.object()` | `.prop`, `.optional`, `.strict()` (reject unknown fields) |
| `Schema.ref_name("Name")` | Resolves `.with_schema("Name", ...)` (including `.nullable()`) |

## Attach `RouteDoc`

```blood
let app = aortix.App.new()
    .with_openapi(aortix.OpenApiConfig { title: "Tasks API", version: "1.0.0", ..aortix.OpenApiConfig {} })
    .with_api_key_auth("apiKey", "X-Api-Key")
    .with_schema("CreateTask", move create_task)
    .post("/api/v1/tasks/:org") { ctx =>
        aortix.json_raw(ctx.body_str()).with_status(201u16)
    }
    .doc(
        aortix.RouteDoc.new("Create task")
            .with_tag("tasks")
            .with_security("apiKey")
            .with_path_param("org", "Org slug", aortix.Schema.string().min_len(2u64))
            .with_query_param("mode", "Mode", false, aortix.Schema.string().enum_values(["fast", "safe"]))
            .with_header_param("X-Trace-Id", "Trace UUID", true, aortix.Schema.string().format("uuid"))
            .with_body(aortix.Schema.ref_name("CreateTask"))
            .with_response(201u16, "Created", aortix.Schema.ref_name("CreateTask"))
    )
```

## Built-in validation guards

- **All 5 surfaces:** Validates `path`, `query`, `header`, `cookie`, and JSON `body` (including chunked bodies).
- **Deep duplicate keys (`O(n log n)`):** Rejects duplicate JSON keys at every depth, including `Schema.any()`.
- **Bounded `422`:** Stops on `max_items` overflow and caps errors at 64 issues + 1 truncation note.
- **Strict params:** Blocks duplicate scalar params (HPP), bad `%XX` encoding, and non-UTF-8 `obs-text`.
- **Opt-out:** `.with_params_doc_only()`, `.with_body_doc_only()`, or `.hide_doc()`.

## OpenAPI 3.1 & Scalar `/docs`

- Compiled once AOT in `App.compile()` as zero-alloc `StaticTemplate`s (with AOT gzip when enabled).
- Auth helpers: `.with_api_key_auth(name, header)` and `.with_bearer_auth(name, format)`.
- Document SSE endpoints with `.with_response_sse(200u16, "Event stream")` and file uploads with `.with_multipart_body(schema)` (parsed lazily via `ctx.multipart(cfg)`).

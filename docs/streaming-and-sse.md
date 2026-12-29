# Streaming & Native SSE

Native **RFC 9112 chunked streaming** and **WHATWG HTML §9.2.6 SSE** powered by a lock-safe, HashDoS-immune `SseHub`.

## Chunked responses & pull generators

```blood
// Pre-chunked
app.get("/export.ndjson") { _ =>
    aortix.chunked("application/x-ndjson")
        .with_chunk("{\"id\":1}\n")
        .with_chunk("{\"id\":2}\n")
}

// Lazy pull generator (emits on write readiness)
app.get("/stream/tokens/:n") { ctx =>
    let n = ctx.param_u64("n") ?? 10u64
    aortix.sse_stream_with(n, "tok") { mut sc, mut out =>
        if sc.step >= sc.tag { return false }
        aortix.write_sse_event(mut out, aortix.SseEvent.named("token", "${sc.seed}-${sc.step}").with_id("${sc.step + 1u64}"))
        sc.step += 1u64
        sc.step < sc.tag
    }
}
```

- **Chunk cap:** `65,536` non-empty chunks by default (`.with_max_chunks(n)`, `0u64` = unlimited). Capped/interrupted streams close without `0\r\n\r\n` so clients detect truncation.
- **Fallback:** HTTP/1.1 keeps alive; HTTP/1.0 sends raw body + `Connection: close`; `HEAD`/`204`/`304` send 0-byte body.

## Live SSE pub/sub (`SseHub`)

```blood
let hub = aortix.SseHub.default()
defer hub.release()

let app = aortix.App.new()
    .get("/rooms/:room/events") { ctx =>
        let room = ctx.param_decoded("room") ?? "lobby"
        aortix.sse_subscribe(room)
            .with_last_event_id(ctx.header("last-event-id") ?? "")
            .with_retry_ms(2000u64)
            .with_sse_event(aortix.SseEvent.named("connected", room))
    }
    .doc(aortix.RouteDoc.new("Room SSE").with_response_sse(200u16, "Live SSE"))
    .post("/rooms/:room/events") { ctx =>
        let room = ctx.param_decoded("room") ?? "lobby"
        aortix.text("queued").with_status(202u16)
            .with_sse_publish(room, aortix.SseEvent.named("message", ctx.body_str()))
    }

app.listen_with_hub("127.0.0.1:8080", hub)?
```

- **Multi-topic:** `aortix.sse_subscribe_many(["alerts", "news"])` replays across topics in chronological order.
- **Background `fork` tasks:** Share via `let h = hub.share(); defer h.release(); let _ = h.publish("room", ev)`.

> **Linux `signalfd` note:** If `main()` spawns `scope { fork { ... } }` before `listen_with_hub`, call `std.sys.Signals.open([.Int, .Term])` **before** `fork` so worker threads inherit masked signals.

## Guarantees & limits

| Guarantee | Behavior |
|---|---|
| **Headers** | Auto-sets `text/event-stream`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`; skips gzip |
| **WHATWG safety** | Multi-line `data:` splitting, CR/LF sanitization, drops `id` containing `\0` |
| **Capacity (`SseConfig`)** | Bounds topics, subscribers, replay ring, and `max_event_wire_bytes` (128 KiB); subscribe overflow returns `503` |
| **Publish** | Fire-and-forget (`.with_sse_publish` keeps route status); validate size in handler if you want `413` |
| **Lifecycle** | `: keepalive\n\n` heartbeats, slow-consumer eviction + buffer compaction, clean `0\r\n\r\n` on `SIGTERM` |

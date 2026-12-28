#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REV="$(git -C "$REPO_ROOT" rev-parse HEAD)"
TMP_DIR="$(mktemp -d)"

cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT

mkdir -p "$TMP_DIR/consumer"

cat > "$TMP_DIR/consumer/package.blood" <<EOF
Package {
    name: "aortix_consumer_smoke"
    entry: "aortix_consumer_smoke.main"
    toolchain: "0.0.26"
    deps: [
        Dep {
            name: "aortix"
            source: .Git { url: "file://$REPO_ROOT", rev: "$REV", path: "packages/aortix" }
            caps: [.Fs, .Net, .Clock, .Stdio, .Scheduler, .Process]
        }
    ]
}
EOF

cat > "$TMP_DIR/consumer/main.blood" <<'EOF'
namespace aortix_consumer_smoke

@derive(std.Json)
struct PingResp {
    pub ok: bool
    pub size: u64
}

pub fn main() -> u8 {
    provide { std.sys.Host, aortix.HostHandler.None, aortix.AccessLogger.None } {
        let _ = aortix.App.new().static_text("/plaintext", "Hello, World!")
    }
    0u8
}

test "external aortix package consumer smoke" {
    provide { std.sys.MemFs, std.sys.Clock.Fixed, aortix.HostHandler.None, aortix.AccessLogger.None } {
        let app = aortix.App.new()
            .static_text("/plaintext", "Hello, World!")
            .with_config(aortix.AppConfig { server_name: "Consumer", ..aortix.AppConfig {} })
            .with_cors(aortix.CorsConfig { allow_origin: "https://example.com", ..aortix.CorsConfig {} })
            .post("/ping") { ctx =>
                aortix.json(PingResp { ok: true, size: ctx.body_len() })
            }

        let r1 = app.test_get("/plaintext")
        assert r1.status == 200u16 && r1.body == "Hello, World!"
        assert r1.raw.contains("Server: Consumer\r\n")
        assert r1.raw.contains("Vary: Origin\r\n")

        let r2 = app.test_post("/ping", "hello")
        assert r2.status == 200u16 && r2.body == r#"{"ok":true,"size":5}"#
    }
}
EOF

echo "Checking external blood pkg consumer against $REPO_ROOT @ $REV ..."
(
    cd "$TMP_DIR/consumer"
    blood pkg lock
    blood check
    blood test
)
echo "PASS: external blood pkg consumer check succeeded"

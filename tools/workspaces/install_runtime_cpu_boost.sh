#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
target=/opt/tieract-workspaces
backup="$target/backups/$(date -u +%Y%m%dT%H%M%SZ)-runtime-cpu-boost"

if [[ ${EUID} -ne 0 ]]; then
  printf 'Run this installer with sudo.\n' >&2
  exit 1
fi

for name in runtime_service.py resource_ledger.py; do
  /usr/bin/python3 - "$root/tools/workspaces/$name" <<'PY'
import pathlib
import sys
compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], "exec")
PY
done

install -d -o root -g root -m 0755 "$backup"
for name in runtime_service.py resource_ledger.py; do
  cp -a -- "$target/$name" "$backup/$name"
  install -o root -g root -m 0644 "$root/tools/workspaces/$name" "$target/$name.pending"
  mv -f -- "$target/$name.pending" "$target/$name"
  cmp -- "$root/tools/workspaces/$name" "$target/$name"
done

systemctl restart tieract-workspace-runtime.service
systemctl is-active --quiet tieract-workspace-runtime.service

BACKUP="$backup" /usr/bin/python3 - <<'PY'
import json
import socket
import time

path = "/run/tieract-workspaces/runtime.sock"
deadline = time.monotonic() + 20
while True:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(10)
            client.connect(path)
            client.sendall(b'{"op":"probe"}\n')
            data = b""
            while not data.endswith(b"\n"):
                data += client.recv(65536)
        result = json.loads(data)
        if result.get("ok") is not True:
            raise RuntimeError(result.get("detail") or "runtime probe failed")
        native = result["result"].get("native_resources") or {}
        if native.get("heavy_cpus") is None:
            raise RuntimeError("restarted service did not report heavy_cpus")
        print(json.dumps({
            "service": "active",
            "heavy_cpus": native.get("heavy_cpus"),
            "granted": native.get("granted"),
            "waiting": native.get("waiting"),
            "backup": __import__("os").environ["BACKUP"],
        }, ensure_ascii=False))
        break
    except (OSError, ValueError, KeyError, RuntimeError):
        if time.monotonic() >= deadline:
            raise
        time.sleep(0.25)
PY

printf 'Updated root runtime service; backup: %s\n' "$backup"

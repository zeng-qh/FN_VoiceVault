#!/bin/bash
# 本地预览（不依赖 fnOS 设备）：模拟统一网关路径 /app/voicevault
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export VAULT_DATA_DIR="${VAULT_DATA_DIR:-$ROOT/.local-data}"
export VAULT_HOST_APP=0
export SOCKET_PATH=""
export GATEWAY_PREFIX="/app/voicevault"
export VAULT_PORT="${VAULT_PORT:-8080}"
export VAULT_BIND="${VAULT_BIND:-127.0.0.1}"
echo "VoiceVault 本地预览：http://${VAULT_BIND}:${VAULT_PORT}/app/voicevault/"
echo "数据目录：${VAULT_DATA_DIR}"
exec python3 -u "$ROOT/package/app/server/server.py"

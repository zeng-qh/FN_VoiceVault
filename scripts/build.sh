#!/bin/bash
# 构建 fnOS 应用包（.fpk）
# 正式上架前请使用已签名的 fnpack 去掉 --nosign
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if ! command -v fnpack >/dev/null 2>&1; then
  echo "未找到 fnpack，请从 https://developer.fnnas.com/docs/cli/fnpack/ 下载安装。" >&2
  exit 1
fi
mkdir -p "$ROOT/dist"
# 清理 Python 字节码，避免打进应用包
find "$ROOT/package" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
cd "$ROOT/package"
fnpack build --nosign "$@"
if ls ./*.fpk >/dev/null 2>&1; then
  mv ./*.fpk "$ROOT/dist/"
  echo "已生成：$(ls -lh "$ROOT/dist"/*.fpk)"
fi

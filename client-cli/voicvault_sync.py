#!/usr/bin/env python3
"""VoiceVault 命令行上传器（可选）。

通过 fnOS 统一网关调用飞牛录音应用接口，支持 --cookie 透传已登录会话，
把手机/电脑上的录音目录增量同步到应用授权目录。
仅用 Python 标准库，Termux / PC / 树莓派均可直接运行。

示例：
  python3 voicvault_sync.py --server https://nas.example.com \\
      --cookie 'sid=xxx' --dir /sdcard/MIUI/sound_recorder --once
  python3 voicvault_sync.py --server https://nas.example.com \\
      --cookie 'sid=xxx' --dir /sdcard/Recordings --daemon --interval 900
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

AUDIO_EXTS = {
    ".m4a", ".mp3", ".wav", ".amr", ".aac", ".ogg", ".oga",
    ".flac", ".opus", ".webm", ".3gp", ".mp4", ".wma", ".aiff",
}
CHUNK_SIZE = 512 * 1024


class Client:
    def __init__(self, server: str, cookie: str = "", prefix: str = "/app/voicevault"):
        self.base = server.rstrip("/") + prefix + "/api"
        self.cookie = cookie

    def call(self, method: str, path: str, body=None, raw: bytes | None = None, timeout: int = 60):
        data = raw
        headers = {}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}") from exc

    def health(self):
        return self.call("GET", "/health")

    def upload(self, path: str, root: str, device: str, retries: int = 3):
        st = os.stat(path)
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        init = self.call("POST", "/upload/init", {
            "relPath": rel, "device": device, "size": st.st_size,
            "mtime": int(st.st_mtime), "chunkSize": CHUNK_SIZE,
        })
        uid = init["uploadId"]
        received = set(init.get("received") or [])
        chunk_size = init["chunkSize"]
        total = init["totalChunks"]
        for i in range(total):
            if i in received:
                continue
            with open(path, "rb") as f:
                f.seek(i * chunk_size)
                part = f.read(chunk_size)
            for attempt in range(retries):
                try:
                    self.call("PUT", f"/upload/chunk/{uid}/{i}", raw=part)
                    break
                except Exception:
                    if attempt == retries - 1:
                        raise
                    time.sleep(2 ** attempt)
        return self.call("POST", f"/upload/complete/{uid}", {}, timeout=300)


def iter_audio(root: str):
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in sorted(filenames):
            if not name.startswith(".") and os.path.splitext(name)[1].lower() in AUDIO_EXTS:
                yield os.path.join(dirpath, name)


def main():
    ap = argparse.ArgumentParser(description="VoiceVault 录音增量上传器")
    ap.add_argument("--server", required=True, help="fnOS 访问地址，如 https://nas.local:5666")
    ap.add_argument("--cookie", default="", help="已登录 fnOS 的 Cookie（统一网关鉴权必需）")
    ap.add_argument("--dir", required=True, help="本地录音目录")
    ap.add_argument("--device", default="CLI", help="设备标识，写入备注")
    ap.add_argument("--once", action="store_true", help="只同步一轮")
    ap.add_argument("--daemon", action="store_true", help="守护模式")
    ap.add_argument("--interval", type=int, default=900, help="守护模式间隔秒数，默认 900")
    args = ap.parse_args()

    if not os.path.isdir(args.dir):
        print(f"目录不存在：{args.dir}", file=sys.stderr)
        return 1
    client = Client(args.server, args.cookie)

    while True:
        try:
            health = client.health()
            if not health.get("ok"):
                raise RuntimeError("服务健康检查失败")
            count = 0
            for path in iter_audio(args.dir):
                try:
                    res = client.upload(path, args.dir, args.device)
                    tag = "⚡秒传" if res.get("dedup") else "✓ 已同步"
                    print(f"{tag} {os.path.relpath(path, args.dir)}", flush=True)
                    count += 1
                except Exception as exc:
                    print(f"✕ {path}: {exc}", file=sys.stderr, flush=True)
            print(f"本轮完成，处理 {count} 个文件", flush=True)
        except Exception as exc:
            print(f"服务暂不可用：{exc}，等待重试…", file=sys.stderr, flush=True)

        if args.once or not args.daemon:
            break
        time.sleep(max(60, args.interval))
    return 0


if __name__ == "__main__":
    sys.exit(main())

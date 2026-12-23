#!/usr/bin/env python3
"""本地端到端冒烟测试（无需 fnOS 设备）。

运行：python3 tests/test_api.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "package", "app", "server"))
TMP = tempfile.mkdtemp(prefix="voicevault-test-")
os.environ["VAULT_HOST_APP"] = "0"
os.environ["VAULT_DATA_DIR"] = TMP
os.environ["SOCKET_PATH"] = ""
os.environ["GATEWAY_PREFIX"] = "/app/voicevault"

sys.path.insert(0, ROOT)
import server  # noqa: E402


def request(method: str, path: str, body=None, headers=None):
    url = f"http://127.0.0.1:{PORT}/app/voicevault{path}"
    data = None
    hdr = dict(headers or {})
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdr.setdefault("Content-Type", "application/json")
        else:
            data = body
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if "application/json" in ctype else raw), resp.headers
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw), exc.headers
        except ValueError:
            return exc.code, raw, exc.headers


def assert_eq(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")
    print(f"  OK  {label}")


def main():
    global PORT
    server.cfg.ensure_dirs()
    server.store.init_db()
    httpd = server.ThreadingTcpServer(("127.0.0.1", 0), server.RequestHandler)
    PORT = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    print(f"VoiceVault test server on 127.0.0.1:{PORT}, data={TMP}")
    try:
        status, data, _ = request("GET", "/api/health")
        assert_eq(status, 200, "health status")
        assert_eq(data["ok"], True, "health ok")
        assert_eq(data["version"], server.cfg.VERSION, "health version")

        status, data, _ = request("GET", "/")
        assert_eq(status, 200, "index.html")
        assert b"VoiceVault" in data, "index contains app name"

        status, data, _ = request("GET", "/vendor/trim-app.js")
        assert_eq(status, 200, "trim-app.js static")
        assert b"TrimApp" in data, "trim-app.js exports TrimApp"

        status, data, _ = request("GET", "/api/context", headers={"X-Trim-Userid": "1000"})
        assert_eq(status, 200, "context")
        assert_eq(data["user"]["uid"], 1000, "gateway uid")

        status, data, _ = request("GET", "/api/access", headers={"X-Trim-Userid": "1000"})
        assert_eq(status, 200, "access")
        assert len(data["roots"]) >= 1, "has default root"

        # 分片上传测试：3 片，每片 16KB
        audio = (b"FAKE-AUDIO-HDR" + os.urandom(16 * 1024 * 2 + 123))
        chunk_size = 16 * 1024
        status, init, _ = request("POST", "/api/upload/init", {
            "relPath": "MIUI/sound_recorder/20261104_100000.m4a",
            "device": "Xiaomi", "size": len(audio), "mtime": 1700000000,
            "chunkSize": chunk_size,
        }, {"X-Trim-Userid": "1000"})
        assert_eq(status, 200, "upload init")
        assert_eq(init["totalChunks"], (len(audio) + chunk_size - 1) // chunk_size, "totalChunks")
        uid = init["uploadId"]
        for i in range(init["totalChunks"]):
            part = audio[i * chunk_size:(i + 1) * chunk_size]
            status, res, _ = request("PUT", f"/api/upload/chunk/{uid}/{i}", part)
            assert_eq(status, 200, f"chunk {i}")
        status, done, _ = request("POST", f"/api/upload/complete/{uid}", {})
        assert_eq(status, 200, "upload complete")
        assert_eq(done["dedup"], False, "first upload not dedup")
        rid = done["recording"]["id"]

        # 秒传探测（重新上传相同内容）
        status, init2, _ = request("POST", "/api/upload/init", {
            "relPath": "copy.m4a", "device": "PC", "size": len(audio),
            "mtime": 1700000001, "chunkSize": chunk_size,
        })
        assert_eq(status, 200, "upload init 2")
        uid2 = init2["uploadId"]
        for i in range(init2["totalChunks"]):
            request("PUT", f"/api/upload/chunk/{uid2}/{i}", audio[i * chunk_size:(i + 1) * chunk_size])
        status, done2, _ = request("POST", f"/api/upload/complete/{uid2}", {})
        assert_eq(status, 200, "dedup upload complete")
        assert_eq(done2["dedup"], True, "sha256 dedup works")

        status, data, _ = request("GET", "/api/recordings")
        assert_eq(status, 200, "recordings list")
        assert_eq(data["total"], 1, "dedup keeps single record")

        status, part, headers = request("GET", f"/api/recordings/{rid}/file", headers={"Range": "bytes=0-13"})
        assert_eq(status, 206, "range status")
        assert_eq(part, b"FAKE-AUDIO-HDR", "range bytes")

        status, data, _ = request("PATCH", f"/api/recordings/{rid}", {"title": "会议记录", "notes": "张三 13800138000"})
        assert_eq(status, 200, "patch meta")
        assert_eq(data["recording"]["title"], "会议记录", "title saved")

        status, data, _ = request("GET", "/api/stats")
        assert_eq(status, 200, "stats")
        assert_eq(data["count"], 1, "stats count")
        assert_eq(data["totalBytes"], len(audio), "stats bytes")

        status, data, _ = request("GET", "/api/months")
        assert_eq(status, 200, "months")
        assert len(data["months"]) == 1, "one month"

        status, data, _ = request("GET", "/api/settings")
        assert_eq(status, 200, "get settings")
        status, data, _ = request("PUT", "/api/settings", {"pageSize": 30})
        assert_eq(data["settings"]["pageSize"], 30, "save settings")

        status, data, _ = request("DELETE", f"/api/recordings/{rid}")
        assert_eq(status, 200, "delete recording")
        status, data, _ = request("GET", "/api/recordings")
        assert_eq(data["total"], 0, "list empty after delete")
        print("\nALL TESTS PASSED")
    finally:
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()

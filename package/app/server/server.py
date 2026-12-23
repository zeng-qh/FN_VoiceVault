#!/usr/bin/env python3
"""飞牛录音 VoiceVault —— fnOS 原生应用服务端。

同时支持：
- fnOS 统一网关 Unix Socket（SOCKET_PATH + GATEWAY_PREFIX）
- 本地开发 TCP 端口（VAULT_PORT）

只依赖 Python 3 标准库，零第三方包，适配 fnOS 的 python312 运行时。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import mimetypes
import os
import re
import socket
import socketserver
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler
from typing import Any

import config as cfg
import store
from fnos_api import TrimApiClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("voicevault")

API = TrimApiClient()
STATE_LOCK = threading.Lock()

MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".amr": "audio/amr",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".opus": "audio/opus",
    ".webm": "audio/webm",
    ".3gp": "audio/3gpp",
    ".mp4": "audio/mp4",
    ".zip": "application/zip",
    ".txt": "text/plain; charset=utf-8",
}

STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/callback.html": "callback.html",
    "/app.js": "app.js",
    "/style.css": "style.css",
    "/manifest.json": "manifest.json",
    "/ui-icon.svg": "ui-icon.svg",
    "/vendor/trim-app.js": "vendor/trim-app.js",
    "/vendor/trim-app.d.ts": "vendor/trim-app.d.ts",
}


class ThreadingUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


class ThreadingTcpServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


# --------------------------------------------------------------------------- #
# 业务辅助
# --------------------------------------------------------------------------- #

def user_context(headers) -> dict:
    """身份只来自统一网关转发的可信 Header，绝不信任客户端提交的用户 ID。"""
    raw_uid = headers.get("X-Trim-Userid") or headers.get("x-trim-userid")
    try:
        uid = int(str(raw_uid).strip()) if raw_uid else 1000
    except ValueError:
        uid = 1000
    return {
        "uid": uid,
        "username": headers.get("X-Trim-Username") or headers.get("x-trim-username") or "local",
        "isAdmin": str(headers.get("X-Trim-Isadmin") or headers.get("x-trim-isadmin") or "false").lower() == "true",
        "gateway": bool(raw_uid),
    }


def default_root() -> dict:
    path = os.path.join(cfg.DATA_DIR, "recordings")
    os.makedirs(path, exist_ok=True)
    return {"path": path, "semantic": "录音保险箱（应用共享）", "origin": "shared_data"}


def accessible_roots(user: dict) -> list[dict]:
    """汇总默认共享目录、管理员共享授权、当前用户个人授权。"""
    roots: dict[str, dict] = {default_root()["path"]: default_root()}
    if API.available:
        shared = API.get_shared_folders()
        personal = API.get_user_folders(user["uid"])
        vol_paths = []
        for p in shared + personal:
            norm = cfg.normalize_volume_path(p)
            if norm and norm not in roots:
                roots[norm] = {"path": norm, "origin": "shared_access" if p in shared else "user_access"}
                vol_paths.append(norm)
        if vol_paths:
            semantic = API.convert_path(vol_paths, "zh-CN")
            acls = API.check_user_acl(user["uid"], vol_paths)
            for p in vol_paths:
                roots[p]["semantic"] = semantic.get(p, p)
                roots[p]["acl"] = acls.get(p, {"readable": False, "writable": False, "deletable": False})
    for r in roots.values():
        r.setdefault("semantic", r["path"])
        r.setdefault("origin", "shared_data")
        r.setdefault("acl", {"readable": True, "writable": True, "deletable": True})
        r["writable"] = bool(r["acl"].get("writable"))
    return list(roots.values())


def acl_lookup(user: dict):
    def lookup(paths: list[str]) -> dict[str, dict]:
        if not API.available:
            # 本地开发模式：只处理非 /vol 路径
            return {p: {"readable": True, "writable": True, "deletable": True} for p in paths if not cfg.is_volume_path(p)}
        return API.check_user_acl(user["uid"], paths)
    return lookup


def enrich_records(records: list[dict], user: dict, roots: list[dict]) -> list[dict]:
    root_map = {r["path"]: r for r in roots}
    vol_paths = [r["path"] for r in records if cfg.is_volume_path(r["path"])]
    semantic = API.convert_path(vol_paths, "zh-CN") if API.available and vol_paths else {}
    acls = API.check_user_acl(user["uid"], vol_paths) if API.available and vol_paths else {}
    out = []
    for rec in records:
        item = dict(rec)
        root = root_map.get(rec["root"], {})
        item["origin"] = root.get("origin", "shared_data")
        sem = semantic.get(rec["path"]) or root.get("semantic") or rec["path"]
        item["semanticPath"] = sem if sem != rec["path"] else os.path.join(root.get("semantic", ""), rec["name"])
        if cfg.is_volume_path(rec["path"]):
            perm = acls.get(rec["path"], {"readable": False, "writable": False, "deletable": False})
        else:
            perm = {"readable": True, "writable": True, "deletable": True}
        item["acl"] = perm
        item["canPlay"] = bool(perm["readable"])
        item["canEdit"] = bool(perm["writable"])
        item["canDelete"] = bool(perm["deletable"])
        item.pop("transcript", None)
        out.append(item)
    return out


def load_all_recordings(user: dict) -> tuple[list[dict], list[str], list[dict]]:
    roots = accessible_roots(user)
    records, warnings = store.scan_roots(
        [{"path": r["path"], "origin": r["origin"]} for r in roots],
        acl_lookup=acl_lookup(user),
    )
    return enrich_records(records, user, roots), warnings, roots


def classify(name: str, notes: str = "") -> str:
    text = f"{name} {notes}"
    if re.search(r"微信|wechat|weixin", text, re.I):
        return "微信录音"
    if re.search(r"1[3-9]\d{9}", text):
        return "电话号码"
    return "未分类"


def safe_upload_rel(rel_path: str) -> tuple[str, str] | None:
    """校验上传文件相对路径，返回 (安全文件名, 原始展示路径)。"""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None
    if "\x00" in rel_path or "%" in rel_path or "\\" in rel_path:
        return None
    rel = urllib.parse.unquote(rel_path)  # 统一解码一次后再校验
    if ".." in rel.split("/") or rel.startswith("/"):
        return None
    base = os.path.basename(rel)
    if not base or base in (".", "..") or cfg.audio_ext(base) not in cfg.AUDIO_EXTS:
        return None
    clean = re.sub(r"[^\w\-.() ]+", "_", base, flags=re.UNICODE).strip()
    if not clean or clean.startswith("."):
        return None
    return clean[:160], rel


def pick_dest_root(user: dict, roots: list[dict], wanted: str = "") -> dict | None:
    writable = [r for r in roots if r.get("writable")]
    if wanted:
        for r in writable:
            if r["path"] == wanted:
                return r
    # 优先写入当前用户的个人授权目录
    for r in writable:
        if r["origin"] == "user_access":
            return r
    for r in writable:
        if r["origin"] == "shared_access":
            return r
    for r in writable:
        if r["origin"] == "shared_data":
            return r
    return None


# --------------------------------------------------------------------------- #
# 可选本地 ASR（复用 FN_RecordManager 的 asr 边车协议）
# --------------------------------------------------------------------------- #

def build_multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "----VoiceVaultBoundary" + hashlib.sha1(os.urandom(16)).hexdigest()
    parts = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
    )
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), boundary


def run_asr(rec_id: str) -> None:
    settings = cfg.load_settings()
    endpoint = str(settings.get("asrEndpoint") or "http://localhost:8000").rstrip("/")
    model = str(settings.get("asrModel") or "tiny")
    diarize = "true" if settings.get("asrDiarize") else "false"
    rec = store.get_record(rec_id)
    if not rec:
        return
    store.update_transcript(rec_id, "running")
    try:
        with open(rec["path"], "rb") as f:
            content = f.read()
        body, boundary = build_multipart(
            {"model": model, "diarize": diarize}, "file", rec["name"], content
        )
        req = urllib.request.Request(
            f"{endpoint}/transcribe",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1800) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        store.update_transcript(rec_id, "done", json.dumps(result, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        log.warning("ASR failed for %s: %s", rec_id, exc)
        store.update_transcript(rec_id, "error", "", str(exc)[:300])


def asr_available() -> bool:
    endpoint = str(cfg.load_settings().get("asrEndpoint") or "http://localhost:8000").rstrip("/")
    try:
        with urllib.request.urlopen(f"{endpoint}/health", timeout=2) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# HTTP Handler
# --------------------------------------------------------------------------- #

class RequestHandler(BaseHTTPRequestHandler):
    server_version = "VoiceVault/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None, head_only: bool = False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _json(self, obj: Any, status: int = 200, head_only: bool = False):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", head_only=head_only)

    def _error(self, status: int, msg: str):
        self._json({"ok": False, "error": msg}, status)

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length < 0 or length > 32 * 1024 * 1024:
            return b""
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> dict:
        raw = self._read_body()
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        except ValueError:
            return {}

    def _dispatch(self, method: str, head_only: bool = False):
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            prefix = cfg.GATEWAY_PREFIX.rstrip("/")
            if path.startswith(prefix + "/"):
                sub = path[len(prefix):]
            elif path == prefix:
                sub = "/"
            else:
                sub = path
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if sub.startswith("/api/"):
                self._handle_api(method, sub, query, head_only)
            else:
                self._serve_static(sub, head_only)
        except Exception as exc:  # noqa: BLE001
            log.exception("Unhandled request error")
            self._error(500, f"服务内部错误：{exc}")

    def do_GET(self): self._dispatch("GET")
    def do_HEAD(self): self._dispatch("GET", head_only=True)
    def do_POST(self): self._dispatch("POST")
    def do_PUT(self): self._dispatch("PUT")
    def do_PATCH(self): self._dispatch("PATCH")
    def do_DELETE(self): self._dispatch("DELETE")

    def _serve_static(self, sub: str, head_only: bool = False):
        name = STATIC_FILES.get(sub)
        if not name:
            self._error(404, "页面不存在")
            return
        full = os.path.join(cfg.WWW_DIR, name)
        if not os.path.isfile(full) or not cfg.is_within(full, cfg.WWW_DIR):
            self._error(404, "页面不存在")
            return
        with open(full, "rb") as f:
            data = f.read()
        ctype = MIME_MAP.get(os.path.splitext(name)[1], "application/octet-stream")
        self._send(200, data, ctype, head_only=head_only)

    # ---------------------------- API 路由 ---------------------------- #

    def _handle_api(self, method: str, sub: str, query: dict, head_only: bool = False):
        user = user_context(self.headers)
        parts = [p for p in sub.strip("/").split("/") if p]
        # parts: ['api', ...]
        seg = parts[1:] if parts and parts[0] == "api" else parts

        if seg == ["health"] and method == "GET":
            self._json({
                "ok": True, "app": cfg.APP_NAME, "version": cfg.VERSION,
                "hostApp": cfg.HOST_APP, "apiAvailable": API.available,
                "dataDir": cfg.DATA_DIR, "timestamp": int(time.time()),
            }, head_only=head_only)
            return

        if seg == ["context"] and method == "GET":
            platform = API.get_platform_config()
            self._json({
                "user": user,
                "apiAvailable": API.available,
                "apiError": platform.error if not platform.ok else "",
                "platform": platform.data if platform.ok else {
                    "theme": "light", "language": os.environ.get("TRIM_SYS_LANGUAGE", "zh-CN"),
                    "systemVersion": os.environ.get("TRIM_SYS_VERSION", ""),
                },
            }, head_only=head_only)
            return

        if seg == ["access"] and method == "GET":
            self._json({"roots": accessible_roots(user), "apiAvailable": API.available}, head_only=head_only)
            return

        if seg == ["access", "revoke"] and method == "POST":
            body = self._read_json()
            origin, path = body.get("origin"), body.get("path")
            norm = cfg.normalize_volume_path(path or "")
            if not norm or origin not in ("shared_access", "user_access"):
                self._error(400, "无效授权目录")
                return
            if origin == "shared_access" and not user["isAdmin"]:
                self._error(403, "仅管理员可移除应用共享授权目录")
                return
            res = API.del_shared_folder(norm) if origin == "shared_access" else API.del_user_folder(user["uid"], norm)
            self._json({"ok": bool(res.ok), "error": "" if res.ok else res.error}, 200 if res.ok else 400)
            return

        if seg == ["recordings"] and method == "GET":
            records, warnings, _ = load_all_recordings(user)
            q = (query.get("q") or [""])[0].strip()
            month = (query.get("month") or [""])[0]
            category = (query.get("category") or [""])[0]
            if q:
                ql = q.lower()
                records = [r for r in records if any(ql in str(r.get(k, "")).lower() for k in ("name", "title", "notes", "category", "semanticPath"))]
            if month:
                records = [r for r in records if time.strftime("%Y-%m", time.localtime(r["mtime"])) == month]
            if category:
                records = [r for r in records if r.get("category") == category]
            try:
                page = max(1, int((query.get("page") or ["1"])[0]))
                page_size = max(1, min(200, int((query.get("pageSize") or [cfg.load_settings()["pageSize"]])[0])))
            except ValueError:
                page, page_size = 1, 20
            total = len(records)
            start = (page - 1) * page_size
            self._json({"items": records[start:start + page_size], "total": total, "page": page, "pageSize": page_size, "warnings": warnings}, head_only=head_only)
            return

        if seg == ["stats"] and method == "GET":
            records, _, _ = load_all_recordings(user)
            self._json({
                "count": len(records),
                "transcribed": sum(1 for r in records if r.get("transcript_status") == "done"),
                "totalDuration": round(sum(r.get("duration") or 0 for r in records), 1),
                "totalBytes": sum(r.get("size") or 0 for r in records),
            }, head_only=head_only)
            return

        if seg == ["months"] and method == "GET":
            records, _, _ = load_all_recordings(user)
            months = sorted({time.strftime("%Y-%m", time.localtime(r["mtime"])) for r in records}, reverse=True)
            self._json({"months": months}, head_only=head_only)
            return

        if seg == ["contacts"] and method == "GET":
            records, _, _ = load_all_recordings(user)
            counts: dict[str, int] = {}
            for r in records:
                cat = r.get("category") or classify(r.get("name", ""), r.get("notes", ""))
                counts[cat] = counts.get(cat, 0) + 1
            self._json({"contacts": [{"name": k, "count": v} for k, v in sorted(counts.items(), key=lambda x: -x[1])]}, head_only=head_only)
            return

        if seg and seg[0] == "recordings" and len(seg) >= 2:
            self._recording_endpoint(method, seg[1:], query, user, head_only)
            return

        if seg and seg[0] == "upload":
            self._upload_endpoint(method, seg[1:], user)
            return

        if seg == ["settings"] and method == "GET":
            self._json({"settings": cfg.load_settings()})
            return
        if seg == ["settings"] and method == "PUT":
            self._json({"settings": cfg.save_settings(self._read_json())})
            return

        self._error(404, "接口不存在")

    # --------------------- 单条录音接口 --------------------- #

    def _recording_endpoint(self, method: str, seg: list[str], query: dict, user: dict, head_only: bool = False):
        rec_id = seg[0]
        rec = store.get_record(rec_id)
        if not rec:
            self._error(404, "录音不存在")
            return
        roots = accessible_roots(user)
        perm = self._permission_for(rec["path"], user, roots)
        action = seg[1] if len(seg) > 1 else ""

        if not action and method == "GET":
            if not perm["readable"]:
                self._error(403, "当前用户无权访问此录音")
                return
            item = dict(rec)
            sem = API.convert_path([rec["path"]], "zh-CN").get(rec["path"], rec["path"]) if API.available else ""
            item["semanticPath"] = sem or os.path.join(next((r["semantic"] for r in roots if r["path"] == rec["root"]), ""), rec["name"])
            item["acl"] = perm
            item["canEdit"] = perm["writable"]
            item["canDelete"] = perm["deletable"]
            item.pop("transcript", None)
            self._json(item, head_only=head_only)
            return

        if not action and method == "PATCH":
            if not perm["writable"]:
                self._error(403, "当前用户无权修改此录音")
                return
            body = self._read_json()
            patch = {}
            for k in ("title", "notes", "category"):
                if k in body and isinstance(body[k], str):
                    patch[k] = body[k][:2000]
            if "duration" in body:
                try:
                    patch["duration"] = max(0.0, float(body["duration"]))
                except (TypeError, ValueError):
                    pass
            self._json({"ok": True, "recording": store.update_meta(rec_id, patch)})
            return

        if not action and method == "DELETE":
            if not perm["deletable"]:
                self._error(403, "当前用户无权删除此录音")
                return
            real = cfg.safe_real_path(rec["path"], rec["root"])
            if real and os.path.isfile(real):
                try:
                    os.remove(real)
                except OSError as exc:
                    self._error(500, f"删除文件失败：{exc}")
                    return
            store.delete_record(rec_id)
            self._json({"ok": True})
            return

        if action == "file" and method == "GET":
            if not perm["readable"]:
                self._error(403, "当前用户无权播放此录音")
                return
            real = cfg.safe_real_path(rec["path"], rec["root"])
            if not real or not os.path.isfile(real):
                self._error(404, "录音文件已丢失")
                return
            self._serve_file_range(real, rec["name"], head_only)
            return

        if action == "transcript" and method == "GET":
            if not perm["readable"]:
                self._error(403, "无权读取文字稿")
                return
            if rec.get("transcript_status") != "done" or not rec.get("transcript"):
                self._json({"status": rec.get("transcript_status", "none"), "error": rec.get("transcript_error", "")}, 404)
                return
            tr = json.loads(rec["transcript"])
            self._json({"status": "done", "transcript": tr})
            return

        if action == "transcribe" and method == "POST":
            if not perm["readable"]:
                self._error(403, "无权转写此录音")
                return
            if not cfg.load_settings()["asrEnabled"]:
                self._error(400, "请先在设置中启用语音转文字，并部署 ASR 边车")
                return
            store.update_transcript(rec_id, "pending")
            threading.Thread(target=run_asr, args=(rec_id,), daemon=True).start()
            self._json({"ok": True, "status": "pending"})
            return

        if action == "transcript" and len(seg) > 2 and seg[2] == "export" and method == "GET":
            if not perm["readable"] or rec.get("transcript_status") != "done":
                self._error(404, "文字稿尚未就绪")
                return
            tr = json.loads(rec["transcript"] or "{}")
            fmt = (query.get("format") or ["txt"])[0]
            text = format_transcript(tr, fmt)
            self._send(200, text.encode("utf-8"), "text/plain; charset=utf-8", {
                "Content-Disposition": f'attachment; filename*=UTF-8\'\'{urllib.parse.quote(rec["name"] + "." + fmt)}'
            })
            return

        self._error(404, "接口不存在")

    def _permission_for(self, path: str, user: dict, roots: list[dict]) -> dict:
        if cfg.is_volume_path(path):
            return API.check_user_acl(user["uid"], [path]).get(
                path, {"readable": False, "writable": False, "deletable": False}
            )
        return {"readable": True, "writable": True, "deletable": True}

    def _serve_file_range(self, full: str, name: str, head_only: bool = False):
        size = os.path.getsize(full)
        ctype = MIME_MAP.get(cfg.audio_ext(name), "application/octet-stream")
        rng = self.headers.get("Range") or self.headers.get("range")
        start, end = 0, size - 1
        status = 200
        if rng:
            match = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if match:
                s, e = match.group(1), match.group(2)
                if s:
                    start = int(s)
                    end = int(e) if e else size - 1
                elif e:
                    start = max(0, size - int(e))
                start = max(0, min(start, size - 1))
                end = max(start, min(end, size - 1))
                status = 206
        extra = {
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Disposition": f"inline; filename*=UTF-8\'\'{urllib.parse.quote(name)}",
        }
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if head_only:
            return
        with open(full, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    # --------------------- 分片上传接口 --------------------- #

    def _upload_endpoint(self, method: str, seg: list[str], user: dict):
        if seg == ["init"] and method == "POST":
            body = self._read_json()
            rel_path = body.get("relPath", "")
            safe = safe_upload_rel(rel_path)
            if not safe:
                self._error(400, "仅支持常见音频文件，且文件名不能包含路径穿越")
                return
            clean_name, display_rel = safe
            try:
                size = int(body.get("size") or 0)
                chunk_size = int(body.get("chunkSize") or 512 * 1024)
                mtime = float(body.get("mtime") or 0)
            except (TypeError, ValueError):
                self._error(400, "上传参数不合法")
                return
            if size <= 0 or size > cfg.MAX_UPLOAD_BYTES:
                self._error(400, "文件大小超出限制（最大 2GB）")
                return
            chunk_size = max(16 * 1024, min(4 * 1024 * 1024, chunk_size))
            total_chunks = (size + chunk_size - 1) // chunk_size

            roots = accessible_roots(user)
            warnings: list[str] = []
            dest = pick_dest_root(user, roots, str(body.get("destRoot") or ""))
            if not dest:
                self._error(403, "没有可写目录，请先在应用中授权一个录音目录")
                return

            fingerprint = hashlib.sha256(
                f"{user['uid']}|{display_rel}|{size}|{mtime}".encode("utf-8")
            ).hexdigest()
            session_id = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:32]
            existing = store.get_session(session_id)
            received = sorted(set(existing["received"])) if existing else []
            store.save_session({
                "id": session_id, "rel_path": display_rel,
                "device": str(body.get("device") or "网页上传")[:100],
                "size": size, "mtime": mtime, "chunk_size": chunk_size,
                "total_chunks": total_chunks, "received": received,
                "fingerprint": fingerprint, "dest_root": dest["path"],
                "created_at": time.time(),
            })
            sem = API.convert_path([dest["path"]], "zh-CN").get(dest["path"], dest["semantic"]) if API.available else dest["semantic"]
            self._json({
                "ok": True, "uploadId": session_id, "chunkSize": chunk_size,
                "totalChunks": total_chunks, "received": received,
                "destRoot": dest["path"], "semanticDest": sem,
                "fileName": clean_name, "relPath": display_rel,
                "warnings": warnings,
            })
            return

        if len(seg) >= 3 and seg[0] == "chunk" and method == "PUT":
            session_id = seg[1]
            try:
                index = int(seg[2])
            except ValueError:
                self._error(400, "分片序号不合法")
                return
            session = store.get_session(session_id)
            if not session or index < 0 or index >= session["total_chunks"]:
                self._error(404, "上传会话不存在或分片序号越界")
                return
            data = self._read_body()
            if len(data) > session["chunk_size"] + 1024:
                self._error(413, "分片大小超出限制")
                return
            chunk_dir = os.path.join(cfg.CHUNKS_DIR, session_id)
            os.makedirs(chunk_dir, exist_ok=True)
            tmp = os.path.join(chunk_dir, f"{index}.part.tmp")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, os.path.join(chunk_dir, f"{index}.part"))
            received = set(session["received"]) | {index}
            session["received"] = sorted(received)
            store.save_session(session)
            self._json({"ok": True, "index": index, "received": session["received"]})
            return

        if len(seg) == 2 and seg[0] == "complete" and method == "POST":
            session_id = seg[1]
            session = store.get_session(session_id)
            if not session:
                self._error(404, "上传会话不存在或已过期")
                return
            chunk_dir = os.path.join(cfg.CHUNKS_DIR, session_id)
            missing = [i for i in range(session["total_chunks"]) if not os.path.isfile(os.path.join(chunk_dir, f"{i}.part"))]
            if missing:
                self._json({"ok": False, "missing": missing}, 400)
                return

            roots = accessible_roots(user)
            dest = pick_dest_root(user, roots, session["dest_root"])
            if not dest:
                self._error(403, "目标目录已无写入权限")
                return
            now = time.localtime()
            sub_dir = os.path.join(dest["path"], "录音保险箱", f"{now.tm_year:04d}", f"{now.tm_mon:02d}")
            os.makedirs(sub_dir, exist_ok=True)
            stem, ext = os.path.splitext(session["rel_path"])
            fname = f"{time.strftime('%Y%m%d_%H%M%S', now)}_{os.path.basename(stem)}{ext}"
            fname = re.sub(r"[^\w\-.() ]+", "_", fname, flags=re.UNICODE)[:180]
            final_path = os.path.join(sub_dir, fname)
            if os.path.exists(final_path):
                final_path = os.path.join(sub_dir, f"{stem}_{session['id'][:6]}{ext}")
                final_path = re.sub(r"[^\w\-.() /]+", "_", final_path, flags=re.UNICODE)
            if not cfg.is_within(final_path, dest["path"]):
                self._error(400, "目标路径越界")
                return

            sha = hashlib.sha256()
            tmp_final = final_path + ".uploading"
            with open(tmp_final, "wb") as out:
                for i in range(session["total_chunks"]):
                    with open(os.path.join(chunk_dir, f"{i}.part"), "rb") as part:
                        while True:
                            buf = part.read(65536)
                            if not buf:
                                break
                            sha.update(buf)
                            out.write(buf)
            digest = sha.hexdigest()

            dup = store.get_by_sha(digest)
            if dup:
                os.remove(tmp_final)
                store.delete_session(session_id)
                self._json({"ok": True, "dedup": True, "recording": dup})
                return

            os.replace(tmp_final, final_path)
            st = os.stat(final_path)
            rec = store.save_recording({
                "path": final_path, "root": dest["path"], "name": os.path.basename(final_path),
                "title": os.path.splitext(session["rel_path"])[0],
                "notes": f"来源：{session.get('device') or session['rel_path']}",
                "category": classify(session["rel_path"]),
                "size": st.st_size, "mtime": st.st_mtime, "sha256": digest,
                "transcript_status": "pending" if cfg.load_settings().get("autoTranscribe") and cfg.load_settings().get("asrEnabled") else "none",
            })
            store.delete_session(session_id)
            if rec["transcript_status"] == "pending":
                threading.Thread(target=run_asr, args=(rec["id"],), daemon=True).start()
            self._json({"ok": True, "dedup": False, "recording": rec})
            return

        self._error(404, "接口不存在")


def format_transcript(tr: dict, fmt: str) -> str:
    segments = tr.get("segments") or []
    if fmt == "srt":
        lines = []
        for i, seg in enumerate(segments, 1):
            start = format_ts(float(seg.get("start", 0)), ",")
            end = format_ts(float(seg.get("end", 0)), ",")
            lines.append(f"{i}\n{start} --> {end}\n{seg.get('text', '').strip()}\n")
        return "\n".join(lines)
    lines = []
    for seg in segments:
        lines.append(f"[{format_ts(float(seg.get('start', 0)), '.')}] {seg.get('text', '').strip()}")
    return "\n".join(lines) or tr.get("text", "")


def format_ts(seconds: float, sep: str) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def main() -> None:
    cfg.ensure_dirs()
    store.init_db()
    if cfg.SOCKET_PATH:
        if os.path.exists(cfg.SOCKET_PATH):
            os.unlink(cfg.SOCKET_PATH)
        server = ThreadingUnixServer(cfg.SOCKET_PATH, RequestHandler)
        os.chmod(cfg.SOCKET_PATH, 0o666)
        log.info("VoiceVault %s listening on unix:%s (prefix=%s)", cfg.VERSION, cfg.SOCKET_PATH, cfg.GATEWAY_PREFIX)
    else:
        server = ThreadingTcpServer((cfg.BIND, cfg.PORT), RequestHandler)
        log.info("VoiceVault %s listening on http://%s:%d (prefix=%s)", cfg.VERSION, cfg.BIND, cfg.PORT, cfg.GATEWAY_PREFIX)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if cfg.SOCKET_PATH and os.path.exists(cfg.SOCKET_PATH):
            os.unlink(cfg.SOCKET_PATH)


if __name__ == "__main__":
    main()

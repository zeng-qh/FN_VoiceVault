"""飞牛 fnOS 开放 API 后端客户端。

统一通过 Unix Socket /var/run/trim_open_gateway_apiscope.socket 调用
POST /api/v1/trimapp，使用系统注入的 TRIM_API_TOKEN 鉴权。
token 只从当前进程环境变量读取，绝不持久化或返回给前端。
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from config import APP_NAME, HOST_APP, TRIM_API_SOCKET, TRIM_API_TOKEN


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 5.0):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


@dataclass
class ApiResult:
    ok: bool = False
    code: int | None = None
    msg: str = ""
    data: Any = None
    http_status: int | None = None
    error: str = ""
    unavailable: bool = False


ERROR_HINTS = {
    200001: "参数不合法，请检查请求字段。",
    200003: "API Scope 不足，请检查 config/resource 的 api-scope 声明。",
    200004: "认证失败，TRIM_API_TOKEN 无效或已过期。",
    200005: "接口不存在，请确认 fnOS 版本不低于 1.2.0401。",
    200006: "fnOS 内部错误，请稍后重试。",
    1000000: "系统服务异常，请刷新状态后重试。",
    1000001: "登录或认证失败，请重新登录 fnOS。",
    1000002: "管理员权限或 API Scope 不足。",
    1000030: "请求不合法或当前路径不支持该操作。",
    1000300: "未找到已安装应用。",
    1000701: "路径不存在，请重新选择授权目录。",
    1003103: "应用权限校验失败，建议重新安装应用。",
    1003201: "管理员已关闭普通用户授权能力。",
}


class TrimApiClient:
    def __init__(
        self,
        app_name: str = APP_NAME,
        socket_path: str = TRIM_API_SOCKET,
        token: str | None = None,
        enabled: bool | None = None,
    ):
        self.app_name = app_name
        self.socket_path = socket_path
        self.token = TRIM_API_TOKEN if token is None else token
        self.enabled = HOST_APP if enabled is None else enabled
        self._req_seq = 0
        self._lock = threading.Lock()
        self._path_cache: dict[tuple[str, str], tuple[float, str]] = {}
        self._cache_lock = threading.Lock()

    @property
    def available(self) -> bool:
        return bool(self.enabled and self.token and os.path.exists(self.socket_path))

    def call(self, req: str, data: dict | None = None, timeout: float = 5.0) -> ApiResult:
        if not self.enabled:
            return ApiResult(unavailable=True, error="不在 fnOS 宿主环境中")
        if not self.token:
            return ApiResult(unavailable=True, error="缺少 TRIM_API_TOKEN")
        if not os.path.exists(self.socket_path):
            return ApiResult(unavailable=True, error="开放 API Socket 不存在")

        with self._lock:
            self._req_seq += 1
            req_id = f"vv-{int(time.time() * 1000)}-{self._req_seq}"

        payload = {
            "reqId": req_id,
            "req": req,
            "appName": self.app_name,
            "data": data or {},
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn = UnixHTTPConnection(self.socket_path, timeout=timeout)
        try:
            conn.request(
                "POST",
                "/api/v1/trimapp",
                body=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.token}",
                    "Content-Length": str(len(body)),
                },
            )
            resp = conn.getresponse()
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException) as exc:
            return ApiResult(unavailable=True, error=f"开放 API 连接失败：{exc}")
        finally:
            conn.close()

        try:
            obj = json.loads(raw) if raw else {}
        except ValueError:
            return ApiResult(http_status=status, error=f"开放 API 返回非 JSON：{raw[:200]}")

        code = obj.get("code")
        msg = obj.get("msg") or ""
        if status != 200 or code != 0:
            hint = ERROR_HINTS.get(code, "")
            return ApiResult(
                ok=False,
                code=code,
                msg=msg,
                data=obj.get("data"),
                http_status=status,
                error=" ".join(x for x in (msg, hint) if x) or f"HTTP {status}",
            )
        return ApiResult(ok=True, code=0, msg=msg, data=obj.get("data"), http_status=status)

    # ---------- 平台配置 ----------
    def get_platform_config(self) -> ApiResult:
        return self.call("trim.system.getPlatformConfig")

    # ---------- 应用共享授权 ----------
    def get_shared_folders(self) -> list[str]:
        res = self.call("trim.file.getSharedAccessibleFolders")
        if not res.ok:
            return []
        paths = (res.data or {}).get("paths") or []
        return [p for p in paths if isinstance(p, str)]

    def del_shared_folder(self, path: str) -> ApiResult:
        return self.call("trim.file.delSharedAccessibleFolder", {"path": path})

    # ---------- 用户个人授权 ----------
    def get_user_folders(self, uid: int) -> list[str]:
        res = self.call("trim.file.getUserAccessibleFolders", {"uid": int(uid)})
        if not res.ok:
            return []
        paths = (res.data or {}).get("paths") or []
        return [p for p in paths if isinstance(p, str)]

    def del_user_folder(self, uid: int, path: str) -> ApiResult:
        return self.call("trim.file.delUserAccessibleFolder", {"uid": int(uid), "path": path})

    # ---------- 文件权限检查 ----------
    def check_user_acl(self, uid: int, paths: list[str]) -> dict[str, dict]:
        if not paths:
            return {}
        result = {p: {"readable": False, "writable": False, "deletable": False} for p in paths}
        # 分批，避免单次请求体过大
        for i in range(0, len(paths), 100):
            batch = paths[i:i + 100]
            res = self.call(
                "trim.file.checkUserACL",
                {"uid": int(uid), "path": batch[0] if len(batch) == 1 else batch},
                timeout=8.0,
            )
            if not res.ok:
                continue
            items = res.data if isinstance(res.data, list) else []
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    result[item["path"]] = {
                        "readable": bool(item.get("readable")),
                        "writable": bool(item.get("writable")),
                        "deletable": bool(item.get("deletable")),
                    }
        return result

    # ---------- 路径语义化 ----------
    def convert_path(self, paths: list[str], language: str = "zh-CN") -> dict[str, str]:
        if not paths:
            return {}
        now = time.time()
        result: dict[str, str] = {}
        missing: list[str] = []
        with self._cache_lock:
            for p in paths:
                cached = self._path_cache.get((language, p))
                if cached and now - cached[0] < 60:
                    result[p] = cached[1]
                else:
                    missing.append(p)
        if missing:
            for i in range(0, len(missing), 100):
                batch = missing[i:i + 100]
                res = self.call(
                    "trim.file.convertPath",
                    {"path": batch[0] if len(batch) == 1 else batch, "language": language},
                )
                if not res.ok:
                    continue
                items = (res.data or {}).get("result") or []
                with self._cache_lock:
                    for item in items:
                        if isinstance(item, dict) and isinstance(item.get("path"), str):
                            semantic = item.get("semanticPath") or item["path"]
                            result[item["path"]] = semantic
                            self._path_cache[(language, item["path"])] = (now, semantic)
        return {p: result.get(p, p) for p in paths}

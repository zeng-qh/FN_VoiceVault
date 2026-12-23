"""VoiceVault 运行配置与路径安全工具。

所有路径均视为不可信输入：只允许 /vol<N>/... 形式的存储卷路径，
并经 os.path.realpath + commonpath 校验，防范 ../ 穿越与符号链接绕过。
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

APP_NAME = "voicevault"
VERSION = "1.0.0"

GATEWAY_PREFIX = os.environ.get("GATEWAY_PREFIX", "/app/voicevault").rstrip("/")
SOCKET_PATH = os.environ.get("SOCKET_PATH", "")
PORT = int(os.environ.get("VAULT_PORT", "8080"))
BIND = os.environ.get("VAULT_BIND", "0.0.0.0")
DATA_DIR = os.path.abspath(
    os.environ.get("VAULT_DATA_DIR") or os.environ.get("TRIM_PKGVAR") or "./.data"
)
HOST_APP = os.environ.get("VAULT_HOST_APP") == "1"

TRIM_API_SOCKET = os.environ.get(
    "TRIM_API_SOCKET", "/var/run/trim_open_gateway_apiscope.socket"
)
TRIM_API_TOKEN = os.environ.get("TRIM_API_TOKEN", "")  # 每次启动读取，绝不持久化

WWW_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "www"))
CHUNKS_DIR = os.path.join(DATA_DIR, "chunks")
DB_PATH = os.path.join(DATA_DIR, "vault.db")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")

# 常见音频格式白名单（与 FN_RecordManager 保持一致，拒绝无扩展名文件）
AUDIO_EXTS = {
    ".m4a", ".mp3", ".wav", ".amr", ".aac", ".ogg", ".oga",
    ".flac", ".opus", ".webm", ".3gp", ".mp4", ".wma", ".aiff",
}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2GB

VOLUME_RE = re.compile(r"^/vol\d+/(?!\.{1,2}(?:/|$)).+$", re.UNICODE)

DEFAULT_SETTINGS = {
    "pageSize": 20,
    "asrEnabled": False,
    "asrEndpoint": "http://localhost:8000",
    "asrModel": "tiny",
    "asrDiarize": False,
    "autoTranscribe": False,
}

_settings_lock = threading.Lock()


def ensure_dirs() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(CHUNKS_DIR, exist_ok=True)


def load_settings() -> dict:
    with _settings_lock:
        result = dict(DEFAULT_SETTINGS)
        try:
            if os.path.isfile(SETTINGS_PATH):
                with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    for key in DEFAULT_SETTINGS:
                        if key in saved:
                            result[key] = saved[key]
        except (OSError, ValueError):
            pass
        return result


def save_settings(patch: dict) -> dict:
    current = load_settings()
    for key in DEFAULT_SETTINGS:
        if key in patch:
            current[key] = patch[key]
    current["pageSize"] = max(10, min(200, int(current["pageSize"] or 20)))
    with _settings_lock:
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    return current


def is_volume_path(path: str) -> bool:
    """严格校验 fnOS 内部卷路径，拒绝 /volume-fake 与 .. 伪装。"""
    if not isinstance(path, str) or "\x00" in path or "\\" in path:
        return False
    if "%" in path:  # 不允许含 % 编码的路径，避免二次解码绕过
        return False
    return bool(VOLUME_RE.match(path))


def normalize_volume_path(path: str) -> str | None:
    """规范化卷路径；规范化后仍须在 /vol<N>/ 下。"""
    if not is_volume_path(path):
        return None
    norm = os.path.normpath(path)
    if not norm.startswith("/vol") or not is_volume_path(norm):
        return None
    return norm


def is_within(path: str, root: str) -> bool:
    """判断 path 是否位于 root 内（按完整目录边界，不按字符串前缀）。"""
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def safe_real_path(path: str, root: str) -> str | None:
    """解析符号链接后再次确认仍位于授权根目录内。"""
    if not is_within(path, root):
        return None
    real_root = os.path.realpath(root)
    real_path = os.path.realpath(path)
    if not is_within(real_path, real_root):
        return None
    return real_path


def audio_ext(path: str) -> str:
    return os.path.splitext(path)[1].lower()

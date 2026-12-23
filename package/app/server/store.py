"""录音元数据（SQLite）与授权目录扫描、分片上传会话管理。

文件身份使用「规范化路径的 SHA-256 摘要」而非 inode，避免跨重启或文件系统
导致的 inode 复用误判；录音内容去重另用整文件 SHA-256。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from typing import Any, Iterable

from config import (
    AUDIO_EXTS,
    CHUNKS_DIR,
    DB_PATH,
    audio_ext,
    ensure_dirs,
    is_volume_path,
    normalize_volume_path,
    safe_real_path,
)

SKIP_DIRS = {".", "..", "chunks", ".Trash", "@appcenter", "@appconf", "@appdata", "@apptemp", "@apphome"}
MAX_SCAN_FILES = 20000


def record_id(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:24]


def connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS recordings (
                id TEXT PRIMARY KEY,
                path TEXT UNIQUE NOT NULL,
                root TEXT NOT NULL,
                name TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                size INTEGER NOT NULL DEFAULT 0,
                mtime REAL NOT NULL DEFAULT 0,
                duration REAL NOT NULL DEFAULT 0,
                sha256 TEXT NOT NULL DEFAULT '',
                transcript TEXT NOT NULL DEFAULT '',
                transcript_status TEXT NOT NULL DEFAULT 'none',
                transcript_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_rec_mtime ON recordings(mtime DESC);
            CREATE INDEX IF NOT EXISTS idx_rec_root ON recordings(root);
            CREATE INDEX IF NOT EXISTS idx_rec_sha ON recordings(sha256);

            CREATE TABLE IF NOT EXISTS upload_sessions (
                id TEXT PRIMARY KEY,
                rel_path TEXT NOT NULL,
                device TEXT NOT NULL DEFAULT '',
                size INTEGER NOT NULL,
                mtime REAL NOT NULL DEFAULT 0,
                chunk_size INTEGER NOT NULL,
                total_chunks INTEGER NOT NULL,
                received TEXT NOT NULL DEFAULT '[]',
                fingerprint TEXT NOT NULL DEFAULT '',
                dest_root TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL
            );
            """
        )


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    tr = d.pop("transcript", "")
    d["hasTranscript"] = bool(tr)
    d["transcript"] = tr
    return d


def get_record(rec_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM recordings WHERE id = ?", (rec_id,)).fetchone()
    return row_to_dict(row) if row else None


def get_by_sha(sha: str) -> dict | None:
    if not sha:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM recordings WHERE sha256 = ? ORDER BY mtime DESC LIMIT 1", (sha,)
        ).fetchone()
    return row_to_dict(row) if row else None


def save_recording(rec: dict) -> dict:
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    rec.setdefault("id", record_id(rec["path"]))
    rec.setdefault("created_at", now)
    rec["updated_at"] = now
    cols = [
        "id", "path", "root", "name", "title", "notes", "category", "size", "mtime",
        "duration", "sha256", "transcript", "transcript_status", "transcript_error",
        "created_at", "updated_at",
    ]
    values = [rec.get(c, "" if c not in ("size", "mtime", "duration") else 0) for c in cols]
    with connect() as conn:
        conn.execute(
            "INSERT INTO recordings ({}) VALUES ({}) ON CONFLICT(id) DO UPDATE SET {}".format(
                ",".join(cols),
                ",".join("?" for _ in cols),
                ",".join(f"{c}=excluded.{c}" for c in cols if c not in ("id", "created_at")),
            ),
            values,
        )
    return get_record(rec["id"])


def update_meta(rec_id: str, patch: dict) -> dict | None:
    allowed = {"title", "notes", "category", "duration"}
    keys = [k for k in allowed if k in patch]
    sets = [f"{k}=?" for k in keys]
    if not sets:
        return get_record(rec_id)
    values = [patch[k] for k in keys]
    with connect() as conn:
        conn.execute(
            f"UPDATE recordings SET {','.join(sets)}, updated_at=? WHERE id=?",
            values + [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()), rec_id],
        )
    return get_record(rec_id)


def update_transcript(rec_id: str, status: str, transcript: str = "", error: str = "") -> dict | None:
    with connect() as conn:
        conn.execute(
            "UPDATE recordings SET transcript_status=?, transcript=?, transcript_error=?, updated_at=? WHERE id=?",
            (status, transcript, error, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()), rec_id),
        )
    return get_record(rec_id)


def delete_record(rec_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM recordings WHERE id=?", (rec_id,))


def list_records(
    q: str = "",
    month: str = "",
    category: str = "",
    limit: int = 1000,
    offset: int = 0,
) -> list[dict]:
    where, params = [], []
    if q:
        like = f"%{q.strip()}%"
        where.append("(name LIKE ? OR title LIKE ? OR notes LIKE ? OR transcript LIKE ?)")
        params.extend([like, like, like, like])
    if month:
        # month 形如 2026-11
        where.append("strftime('%Y-%m', mtime, 'unixepoch', 'localtime') = ?")
        params.append(month)
    if category:
        where.append("category = ?")
        params.append(category)
    sql = "SELECT * FROM recordings"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY mtime DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(r) for r in rows]


def all_records() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM recordings ORDER BY mtime DESC").fetchall()
    return [row_to_dict(r) for r in rows]


def scan_roots(roots: Iterable[dict], acl_lookup=None) -> tuple[list[dict], list[str]]:
    """扫描授权目录，合并元数据并按当前用户 ACL 过滤。

    roots: [{'path': 绝对路径, 'origin': 'user_access'|'shared_access'|'shared_data'}]
    acl_lookup: callable(paths: list[str]) -> dict[path, {'readable','writable','deletable'}]
    返回 (可访问录音列表, 警告信息列表)
    """
    scanned: dict[str, dict] = {}
    warnings: list[str] = []
    seen_roots = set()

    for root in roots:
        root_path = root.get("path", "")
        origin = root.get("origin", "shared_data")
        if not root_path or root_path in seen_roots:
            continue
        seen_roots.add(root_path)
        if not os.path.isdir(root_path):
            warnings.append(f"授权目录不存在或无法访问：{root_path}")
            continue
        real_root = os.path.realpath(root_path)
        count = 0
        for dirpath, dirnames, filenames in os.walk(real_root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for fname in filenames:
                if count >= MAX_SCAN_FILES:
                    warnings.append(f"目录 {root_path} 扫描文件数超过上限 {MAX_SCAN_FILES}，仅展示部分录音。")
                    break
                if fname.startswith(".") or audio_ext(fname) not in AUDIO_EXTS:
                    continue
                full = os.path.join(dirpath, fname)
                # 展示路径使用原始 root 前缀（/vol1/...），便于调用开放 API 与宿主路由
                rel = os.path.relpath(full, real_root)
                display_path = os.path.normpath(os.path.join(root_path, rel))
                if display_path != os.path.normpath(root_path) and not safe_real_path(display_path, root_path):
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                count += 1
                scanned[display_path] = {
                    "path": display_path,
                    "root": root_path,
                    "origin": origin,
                    "name": fname,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                }
            if count >= MAX_SCAN_FILES:
                break

    # 按当前用户 ACL 过滤（仅 /vol 路径；应用自有共享目录不需要用户 ACL）
    vol_paths = [p for p in scanned if is_volume_path(p)]
    if vol_paths and acl_lookup:
        acl = acl_lookup(vol_paths)
        if not any(perm.get("readable") for perm in acl.values()):
            # 权限检查整体失败时不能把已有记录判为删除，保留数据库原状
            warnings.append("开放 API 权限检查未返回可读结果，已保留现有录音记录，请检查 API Scope 或用户授权。")
            return list_records(), warnings
        for p, info in list(scanned.items()):
            if is_volume_path(p):
                perm = acl.get(p, {})
                if not perm.get("readable", False):
                    del scanned[p]
                else:
                    info["acl"] = perm

    now = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    with connect() as conn:
        existing = {r["path"]: r for r in (row_to_dict(x) for x in conn.execute("SELECT * FROM recordings"))}

        # 清理不再存在或已无权限的文件记录
        stale = [p for p in existing if p not in scanned and p.startswith("/vol")]
        for p in stale:
            conn.execute("DELETE FROM recordings WHERE path=?", (p,))
        # 同步应用共享目录内的文件（当目录被移除时）
        active_roots = {r["path"] for r in roots}
        for p, rec in existing.items():
            if not p.startswith("/vol") and rec["root"] not in active_roots:
                conn.execute("DELETE FROM recordings WHERE path=?", (p,))

        for path, info in scanned.items():
            rid = record_id(path)
            old = existing.get(path)
            if old and old["size"] == info["size"] and abs(old["mtime"] - info["mtime"]) < 1:
                continue
            transcript_status = "none" if old and (old["size"] != info["size"] or abs(old["mtime"] - info["mtime"]) >= 1) else (old or {}).get("transcript_status", "none")
            conn.execute(
                """INSERT INTO recordings
                   (id, path, root, name, title, notes, category, size, mtime, duration,
                    sha256, transcript, transcript_status, transcript_error, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     root=excluded.root, size=excluded.size, mtime=excluded.mtime,
                     transcript_status=excluded.transcript_status,
                     transcript=CASE WHEN excluded.transcript_status='none' THEN '' ELSE recordings.transcript END,
                     updated_at=excluded.updated_at""",
                (
                    rid, path, info["root"], info["name"], (old or {}).get("title", ""),
                    (old or {}).get("notes", ""), (old or {}).get("category", ""),
                    info["size"], info["mtime"], (old or {}).get("duration", 0),
                    (old or {}).get("sha256", ""), "", transcript_status, "",
                    (old or {}).get("created_at", now), now,
                ),
            )
    return list_records(), warnings


# ---------- 分片上传会话 ----------

def save_session(session: dict) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO upload_sessions
               (id, rel_path, device, size, mtime, chunk_size, total_chunks, received,
                fingerprint, dest_root, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET received=excluded.received, dest_root=excluded.dest_root""",
            (
                session["id"], session["rel_path"], session.get("device", ""),
                session["size"], session.get("mtime", 0), session["chunk_size"],
                session["total_chunks"], json.dumps(session.get("received", [])),
                session.get("fingerprint", ""), session.get("dest_root", ""),
                session.get("created_at", time.time()),
            ),
        )


def get_session(session_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM upload_sessions WHERE id=?", (session_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["received"] = json.loads(d.get("received") or "[]")
    except ValueError:
        d["received"] = []
    return d


def delete_session(session_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM upload_sessions WHERE id=?", (session_id,))
    chunk_dir = os.path.join(CHUNKS_DIR, session_id)
    if os.path.isdir(chunk_dir):
        for name in os.listdir(chunk_dir):
            try:
                os.remove(os.path.join(chunk_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(chunk_dir)
        except OSError:
            pass

"""Account, session and authorization services. No plaintext passwords are stored."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

from webapp.backend.database import Database

USERNAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{2,31}\Z")
LOGIN_WINDOW = 60


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def validate_password(password: str, minimum: int = 8) -> None:
    if not minimum <= len(password) <= 128:
        raise AuthError(400, "invalid_password", f"密码长度须为 {minimum} 至 128 个字符")


def normalize_username(username: str) -> str:
    username = username.strip()
    if not USERNAME.fullmatch(username):
        raise AuthError(400, "invalid_username", "账号须为 3 至 32 位字母、数字、下划线、点或短横线")
    return username.lower()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def public_user(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "guide_status": row["guide_status"],
            "annotation_lesson": row["annotation_lesson"],
            "inpaint_lesson_done": bool(row["inpaint_lesson_done"]),
            "box_lesson_done": bool(row["box_lesson_done"]),
            "enabled": bool(row["enabled"]), "created_at": row["created_at"], "admin_note": row["admin_note"]}


@dataclass(frozen=True)
class SessionUser:
    user_id: str
    token_hash: str
    csrf_token: str
    user: dict


class AuthService:
    def __init__(self, db: Database, session_seconds: int, hasher: PasswordHasher | None = None):
        if session_seconds <= 0:
            raise ValueError("session_seconds must be positive")
        self.db = db
        self.session_seconds = session_seconds
        self.hasher = hasher or PasswordHasher()
        self.dummy_hash = self.hasher.hash(secrets.token_urlsafe(32))

    def initialize_admin(self, password: str | None) -> None:
        with self.db.connection() as conn:
            if conn.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
                return
        if not password:
            raise RuntimeError("首次启动请设置 NB_WEB_ADMIN_PASSWORD（至少 12 个字符）")
        validate_password(password, 12)
        password_hash = self.hasher.hash(password)
        now = int(time.time())
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
                return
            conn.execute("INSERT INTO users (id, username, password_hash, role, enabled, created_at, password_changed_at) VALUES (?, ?, ?, 'admin', 1, ?, ?)",
                         (str(uuid4()), "admin", password_hash, now, now))

    def _verify(self, password_hash: str, password: str) -> bool:
        try:
            return self.hasher.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    def _reserve_login(self, ip: str, username: str, now: int) -> tuple[str, int]:
        ip_scope = digest("ip:" + ip)
        pair_scope = digest("pair:" + ip + ":" + username.lower())
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM login_attempts WHERE created_at <= ?", (now - LOGIN_WINDOW,))
            for scope, limit in ((ip_scope, 30), (pair_scope, 5)):
                count = conn.execute("SELECT COUNT(*) FROM login_attempts WHERE scope=?", (scope,)).fetchone()[0]
                if count >= limit:
                    raise AuthError(429, "login_rate_limited", "登录尝试过多，请稍后再试")
            cursor = conn.execute("INSERT INTO login_attempts(scope, created_at) VALUES (?, ?)", (ip_scope, now))
            conn.execute("INSERT INTO login_attempts(scope, created_at) VALUES (?, ?)", (pair_scope, now))
            return pair_scope, cursor.lastrowid

    def _new_session(self, conn: sqlite3.Connection, user_id: str, now: int) -> tuple[str, str]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
                     (digest(token), user_id, csrf, now, now + self.session_seconds))
        return token, csrf

    def login(self, username: str, password: str, ip: str) -> tuple[str, str, dict]:
        now = int(time.time())
        username = username.strip().lower()
        pair_scope, attempt_id = self._reserve_login(ip, username, now)
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        valid = self._verify(row["password_hash"] if row else self.dummy_hash, password)
        if not row or not valid or not row["enabled"]:
            raise AuthError(401, "invalid_credentials", "账号或密码错误")
        with self.db.transaction() as conn:
            current = conn.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
            if not current or not current["enabled"] or current["password_hash"] != row["password_hash"]:
                raise AuthError(401, "invalid_credentials", "账号或密码错误")
            token, csrf = self._new_session(conn, row["id"], int(time.time()))
            conn.execute("DELETE FROM login_attempts WHERE scope=?", (pair_scope,))
            conn.execute("DELETE FROM login_attempts WHERE id=?", (attempt_id,))
            return token, csrf, public_user(current)

    def session(self, token: str | None) -> SessionUser:
        if not token or len(token) > 128:
            raise AuthError(401, "unauthenticated", "请先登录")
        token_hash = digest(token)
        with self.db.connection() as conn:
            row = conn.execute("""SELECT users.*, sessions.csrf_token FROM sessions
                JOIN users ON users.id=sessions.user_id
                WHERE token_hash=? AND expires_at>? AND users.enabled=1""",
                (token_hash, int(time.time()))).fetchone()
        if not row:
            raise AuthError(401, "unauthenticated", "登录已失效，请重新登录")
        return SessionUser(row["id"], token_hash, row["csrf_token"], public_user(row))

    def _authorize(self, conn: sqlite3.Connection, actor: SessionUser, admin: bool = False) -> None:
        row = conn.execute("""SELECT users.role FROM sessions JOIN users ON users.id=sessions.user_id
            WHERE token_hash=? AND users.id=? AND expires_at>? AND users.enabled=1""",
            (actor.token_hash, actor.user_id, int(time.time()))).fetchone()
        if not row:
            raise AuthError(401, "unauthenticated", "登录已失效，请重新登录")
        if admin and row["role"] != "admin":
            raise AuthError(403, "forbidden", "需要管理员权限")

    @staticmethod
    def check_csrf(actor: SessionUser, value: str | None) -> None:
        if not value or not hmac.compare_digest(actor.csrf_token.encode(), value.encode()):
            raise AuthError(403, "csrf_failed", "安全验证失败，请刷新页面")

    def require_owner(self, actor: SessionUser, owner_id: str) -> None:
        """Use with owner-scoped repository queries for future private assets."""
        with self.db.connection() as conn:
            self._authorize(conn, actor)
            if actor.user_id != owner_id:
                raise AuthError(404, "resource_not_found", "资源不存在")

    def finish_guide(self, actor: SessionUser, status: str) -> None:
        with self.db.transaction() as conn:
            self._authorize(conn, actor)
            if actor.user["role"] != "user":
                raise AuthError(403, "user_only", "仅工作台用户可保存引导状态")
            conn.execute("""UPDATE users SET guide_status=? WHERE id=? AND guide_status!='completed'""",
                         (status, actor.user_id))

    def save_annotation_lesson(self, actor: SessionUser, checkpoint: int) -> None:
        with self.db.transaction() as conn:
            self._authorize(conn, actor)
            if actor.user["role"] != "user":
                raise AuthError(403, "user_only", "仅工作台用户可保存学习进度")
            conn.execute("UPDATE users SET annotation_lesson=max(annotation_lesson, ?) WHERE id=?",
                         (checkpoint, actor.user_id))

    def finish_practice(self, actor: SessionUser, lesson: str) -> None:
        with self.db.transaction() as conn:
            self._authorize(conn, actor)
            if actor.user["role"] != "user":
                raise AuthError(403, "user_only", "仅工作台用户可保存学习进度")
            sql = {"inpaint": "UPDATE users SET inpaint_lesson_done=1 WHERE id=?",
                   "box": "UPDATE users SET box_lesson_done=1 WHERE id=?"}
            conn.execute(sql[lesson], (actor.user_id,))

    def logout(self, actor: SessionUser) -> None:
        with self.db.transaction() as conn:
            self._authorize(conn, actor)
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (actor.token_hash,))

    def change_password(self, actor: SessionUser, current_password: str, new_password: str,
                        ip: str) -> tuple[str, str]:
        validate_password(new_password, 12 if actor.user["role"] == "admin" else 8)
        pair_scope, attempt_id = self._reserve_login(ip, "password-change:" + actor.user_id, int(time.time()))
        with self.db.connection() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE id=?", (actor.user_id,)).fetchone()
        if not row or not self._verify(row["password_hash"], current_password):
            raise AuthError(400, "invalid_credentials", "当前密码错误")
        password_hash = self.hasher.hash(new_password)
        now = int(time.time())
        with self.db.transaction() as conn:
            self._authorize(conn, actor)
            changed = conn.execute("""UPDATE users SET password_hash=?, password_changed_at=?, issued_password=NULL
                WHERE id=? AND password_hash=?""", (password_hash, now, actor.user_id, row["password_hash"]))
            if changed.rowcount != 1:
                raise AuthError(409, "account_changed", "账号状态已变更，请重新登录")
            conn.execute("DELETE FROM sessions WHERE user_id=?", (actor.user_id,))
            conn.execute("DELETE FROM login_attempts WHERE scope=?", (pair_scope,))
            conn.execute("DELETE FROM login_attempts WHERE id=?", (attempt_id,))
            return self._new_session(conn, actor.user_id, now)

    def list_users(self, actor: SessionUser) -> list[dict]:
        with self.db.connection() as conn:
            self._authorize(conn, actor, admin=True)
            return [{**public_user(row), "can_copy_password": row["issued_password"] is not None}
                    for row in conn.execute("SELECT * FROM users ORDER BY created_at, username")]

    def create_user(self, actor: SessionUser, username: str, password: str) -> dict:
        username = normalize_username(username)
        validate_password(password)
        password_hash = self.hasher.hash(password)
        user_id, now = str(uuid4()), int(time.time())
        with self.db.transaction() as conn:
            self._authorize(conn, actor, admin=True)
            try:
                conn.execute("INSERT INTO users (id, username, password_hash, role, enabled, created_at, password_changed_at) VALUES (?, ?, ?, 'user', 1, ?, ?)",
                             (user_id, username, password_hash, now, now))
            except sqlite3.IntegrityError as exc:
                raise AuthError(409, "username_exists", "账号已存在") from exc
            return public_user(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def _issue_password(self, user_id: str, cipher: Fernet) -> tuple[str, bytes]:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
        password = "".join(secrets.choice(alphabet) for _ in range(8))
        return self.hasher.hash(password), cipher.encrypt(f"issued:{user_id}:{password}".encode())

    def create_numbered_user(self, actor: SessionUser, cipher: Fernet) -> dict:
        user_id = str(uuid4())
        password_hash, issued = self._issue_password(user_id, cipher)
        with self.db.transaction() as conn:
            self._authorize(conn, actor, admin=True)
            used = {row[0].lower() for row in conn.execute("SELECT username FROM users")}
            number = 1
            while f"user{number:03d}" in used:
                number += 1
            now = int(time.time())
            conn.execute("""INSERT INTO users (id, username, password_hash, role, enabled, created_at,
                password_changed_at, issued_password) VALUES (?, ?, ?, 'user', 1, ?, ?, ?)""",
                         (user_id, f"user{number:03d}", password_hash, now, now, issued))
            return public_user(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def set_note(self, actor: SessionUser, user_id: str, note: str) -> dict:
        note = note.strip()
        if len(note) > 500:
            raise AuthError(400, "invalid_note", "备注最多 500 个字符")
        with self.db.transaction() as conn:
            self._authorize(conn, actor, admin=True)
            changed = conn.execute("UPDATE users SET admin_note=? WHERE id=?", (note, user_id))
            if changed.rowcount != 1:
                raise AuthError(404, "user_not_found", "账号不存在")
            return public_user(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def set_enabled(self, actor: SessionUser, user_id: str, enabled: bool) -> dict:
        with self.db.transaction() as conn:
            self._authorize(conn, actor, admin=True)
            if actor.user_id == user_id:
                raise AuthError(400, "self_management", "不能通过用户管理停用自己的账号")
            changed = conn.execute("UPDATE users SET enabled=? WHERE id=?", (int(enabled), user_id))
            if changed.rowcount != 1:
                raise AuthError(404, "user_not_found", "账号不存在")
            if not enabled:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return public_user(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def issued_password(self, actor: SessionUser, user_id: str, cipher: Fernet) -> str:
        with self.db.connection() as conn:
            self._authorize(conn, actor, admin=True)
            row = conn.execute("SELECT issued_password FROM users WHERE id=? AND role='user'", (user_id,)).fetchone()
        if not row or not row[0]:
            raise AuthError(409, "password_unavailable", "没有可复制的系统密码，如需重新分配请重置密码")
        try:
            value = cipher.decrypt(row[0]).decode()
        except (InvalidToken, ValueError, TypeError):
            raise AuthError(409, "invalid_issued_password", "无法解密系统密码，请检查服务端密钥") from None
        prefix = f"issued:{user_id}:"
        if not value.startswith(prefix):
            raise AuthError(409, "invalid_issued_password", "系统密码与账号不匹配")
        return value[len(prefix):]

    def reset_password(self, actor: SessionUser, user_id: str, cipher: Fernet) -> None:
        password_hash, issued = self._issue_password(user_id, cipher)
        with self.db.transaction() as conn:
            self._authorize(conn, actor, admin=True)
            if actor.user_id == user_id:
                raise AuthError(400, "self_management", "请在修改密码中输入当前密码")
            changed = conn.execute("""UPDATE users SET password_hash=?, password_changed_at=?, issued_password=?
                                    WHERE id=? AND role='user'""",
                                   (password_hash, int(time.time()), issued, user_id))
            if changed.rowcount != 1:
                raise AuthError(404, "user_not_found", "账号不存在")
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

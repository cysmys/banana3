"""Internal CNY credits, independent of provider keys and provider billing."""

import time
from decimal import Decimal

from webapp.backend.errors import ServiceError


def cents(value: Decimal) -> int:
    if not value.is_finite() or value <= 0 or value > 1_000_000 or value.as_tuple().exponent < -2:
        raise ServiceError(400, "invalid_amount", "金额须大于 0 且不超过 1000000 元，最多两位小数")
    return int(value * 100)


def money(value: int) -> str:
    return f"{Decimal(value) / 100:.2f}"


def price(conn) -> int:
    return conn.execute("SELECT price_cents FROM credit_settings WHERE id=1").fetchone()[0]


def available(conn, user_id: str) -> tuple[int, int]:
    row = conn.execute("SELECT balance_cents FROM credit_wallets WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        raise ServiceError(404, "wallet_not_found", "用户额度不存在")
    reserved = conn.execute("""SELECT COALESCE(SUM(c.price_cents),0) FROM job_credit c
        JOIN generation_jobs j ON j.id=c.job_id WHERE j.owner_id=? AND j.status IN ('queued','running')""",
        (user_id,)).fetchone()[0]
    return row[0], max(0, row[0] - reserved)


def wallet(db, user_id: str) -> dict:
    with db.connection() as conn:
        balance, free = available(conn, user_id)
        return {"status": "ok", "cny": money(balance), "available_cny": money(free), "price_cny": money(price(conn))}


def reserve(conn, user_id: str, job_id: str):
    cost = price(conn)
    if available(conn, user_id)[1] < cost:
        raise ServiceError(402, "insufficient_credit", "剩余额度不足，无法生图，请联系管理员充值")
    conn.execute("INSERT INTO job_credit VALUES (?,?)", (job_id, cost))


def settle(conn, user_id: str, job_id: str):
    row = conn.execute("SELECT price_cents FROM job_credit WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        raise ServiceError(409, "missing_credit", "任务缺少额度记录")
    cost = row[0]
    changed = conn.execute("""UPDATE credit_wallets SET balance_cents=balance_cents-?
        WHERE user_id=? AND balance_cents>=?""", (cost, user_id, cost))
    if changed.rowcount != 1:
        raise ServiceError(402, "insufficient_credit", "额度不足")
    balance = conn.execute("SELECT balance_cents FROM credit_wallets WHERE user_id=?", (user_id,)).fetchone()[0]
    conn.execute("""INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at,job_id)
        VALUES (?,'generation',?,?,?,?)""", (user_id, -cost, balance, int(time.time()), job_id))


def topup(db, actor_id: str, user_id: str, amount: Decimal, request_key: str):
    value = cents(amount)
    with db.transaction() as conn:
        prior = conn.execute("SELECT * FROM credit_ledger WHERE request_key=?", (request_key,)).fetchone()
        if prior:
            if prior["user_id"] != user_id or prior["amount_cents"] != value or prior["actor_id"] != actor_id:
                raise ServiceError(409, "credit_conflict", "充值请求标识冲突")
            return
        balance, _ = available(conn, user_id)
        if balance + value > 100_000_000:
            raise ServiceError(400, "invalid_amount", "用户额度超过上限")
        conn.execute("UPDATE credit_wallets SET balance_cents=balance_cents+? WHERE user_id=?", (value, user_id))
        conn.execute("""INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at,actor_id,request_key)
            VALUES (?,'topup',?,?,?,?,?)""", (user_id, value, balance + value, int(time.time()), actor_id, request_key))


def ledger(db, user_id: str, offset: int = 0, limit: int = 50) -> dict:
    with db.connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM credit_ledger WHERE user_id=?", (user_id,)).fetchone()[0]
        rows = conn.execute("""SELECT l.*, u.username AS actor_name,
            (SELECT COUNT(*) FROM assets a WHERE a.job_id=l.job_id AND a.kind='result') AS image_count
            FROM credit_ledger l LEFT JOIN users u ON u.id=l.actor_id
            WHERE l.user_id=? ORDER BY l.id DESC LIMIT ? OFFSET ?""",
            (user_id, limit, offset))
        return {"total": total, "entries": [{"kind": r["kind"], "amount_cny": money(r["amount_cents"]),
            "balance_cny": money(r["balance_cents"]), "created_at": r["created_at"],
            "actor_name": r["actor_name"], "job_id": r["job_id"], "image_count": r["image_count"]} for r in rows]}

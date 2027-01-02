"""Internal CNY credits, independent of provider keys and provider billing."""

import time
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from webapp.backend.errors import ServiceError

BEIJING = timezone(timedelta(hours=8))


def month_bounds(month: str):
    try:
        first = date.fromisoformat(month + "-01")
        if first.year < 1971 or first.strftime("%Y-%m") != month:
            raise ValueError
    except ValueError:
        raise ServiceError(422, "invalid_month", "请选择有效月份") from None
    start = int(datetime.combine(first, datetime.min.time(), BEIJING).timestamp())
    days = monthrange(first.year, first.month)[1]
    return first, start, days


def spending_ranking(db, month: str | None = None, *, topups=False):
    params = ["topup" if topups else "generation"]
    period = ""
    if month is not None:
        _, start, days = month_bounds(month)
        period = " AND l.created_at>=? AND l.created_at<?"
        params.extend((start, start + days * 86400))
    with db.connection() as conn:
        rows = conn.execute(f"""SELECT u.id, u.username, u.admin_note,
            COALESCE(SUM(CASE WHEN l.kind='topup' THEN l.amount_cents
                              ELSE -l.amount_cents-COALESCE(r.amount_cents,0) END),0) AS cents
            FROM users u LEFT JOIN credit_ledger l ON l.user_id=u.id AND l.kind=? {period}
            LEFT JOIN credit_refunds r ON r.charge_id=l.id
            WHERE u.role='user' GROUP BY u.id ORDER BY cents DESC, u.username""", params)
        return {"users": [dict(row) for row in rows]}


def topup_details(db, user_id: str, month: str, offset: int):
    _, start, days = month_bounds(month)
    with db.connection() as conn:
        rows = conn.execute("""SELECT l.id, l.created_at, l.amount_cents AS cents, l.balance_cents,
            a.username AS actor, SUM(l.amount_cents) OVER () AS month_cents,
            SUM(l.amount_cents) OVER (PARTITION BY (l.created_at-?)/86400) AS day_cents
            FROM credit_ledger l LEFT JOIN users a ON a.id=l.actor_id
            WHERE l.user_id=? AND l.kind='topup' AND l.created_at>=? AND l.created_at<?
            ORDER BY l.created_at DESC, l.id DESC LIMIT 51 OFFSET ?""",
            (start, user_id, start, start + days * 86400, offset)).fetchall()
    return {"entries": [dict(row) for row in rows[:50]], "more": len(rows) > 50}


def spending_period(db, user_id: str, month: str | None, end: date | None):
    if month is not None:
        first, start, days = month_bounds(month)
    else:
        end = end or datetime.now(BEIJING).date()
        if end.year < 1971:
            raise ServiceError(422, "invalid_date", "日期超出范围")
        days = 7
        first = end - timedelta(days=days - 1)
        start = int(datetime.combine(first, datetime.min.time(), BEIJING).timestamp())
    with db.connection() as conn:
        rows = conn.execute("""SELECT (l.created_at-?)/86400 AS day_index,
            SUM(-l.amount_cents-COALESCE(r.amount_cents,0)) AS cents
            FROM credit_ledger l LEFT JOIN credit_refunds r ON r.charge_id=l.id
            WHERE l.user_id=? AND l.kind='generation' AND l.created_at>=? AND l.created_at<?
            GROUP BY day_index""", (start, user_id, start, start + days * 86400))
        amounts = {r["day_index"]: r["cents"] for r in rows}
    return {"days": [{"date": (first + timedelta(days=i)).isoformat(), "cents": amounts.get(i, 0)}
                     for i in range(days)]}


def spending_details(db, user_id: str, day: date, offset: int):
    if day.year < 1971:
        raise ServiceError(422, "invalid_date", "日期超出范围")
    start = int(datetime.combine(day, datetime.min.time(), BEIJING).timestamp())
    with db.connection() as conn:
        rows = conn.execute("""SELECT l.id, l.created_at, -l.amount_cents AS cents, l.balance_cents, j.id AS job_id,
            r.created_at AS refunded_at, a.username AS refunded_by, r.balance_cents AS refund_balance_cents,
            (j.status='succeeded' AND l.amount_cents<0 AND r.charge_id IS NULL) AS refundable,
            json_extract(j.request_json, '$.mode') AS mode, j.duration_seconds
            FROM credit_ledger l LEFT JOIN generation_jobs j ON j.id=l.job_id AND j.owner_id=l.user_id
            LEFT JOIN credit_refunds r ON r.charge_id=l.id LEFT JOIN users a ON a.id=r.actor_id
            WHERE l.user_id=? AND l.kind='generation' AND l.created_at>=? AND l.created_at<?
            ORDER BY l.created_at DESC, l.id DESC LIMIT 51 OFFSET ?""",
            (user_id, start, start + 86400, offset)).fetchall()
        summary = reconcile(conn, user_id)
    return {"entries": [dict(r) for r in rows[:50]], "more": len(rows) > 50, "reconciliation": summary}


def cents(value: Decimal) -> int:
    if not value.is_finite() or value <= 0 or value > 1_000_000 or value.as_tuple().exponent < -2:
        raise ServiceError(400, "invalid_amount", "金额须大于 0 且不超过 1000000 元，最多两位小数")
    return int(value * 100)


def money(value: int) -> str:
    return f"{Decimal(value) / 100:.2f}"


def price(conn) -> int:
    return conn.execute("SELECT price_cents FROM credit_settings WHERE id=1").fetchone()[0]


def available(conn, user_id: str) -> tuple[int, int]:
    # A single snapshot prevents reading the pre-settlement balance with post-settlement holds.
    row = conn.execute("""SELECT w.balance_cents, COALESCE((
        SELECT SUM(c.price_cents) FROM generation_jobs j JOIN job_credit c ON c.job_id=j.id
        WHERE j.owner_id=w.user_id AND j.status IN ('queued','running')),0)
        FROM credit_wallets w WHERE w.user_id=?""", (user_id,)).fetchone()
    if not row:
        raise ServiceError(404, "wallet_not_found", "用户额度不存在")
    return row[0], max(0, row[0] - row[1])


def wallet(db, user_id: str) -> dict:
    with db.connection() as conn:
        balance, free = available(conn, user_id)
        cost, threshold = conn.execute("SELECT price_cents,low_quota_cents FROM credit_settings WHERE id=1").fetchone()
        return {"status": "ok", "cny": money(balance), "available_cny": money(free),
                "price_cny": money(cost), "low_quota_cny": money(threshold)}


def reserve(conn, user_id: str, job_id: str):
    cost = price(conn)
    if available(conn, user_id)[1] < cost:
        raise ServiceError(402, "insufficient_credit", "剩余额度不足，无法生图，请联系管理员充值")
    conn.execute("INSERT INTO job_credit VALUES (?,?)", (job_id, cost))


def settle(conn, user_id: str, job_id: str):
    row = conn.execute("""SELECT c.price_cents FROM job_credit c
        JOIN generation_jobs j ON j.id=c.job_id
        WHERE j.id=? AND j.owner_id=? AND j.status='running'
        AND NOT EXISTS (SELECT 1 FROM credit_ledger WHERE job_id=j.id)""", (job_id, user_id)).fetchone()
    if not row:
        raise ServiceError(409, "missing_credit", "任务未预留额度或已结算")
    cost = row[0]
    changed = conn.execute("""UPDATE credit_wallets SET balance_cents=balance_cents-?
        WHERE user_id=? AND balance_cents>=?""", (cost, user_id, cost))
    if changed.rowcount != 1:
        raise ServiceError(402, "insufficient_credit", "额度不足")
    balance = conn.execute("SELECT balance_cents FROM credit_wallets WHERE user_id=?", (user_id,)).fetchone()[0]
    conn.execute("""INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at,job_id)
        VALUES (?,'generation',?,?,?,?)""", (user_id, -cost, balance, int(time.time()), job_id))


def refund(db, actor_id: str, user_id: str, charge_id: int):
    """Full internal credit reversal. The original charge ID is the idempotency key."""
    with db.transaction() as conn:
        if not conn.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND enabled=1",
                            (actor_id,)).fetchone():
            raise ServiceError(403, "admin_required", "需要管理员权限")
        row = conn.execute("""SELECT -l.amount_cents AS cents, r.charge_id AS refunded
            FROM credit_ledger l JOIN generation_jobs j ON j.id=l.job_id AND j.owner_id=l.user_id
            LEFT JOIN credit_refunds r ON r.charge_id=l.id
            WHERE l.id=? AND l.user_id=? AND l.kind='generation' AND l.amount_cents<0
            AND j.status='succeeded'""", (charge_id, user_id)).fetchone()
        if not row:
            raise ServiceError(404, "charge_not_found", "未找到该用户可退款的生图扣费")
        if row["refunded"] is not None:
            return {"refunded": False, "amount_cny": money(row["cents"])}
        balance, _ = available(conn, user_id)
        after = balance + row["cents"]
        if after > 100_000_000:
            raise ServiceError(409, "balance_limit", "退款后余额超过上限，未执行退款")
        conn.execute("UPDATE credit_wallets SET balance_cents=? WHERE user_id=?", (after, user_id))
        conn.execute("""INSERT INTO credit_refunds(charge_id,actor_id,amount_cents,balance_cents,created_at)
            VALUES (?,?,?,?,?)""", (charge_id, actor_id, row["cents"], after, int(time.time())))
        return {"refunded": True, "amount_cny": money(row["cents"])}


def reconcile(conn, user_id: str):
    row = conn.execute("""SELECT w.balance_cents,
        COALESCE(SUM(l.amount_cents + COALESCE(r.amount_cents,0)),0) AS expected
        FROM credit_wallets w LEFT JOIN credit_ledger l ON l.user_id=w.user_id
        LEFT JOIN credit_refunds r ON r.charge_id=l.id
        WHERE w.user_id=? GROUP BY w.user_id""", (user_id,)).fetchone()
    if not row:
        raise ServiceError(404, "wallet_not_found", "用户额度不存在")
    return {"balanced": row[0] == row[1], "expected_cny": money(row[1]), "balance_cny": money(row[0])}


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
        rows = conn.execute("""SELECT l.*, u.username AS actor_name, r.created_at AS refunded_at,
            r.amount_cents AS refund_cents, a.username AS refunded_by, r.balance_cents AS refund_balance,
            (SELECT COUNT(*) FROM assets a WHERE a.job_id=l.job_id AND a.kind='result') AS image_count
            FROM credit_ledger l LEFT JOIN users u ON u.id=l.actor_id
            LEFT JOIN credit_refunds r ON r.charge_id=l.id LEFT JOIN users a ON a.id=r.actor_id
            WHERE l.user_id=? ORDER BY l.id DESC LIMIT ? OFFSET ?""",
            (user_id, limit, offset))
        return {"total": total, "reconciliation": reconcile(conn, user_id),
            "entries": [{"id": r["id"], "kind": r["kind"], "amount_cny": money(r["amount_cents"]),
            "refunded_at": r["refunded_at"], "refunded_by": r["refunded_by"],
            "refund_cny": money(r["refund_cents"]) if r["refunded_at"] else None,
            "refund_balance_cny": money(r["refund_balance"]) if r["refunded_at"] else None,
            "balance_cny": money(r["balance_cents"]), "created_at": r["created_at"],
            "actor_name": r["actor_name"], "job_id": r["job_id"], "image_count": r["image_count"]} for r in rows]}

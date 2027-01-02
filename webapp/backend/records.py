"""Owner-scoped history and usage reports. Amounts are never inferred from balances or tokens."""

import json
from collections import defaultdict
from decimal import Decimal

from webapp.backend.legacy import amount


def history(db, owner: str, offset: int, limit: int) -> dict:
    with db.connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM assets WHERE owner_id=? AND kind IN ('upload','result')",
                             (owner,)).fetchone()[0]
        rows = conn.execute("""SELECT a.id, a.kind, a.width, a.height, a.size_bytes, a.created_at, a.media_type,
            h.metadata_json, j.request_json FROM assets a
            LEFT JOIN history_metadata h ON h.asset_id=a.id
            LEFT JOIN generation_jobs j ON j.id=a.job_id AND j.owner_id=a.owner_id
            WHERE a.owner_id=? AND a.kind IN ('upload','result')
            ORDER BY a.created_at DESC, a.id DESC LIMIT ? OFFSET ?""", (owner, limit, offset)).fetchall()
    items = []
    for row in rows:
        item = {k: row[k] for k in ("id", "kind", "width", "height", "size_bytes", "created_at", "media_type")}
        meta = json.loads(row["metadata_json"] or row["request_json"] or "{}")
        item["metadata"] = {k: meta[k] for k in ("prompt", "mode", "aspect_ratio", "resolution")
                            if k in meta}
        items.append(item)
    return {"items": items, "total": total}


def usage_report(db, owner: str, start: int, end: int, offset: int, limit: int) -> dict:
    with db.connection() as conn:
        native = conn.execute("""SELECT j.id, j.status, j.finished_at, j.started_at, j.request_json, j.usage_json,
            j.duration_seconds, j.provider_origin, l.amount_cents AS charged_cents, r.amount_cents AS refund_cents
            FROM generation_jobs j
            LEFT JOIN credit_ledger l ON l.job_id=j.id AND l.user_id=j.owner_id AND l.kind='generation'
            LEFT JOIN credit_refunds r ON r.charge_id=l.id
            WHERE j.owner_id=? AND j.status IN ('succeeded','failed','timed_out') AND j.finished_at>=? AND j.finished_at<?""",
            (owner, start, end)).fetchall()
        imported = conn.execute("""SELECT * FROM imported_usage WHERE owner_id=?
            AND completed_at>=? AND completed_at<?""", (owner, start, end)).fetchall()
    rows = []
    for row in native:
        request, usage = json.loads(row["request_json"]), json.loads(row["usage_json"] or "{}")
        rows.append({"id": row["id"], "completed_at": row["finished_at"], "mode": request["mode"],
                     "charged_cny": format(Decimal(-row["charged_cents"] - (row["refund_cents"] or 0)) / 100, ".2f")
                                    if row["charged_cents"] is not None else None,
                     "refund_cny": format(Decimal(row["refund_cents"]) / 100, ".2f") if row["refund_cents"] else None,
                     "succeeded": row["status"] == "succeeded", "duration_seconds": row["duration_seconds"],
                     "provider": row["provider_origin"], "actual_cost": amount(usage.get("actual_cost")),
                     "currency": usage.get("actual_cost_currency"), "actual_cost_cny": amount(usage.get("actual_cost_cny")),
                     "estimated_cost_cny": None, "quota": amount(usage.get("quota_consumed")),
                     "quota_unit": usage.get("quota_unit"), "quota_currency": usage.get("quota_currency")})
    for row in imported:
        rows.append({"id": row["id"], "completed_at": row["completed_at"], "mode": row["operation_type"],
                     "charged_cny": None,
                     "succeeded": bool(row["succeeded"]), "duration_seconds": row["duration_seconds"],
                     "provider": row["provider_origin"], "actual_cost": row["actual_cost"],
                     "currency": row["actual_currency"], "actual_cost_cny": row["actual_cost_cny"],
                     "estimated_cost_cny": row["estimated_cost_cny"], "quota": row["quota_consumed"],
                     "quota_unit": row["quota_unit"], "quota_currency": row["quota_currency"]})
    groups = defaultdict(Decimal)
    unknown, estimated = 0, 0
    for row in rows:
        provider = row["provider"] or "未知服务/" + row["id"]
        cost, currency = amount(row["actual_cost"]), row["currency"]
        if row["charged_cny"] is not None:
            groups[("charged", "本站额度", "CNY", "")] += Decimal(row["charged_cny"])
        if cost is not None and currency:
            groups[("actual", provider, str(currency).upper(), "")] += Decimal(cost)
            if str(currency).upper() != "CNY" and amount(row["actual_cost_cny"]) is not None:
                groups[("actual_cny", provider, "CNY", "")] += Decimal(row["actual_cost_cny"])
        elif amount(row["actual_cost_cny"]) is not None:
            groups[("actual", provider, "CNY", "")] += Decimal(row["actual_cost_cny"])
        elif row["charged_cny"] is None:
            unknown += 1
        if amount(row["estimated_cost_cny"]) is not None:
            estimated += 1
            groups[("estimated", provider, "CNY", "")] += Decimal(row["estimated_cost_cny"])
        if amount(row["quota"]) is not None and row["quota_unit"]:
            groups[("quota", provider, str(row["quota_unit"]), str(row["quota_currency"] or ""))] += Decimal(row["quota"])
    rows.sort(key=lambda r: (r["completed_at"], r["id"]), reverse=True)
    return {"total": len(rows), "success": sum(r["succeeded"] for r in rows),
            "unknown_cost": unknown, "estimated_count": estimated,
            "groups": [{"kind": k[0], "provider": k[1], "unit": k[2], "currency": k[3], "value": format(v, "f")}
                       for k, v in sorted(groups.items())], "items": rows[offset:offset + limit]}

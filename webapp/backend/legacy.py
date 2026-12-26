"""Read-only inspection and explicit, idempotent import of desktop outputs."""

import hashlib
import io
import json
import os
import re
import sqlite3
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from PIL import Image

from webapp.backend.assets import normalize_image
from webapp.backend.errors import ServiceError
from webapp.backend.settings import PROJECT_ROOT

HISTORY_FIELDS = {"entry_id", "timestamp", "image_path", "prompt", "mode", "aspect_ratio",
                  "resolution", "width", "height", "note", "annotations"}
LOG_FIELDS = {"operation_id", "completed_at_utc", "operation_type", "image_count", "succeeded",
              "provider_origin", "api_quota_consumed", "api_quota_unit", "api_quota_currency",
              "actual_cost", "actual_cost_currency", "actual_cost_cny", "duration_seconds",
              "estimated_cost_cny", "request_ids_json", "response_usage_json"}


def sources() -> tuple[Path, Path]:
    root = Path(os.environ.get("NB_WEB_LEGACY_OUTPUTS_DIR") or PROJECT_ROOT / "outputs").resolve()
    log = Path(os.environ.get("NB_WEB_LEGACY_USAGE_DB") or root / "usage_logs.sqlite3").resolve()
    return root, log


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source_key(category: str, root: Path, identity: str) -> str:
    return digest(json.dumps([category, os.path.normcase(str(root)), identity],
                             ensure_ascii=False).encode())


def amount(value) -> str | None:
    try:
        if value is None or isinstance(value, bool) or len(str(value)) > 40:
            return None
        n = Decimal(str(value))
        if not n.is_finite() or n < 0 or n > Decimal("1e18") or n.as_tuple().exponent < -12:
            return None
        return format(n, "f")
    except (InvalidOperation, ValueError, TypeError):
        return None


def timestamp(value) -> int | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def label(value, limit=48) -> str | None:
    return str(value)[:limit] if isinstance(value, (str, int)) and not isinstance(value, bool) else None


def log_metadata(data: dict) -> dict:
    count = data.get("image_count")
    result = {"operation_id": str(data["operation_id"])[:160],
              "image_count": count if type(count) is int and 0 <= count <= 1000000 else None,
              "request_ids": [], "token_counts": []}
    try:
        ids = json.loads(data.get("request_ids_json") or "[]")
        if isinstance(ids, list):
            result["request_ids"] = [v for v in ids[:100] if isinstance(v, str)
                and re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", v) and not v.lower().startswith("sk-")]
        events = json.loads(data.get("response_usage_json") or "[]")
        for event in events[:100] if isinstance(events, list) else []:
            detail = json.loads(event.get("usage_details_json") or "{}") if isinstance(event, dict) else {}
            usage = detail.get("usage", {}) if isinstance(detail, dict) else {}
            if isinstance(usage, dict):
                result["token_counts"].append({k: usage[k] for k in
                    ("prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens")
                    if type(usage.get(k)) is int and 0 <= usage[k] <= 10**15})
    except (ValueError, TypeError):
        pass
    return result


def inspect(root: Path, log: Path, settings) -> tuple[dict, list[dict]]:
    """No SQLite initialization or filesystem writes occur here."""
    root, log = root.resolve(), log.resolve()
    plans, issues, unknown = [], [], set()
    index = root / "session_history.json"
    fingerprints = []
    index_digest = log_digest = None
    rows = []
    if index.exists():
        raw = index.read_bytes()
        index_digest = digest(raw)
        fingerprints.append(["index", index_digest])
        try:
            rows = json.loads(raw)
            if not isinstance(rows, list):
                raise ValueError()
        except (ValueError, UnicodeError):
            raise ServiceError(400, "legacy_index_invalid", "桌面历史索引格式无效") from None
    else:
        issues.append("历史索引不存在")
    seen = set()

    def add_image(path: Path, item: dict, recovered=False):
        try:
            path = path.resolve()
            relative = path.relative_to(root).as_posix()
        except (ValueError, OSError):
            issues.append("历史图片路径位于允许目录之外")
            return
        if relative in seen:
            issues.append(f"重复图片路径 {relative}")
            return
        seen.add(relative)
        if not path.is_file():
            issues.append(f"缺失图片 {relative}")
            return
        try:
            if path.stat().st_size > settings.max_upload_bytes:
                raise ValueError("size")
            with Image.open(path) as image:
                if (image.format not in ("PNG", "JPEG", "WEBP") or image.width * image.height > settings.max_pixels
                        or max(image.size) > settings.max_image_edge):
                    raise ValueError("format")
                if getattr(image, "n_frames", 1) != 1:
                    raise ValueError("animation")
                image.verify()
            sha = file_hash(path)
            with Image.open(path) as image:
                width, height = image.size
            when = timestamp(item.get("timestamp"))
            if when is None:
                when = int(path.stat().st_mtime)
                issues.append(f"时间使用文件修改时间 {relative}")
            metadata = {k: str(item.get(k) or "")[:8000 if k == "prompt" else 160]
                        for k in ("prompt", "mode", "aspect_ratio", "resolution", "note")}
            # Preserve valid annotation geometry without copying arbitrary fields.
            from webapp.backend.jobs import PlaneAnnotation
            annotations = []
            for annotation in (item.get("annotations") or []) if isinstance(item.get("annotations"), list) else []:
                try:
                    annotations.append(PlaneAnnotation.model_validate(annotation).model_dump(mode="json"))
                except ValueError:
                    issues.append(f"无效标注 {relative}")
            metadata["annotations"] = annotations[:20]
            metadata["legacy_entry_id"] = label(item.get("entry_id"), 160)
            metadata["source_name"] = path.name
            if recovered:
                metadata["mode"] = "source" if path.name.startswith("nb3_source_") else "image_to_image"
            key = source_key("history", root, os.path.normcase(relative))
            fingerprint = digest(json.dumps([sha, when, metadata], sort_keys=True, ensure_ascii=False).encode())
            plans.append({"category": "history", "key": key, "sha": fingerprint, "path": path,
                          "file_sha": sha, "time": when, "metadata": metadata, "width": width, "height": height})
            fingerprints.append(["image", key, fingerprint])
        except (OSError, ValueError, Image.DecompressionBombError):
            issues.append(f"图片无法校验 {relative}")

    for item in rows:
        if not isinstance(item, dict):
            issues.append("无效历史条目")
            continue
        unknown.update("history:" + str(k)[:80] for k in item.keys() - HISTORY_FIELDS)
        name = item.get("image_path")
        if not isinstance(name, str) or not name:
            issues.append("历史条目缺少图片路径")
            continue
        path = Path(name)
        add_image(path if path.is_absolute() else root / path, item)
    if root.is_dir():
        for path in sorted(root.glob("nb3_*.png")):
            try:
                relative = path.resolve().relative_to(root).as_posix()
            except ValueError:
                continue
            if relative not in seen:
                add_image(path, {}, True)

    if log.exists():
        journals = [Path(str(log) + suffix) for suffix in ("-wal", "-journal")]
        if any(p.exists() and p.stat().st_size for p in journals):
            raise ServiceError(409, "legacy_wal", "桌面日志存在未合并 WAL，请先正常关闭桌面软件")
        log_digest = file_hash(log)
        fingerprints.append(["log", log_digest])
        try:
            conn = sqlite3.connect(log.as_uri() + "?mode=ro&immutable=1", uri=True)
            try:
                columns = {r[1] for r in conn.execute("PRAGMA table_info(usage_operations)")}
                if not {"operation_id", "completed_at_utc", "operation_type", "succeeded"} <= columns:
                    raise ValueError("schema")
                unknown.update("usage:" + k[:80] for k in columns - LOG_FIELDS)
                conn.row_factory = sqlite3.Row
                for row in conn.execute("SELECT * FROM usage_operations ORDER BY operation_id"):
                    data = dict(row)
                    when = timestamp(data["completed_at_utc"])
                    if when is None or data["succeeded"] not in (0, 1):
                        issues.append("无效日志记录")
                        continue
                    identity = str(data["operation_id"]) if data["operation_id"] is not None else ""
                    if not identity:
                        issues.append("日志缺少操作标识")
                        continue
                    clean = {k: amount(data.get(k)) for k in ("actual_cost", "actual_cost_cny",
                             "estimated_cost_cny", "api_quota_consumed", "duration_seconds")}
                    for k in ("provider_origin", "actual_cost_currency", "api_quota_unit", "api_quota_currency"):
                        clean[k] = label(data.get(k))
                    if clean["actual_cost"] is not None and not clean["actual_cost_currency"]:
                        clean["actual_cost"] = None
                    if clean["api_quota_consumed"] is not None and not clean["api_quota_unit"]:
                        clean["api_quota_consumed"] = None
                    clean.update(completed_at=when, operation_type=label(data.get("operation_type")) or "unknown",
                                 succeeded=int(data["succeeded"]))
                    clean["source_metadata"] = log_metadata(data)
                    key = source_key("usage", log, identity)
                    sha = digest(json.dumps(clean, sort_keys=True).encode())
                    plans.append({"category": "usage", "key": key, "sha": sha, "data": clean})
            finally:
                conn.close()
        except (sqlite3.Error, ValueError):
            raise ServiceError(400, "legacy_log_invalid", "桌面日志数据库无法读取") from None
    else:
        issues.append("日志数据库不存在")
    if (digest(index.read_bytes()) if index.exists() else None) != index_digest:
        raise ServiceError(409, "preview_changed", "检查期间历史索引发生变化，请重试")
    if (file_hash(log) if log.exists() else None) != log_digest:
        raise ServiceError(409, "preview_changed", "检查期间日志发生变化，请重试")
    token = digest(json.dumps(fingerprints, sort_keys=True).encode())
    return {"fingerprint": token, "history": sum(p["category"] == "history" for p in plans),
            "usage": sum(p["category"] == "usage" for p in plans), "issues": issues,
            "unknown_fields": sorted(unknown)}, plans


def primary_admin(db) -> str:
    with db.connection() as conn:
        row = conn.execute("SELECT id FROM users WHERE role='admin' ORDER BY created_at, rowid LIMIT 1").fetchone()
    if not row:
        raise ServiceError(409, "admin_missing", "管理员尚未初始化")
    return row["id"]


def import_plans(report: dict, plans: list[dict], expected: str, owner: str, assets) -> dict:
    """Import into Web storage only. Each ledger entry and target record commit together."""
    if not expected or expected != report["fingerprint"]:
        raise ServiceError(409, "preview_changed", "源数据已变化，请重新预览")
    if owner != primary_admin(assets.db):
        raise ServiceError(403, "forbidden", "仅初始管理员可导入桌面数据")
    result = {"history": 0, "usage": 0, "skipped": 0, "conflicts": []}
    for plan in plans:
        target = str(uuid5(NAMESPACE_URL, "nb-web-legacy:" + plan["key"]))
        with assets.db.transaction() as conn:
            existing = conn.execute("SELECT * FROM legacy_imports WHERE source_key=?", (plan["key"],)).fetchone()
            if existing:
                if existing["source_sha256"] != plan["sha"] or existing["owner_id"] != owner:
                    result["conflicts"].append(plan["key"])
                else:
                    result["skipped"] += 1
                continue
            if plan["category"] == "history":
                raw = plan["path"].read_bytes()
                if digest(raw) != plan["file_sha"]:
                    raise ServiceError(409, "preview_changed", "图片已变化，请重新预览")
                data, width, height = normalize_image(raw, assets.settings)
                path = assets.path(owner, target, "image/png")
                path.parent.mkdir(parents=True, exist_ok=True)
                sha = digest(data)
                try:
                    with path.open("xb") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                except FileExistsError:
                    # An interrupted import may have written the Web copy before committing.
                    if file_hash(path) != sha:
                        raise ServiceError(409, "import_conflict", "Web 图片标识冲突") from None
                conn.execute("""INSERT INTO assets
                    (id, owner_id, kind, width, height, size_bytes, sha256, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (target, owner, "upload" if plan["metadata"]["mode"] == "source" else "result",
                     width, height, len(data), sha, plan["time"]))
                conn.execute("INSERT INTO history_metadata VALUES (?, ?)",
                             (target, json.dumps(plan["metadata"], ensure_ascii=False)))
            else:
                d = plan["data"]
                conn.execute("""INSERT INTO imported_usage
                    (id, owner_id, completed_at, operation_type, succeeded, duration_seconds, provider_origin,
                     actual_cost, actual_currency, actual_cost_cny, estimated_cost_cny, quota_consumed,
                     quota_unit, quota_currency, source_metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (target, owner, d["completed_at"], d["operation_type"], d["succeeded"], d["duration_seconds"],
                     d["provider_origin"], d["actual_cost"], d["actual_cost_currency"], d["actual_cost_cny"],
                     d["estimated_cost_cny"], d["api_quota_consumed"], d["api_quota_unit"], d["api_quota_currency"],
                     json.dumps(d["source_metadata"], ensure_ascii=False)))
            conn.execute("INSERT INTO legacy_imports VALUES (?, ?, ?, ?, ?, ?)",
                         (plan["key"], plan["category"], owner, plan["sha"], target, int(time.time())))
            result[plan["category"]] += 1
    verified = {"history": 0, "usage": 0}
    failures = []
    with assets.db.connection() as conn:
        for plan in plans:
            row = conn.execute("SELECT * FROM legacy_imports WHERE source_key=?", (plan["key"],)).fetchone()
            if not row or row["owner_id"] != owner or row["source_sha256"] != plan["sha"]:
                failures.append(plan["key"])
                continue
            if plan["category"] == "history":
                asset = conn.execute("SELECT sha256 FROM assets WHERE id=? AND owner_id=?",
                                     (row["target_id"], owner)).fetchone()
                path = assets.path(owner, row["target_id"], "image/png")
                valid = asset is not None and path.is_file() and file_hash(path) == asset["sha256"]
            else:
                valid = conn.execute("SELECT 1 FROM imported_usage WHERE id=? AND owner_id=?",
                                     (row["target_id"], owner)).fetchone() is not None
            if valid:
                verified[plan["category"]] += 1
            else:
                failures.append(plan["key"])
    result.update(verified=verified, verification_failures=failures, expected=len(plans))
    with assets.db.transaction() as conn:
        conn.execute("""INSERT INTO legacy_batches
            (owner_id, fingerprint, report_json, result_json, imported_at) VALUES (?, ?, ?, ?, ?)""",
            (owner, expected, json.dumps(report, ensure_ascii=False), json.dumps(result), int(time.time())))
    return result


if __name__ == "__main__":
    # Read-only inspection without starting the Web service or creating a database.
    from webapp.backend.generation_settings import GenerationSettings
    print(json.dumps(inspect(*sources(), GenerationSettings())[0], ensure_ascii=False, indent=2))

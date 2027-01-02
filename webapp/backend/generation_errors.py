"""Admin projection of terminal failures. Never return raw request, usage or exceptions."""

import re
from datetime import date, datetime

from webapp.backend.credits import BEIJING
from webapp.backend.errors import ServiceError


ERRORS = {
    "provider_unconfigured": ("服务配置", "服务配置不可用或已变更"),
    "worker_start_failed": ("启动", "无法启动执行进程"),
    "dispatch_rejected": ("发送检查", "任务未通过发送前检查"),
    "invalid_input": ("准备输入", "无法准备输入图片或标注"),
    "provider_dns_failed": ("网络连接", "服务域名解析失败"),
    "provider_address_blocked": ("网络连接", "服务地址未通过安全检查"),
    "api_connection_error": ("网络连接", "无法连接上游"),
    "api_timeout": ("上游请求", "请求超时"),
    "api_rate_limited": ("上游请求", "请求受限"),
    "api_unauthorized": ("上游请求", "认证失败"),
    "api_forbidden": ("上游请求", "上游拒绝访问"),
    "api_not_found": ("上游请求", "接口或模型不存在"),
    "api_error": ("上游请求", "上游请求异常"),
    "invalid_response": ("解析响应", "响应格式异常或缺少图片"),
    "download_failed": ("图片下载", "结果下载失败"),
    "invalid_result": ("校验结果", "结果图片无效"),
    "save_failed": ("保存结果", "图片保存失败"),
    "settlement_failed": ("费用结算", "扣费校验失败"),
    "database_failed": ("结果入库", "保存结果事务失败"),
    "job_timeout": ("任务执行", "超过任务时限"),
    "worker_stopped": ("任务执行", "服务停止"),
    "worker_failed": ("任务执行", "执行进程异常"),
    "unknown": ("未知", "其他异常"),
}


def safe_identifier(value, secret="", *, model=False):
    if not isinstance(value, str) or (secret and secret in value):
        return None
    if re.search(r"sk-|bearer|password|cookie|token|secret|api[-_]?key|base64", value, re.I):
        return None
    pattern = (r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}" if model else
               r"(?:(?:req(?:uest)?|chatcmpl)[-_][A-Za-z0-9_-]{1,88}|[A-Fa-f0-9-]{16,64}|[0-9]{12,20}[a-zA-Z0-9]{1,60})")
    return value if re.fullmatch(pattern, value, re.I | re.ASCII) else None


def error_report(db, start: date | None, end: date | None, user: str, job_id: str, error: str, offset: int):
    if (start and end and start > end) or (error and error not in ERRORS) or any(
            day and day.year < 1971 for day in (start, end)):
        raise ServiceError(422, "invalid_filter", "请检查日期范围和错误类型")
    where = ["j.status IN ('failed','timed_out')",
             """CASE WHEN json_valid(j.request_json) THEN json_extract(j.request_json,'$.mode') END
                IN ('text_to_image','image_to_image','inpaint','upscale')"""]
    args = []
    for day, op, delta in ((start, ">=", 0), (end, "<", 86400)):
        if day:
            where.append("j.finished_at " + op + " ?")
            args.append(int(datetime.combine(day, datetime.min.time(), BEIJING).timestamp()) + delta)
    if user.strip():
        where.append("(u.username=? COLLATE NOCASE OR j.owner_id=?)")
        args.extend([user.strip()] * 2)
    if job_id.strip():
        where.append("j.id=?")
        args.append(job_id.strip())
    if error:
        if error == "unknown":
            known = [key for key in ERRORS if key != "unknown"]
            where.append("COALESCE(j.error_code,'') NOT IN (" + ",".join("?" for _ in known) + ")")
            args.extend(known)
        else:
            where.append("j.error_code=?")
            args.append(error)
    with db.connection() as conn:
        rows = conn.execute(f"""SELECT j.id,j.owner_id,u.username,j.started_at,j.finished_at,
            j.request_model,j.upstream_ms,j.upstream_status,j.upstream_id,j.error_code,
            CASE WHEN j.dispatched_at IS NULL THEN '未发送'
                 WHEN json_valid(j.usage_json) THEN
                    CASE WHEN CAST(json_extract(j.usage_json,'$.actual_cost_cny') AS REAL)>0
                           OR CAST(json_extract(j.usage_json,'$.actual_cost') AS REAL)>0
                         THEN '上游已报告实际费用'
                         WHEN CAST(json_extract(j.usage_json,'$.quota_consumed') AS REAL)>0
                         THEN '上游已报告额度消耗'
                         ELSE '未知' END
                 ELSE '未知' END AS upstream_billing,
            json_extract(j.request_json,'$.mode') AS mode,
            json_extract(j.request_json,'$.resolution') AS resolution,
            CASE WHEN r.charge_id IS NOT NULL THEN '已退款' WHEN l.id IS NOT NULL THEN '已扣费'
                 WHEN c.job_id IS NOT NULL THEN '未扣费（预留已释放）' ELSE '无扣费记录' END AS billing
            FROM generation_jobs j JOIN users u ON j.owner_id=u.id
            LEFT JOIN job_credit c ON c.job_id=j.id
            LEFT JOIN credit_ledger l ON l.job_id=j.id AND l.user_id=j.owner_id AND l.kind='generation'
            LEFT JOIN credit_refunds r ON r.charge_id=l.id
            WHERE {' AND '.join(where)} ORDER BY j.finished_at DESC,j.id DESC LIMIT 31 OFFSET ?""",
            (*args, offset)).fetchall()
    items = []
    for row in rows[:30]:
        item = dict(row)
        code = item["error_code"] if item["error_code"] in ERRORS else "unknown"
        stage, message = ERRORS[code]
        item.update(error_code=code, stage=stage, message=message,
                    request_model=safe_identifier(row["request_model"], model=True),
                    upstream_id=safe_identifier(row["upstream_id"]),
                    resolution=row["resolution"] if row["resolution"] in ("1K","2K","4K") else None,
                    retries=0)
        items.append(item)
    return {"items": items, "more": len(rows) > 30,
            "types": {code: info[1] for code, info in ERRORS.items()}}

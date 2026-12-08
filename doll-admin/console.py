"""Read-only console views and validated CSV inspection."""
import asyncio
import csv
import io
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, UploadFile, File

import db
import providers_store as pv

router = APIRouter(prefix="/api/console")


def valid_mac(raw):
    return bool(re.fullmatch(r"[0-9A-F]{12}", db.normalize_mac(str(raw or ""))))


def inspect_csv(content):
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(413, "CSV 最大为 2 MB")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, "CSV 需使用 UTF-8 编码")
    try:
        reader = csv.DictReader(io.StringIO(text), strict=True)
        if not reader.fieldnames:
            raise HTTPException(400, "CSV 没有表头")
        fields = [str(x).strip().lower() for x in reader.fieldnames]
        if len(set(fields)) != len(fields) or not {"mac", "role_group"}.issubset(fields):
            raise HTTPException(400, "表头需包含唯一的 mac 和 role_group 列")
        reader.fieldnames = fields
        rows, seen = [], set()
        for line, row in enumerate(reader, 2):
            if line > 5001:
                raise HTTPException(413, "每次最多导入 5000 行")
            mac = db.normalize_mac(row.get("mac") or "")
            role = (row.get("role_group") or "").strip()
            reason = None
            if None in row:
                reason = "列数超出表头"
            elif not valid_mac(mac):
                reason = "MAC 需为 12 位十六进制"
            elif mac in seen:
                reason = "文件内 MAC 重复"
            elif not role:
                reason = "角色组不能为空"
            elif any(len(str(row.get(k) or "")) > n for k, n in (
                ("role_group", 120), ("batch_no", 120), ("notes", 2000), ("display_name", 120)
            )):
                reason = "字段过长"
            seen.add(mac)
            rows.append({
                "line": line, "mac": mac, "role_group": role,
                "batch_no": (row.get("batch_no") or "").strip(),
                "notes": (row.get("notes") or "").strip(),
                "display_name": (row.get("display_name") or "").strip(),
                "reason": reason,
            })
        return rows
    except csv.Error:
        raise HTTPException(400, "CSV 格式不正确，请检查引号与分隔符")


@router.post("/import-preview")
async def import_preview(file: UploadFile = File(...)):
    rows = inspect_csv(await file.read(2 * 1024 * 1024 + 1))
    roles = {r["name"] for r in db.list_role_groups()}
    existing = {d["mac"] for d in db.list_devices()}
    preview = [{**row, "existing": row["mac"] in existing,
                "missing_role": row["role_group"] not in roles} for row in rows[:200]]
    return {
        "total": len(rows), "valid": sum(not r["reason"] for r in rows),
        "invalid": sum(bool(r["reason"]) for r in rows),
        "existing": sum(r["mac"] in existing and not r["reason"] for r in rows),
        "missing_roles": sorted({r["role_group"] for r in rows
                                 if not r["reason"] and r["role_group"] not in roles}),
        "preview": preview, "preview_limit": 200,
    }


@router.get("/devices")
async def devices(q: str = "", role_group_id: int = 0, state: str = "",
                  page: int = Query(1, ge=1), size: int = Query(12, ge=1, le=100)):
    where, params = [], []
    if q:
        where.append("(d.mac LIKE ? OR d.display_name LIKE ? OR d.batch_no LIKE ? OR d.notes LIKE ?)")
        params += [f"%{q[:200]}%"] * 4
    if role_group_id:
        where.append("d.role_group_id=?")
        params.append(role_group_id)
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=db.ONLINE_WINDOW_SEC)).strftime(
        "%Y-%m-%d %H:%M:%S")
    states = {
        "recent": ("d.last_seen_at>=?", [cutoff]),
        "inactive": ("(d.last_seen_at IS NULL OR d.last_seen_at<?)", [cutoff]),
        "unbound": ("d.role_group_id IS NULL", []),
        "never": ("d.last_seen_at IS NULL", []),
    }
    if state:
        if state not in states:
            raise HTTPException(400, "未知设备筛选状态")
        clause, values = states[state]
        where.append(clause)
        params += values
    clause = " WHERE " + " AND ".join(where) if where else ""
    conn = db.get_conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM devices d" + clause, params).fetchone()[0]
        rows = conn.execute(
            "SELECT d.*,rg.name role_group_name,rg.display_name role_group_display "
            "FROM devices d LEFT JOIN role_groups rg ON rg.id=d.role_group_id" + clause +
            " ORDER BY d.id DESC LIMIT ? OFFSET ?", params + [size, (page - 1) * size],
        ).fetchall()
        items = [dict(row) for row in rows]
        for item in items:
            item["mac_fmt"] = db.fmt_mac(item["mac"])
            item["online"] = db.is_online(item.get("last_seen_at"))
        return {"items": items, "total": total, "page": page, "size": size,
                "online_window_sec": db.ONLINE_WINDOW_SEC}
    finally:
        conn.close()


@router.get("/overview")
async def overview():
    stats = db.stats()
    roles = db.list_role_groups()
    devices = db.list_devices()
    days = [(datetime.now(timezone.utc) - timedelta(days=i)).strftime("%Y-%m-%d")
            for i in reversed(range(7))]
    registrations = [{"date": day, "count": sum(
        str(d["created_at"]).startswith(day) for d in devices)} for day in days]
    settings = db.all_settings()
    default = db.get_default_role_group()
    issues = []
    unbound = stats["devices"] - stats["bound"]
    if unbound:
        issues.append({"title": f"{unbound} 台设备尚未绑定角色", "page": "devices",
                       "detail": "绑定后才会解析到指定角色。", "level": "warning"})
    empty = stats["unconfigured_role_groups"]
    if empty:
        issues.append({"title": f"{empty} 个角色没有人格提示词", "page": "roles",
                       "detail": "补齐配置后再启用。", "level": "warning"})
    pending = [r for r in roles if r.get("latest_version")
               and (r.get("published_version") or 0) < r["latest_version"]]
    if pending:
        names = "、".join((r.get("display_name") or r["name"]) for r in pending[:3])
        issues.append({"title": f"{len(pending)} 个角色有未发布的修改", "page": "releases",
                       "detail": f"{names}{' 等' if len(pending) > 3 else ''}：配置已保存但线上仍跑旧版本。",
                       "level": "warning"})
    issues.append({"title": "近期连接不是实时在线", "page": "diagnostics",
                   "detail": "未接入终端心跳；长连接可能超出统计窗口。", "level": "info"})
    return {
        "stats": stats, "registrations": registrations,
        "roles": roles, "recent_devices": devices[:5],
        "default_role": default["name"] if default else None,
        "default_explicit": bool(settings.get(db.SETTING_DEFAULT_RG)),
        "issues": issues, "generated_at": db._now(),
    }


def deployment():
    path = Path(os.environ.get("DOLL_NGINX_CONFIG", "/deployment/doll-admin.conf"))
    port = None
    secure = False
    try:
        text = path.read_text()
        match = re.search(r"location\s+/xiaozhi/v1/\s*\{[^}]*"
                          r"proxy_pass\s+http://127\.0\.0\.1:(\d+)", text)
        port = int(match.group(1)) if match else None
        if port is not None:
            # TLS is terminated by the nginx server block that owns this location.
            head = text[:match.start()]
            idx = head.rfind("server {")
            block = head[idx:] if idx >= 0 else head
            secure = bool(re.search(r"listen\s+\d+\s+ssl", block))
    except OSError:
        pass
    host = os.environ.get("DOLL_PUBLIC_HOST", "118.89.156.114")
    return {
        "route": "realtime" if port == 8005 else "pipeline" if port == 8001 else "unknown",
        "upstream_port": port, "source_available": port is not None,
        "source": str(path),
        "websocket_url": f"{'wss' if secure else 'ws'}://{host}/xiaozhi/v1/",
        "legacy_websocket_url": f"ws://{host}/xiaozhi/v1/",
        "tls_certificate": "self-signed" if secure else None,
        "ota_url": f"http://{host}/xiaozhi/ota/",
        "admin_url": f"https://{host}/doll-admin/",
    }


@router.get("/deployment")
async def deployment_view():
    return deployment()


async def tcp_check(host, port, title):
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 1.5)
        writer.close()
        await writer.wait_closed()
        return {"name": title, "status": "reachable", "detail": "端口可达"}
    except (OSError, asyncio.TimeoutError):
        return {"name": title, "status": "unreachable", "detail": "端口不可达或连接超时"}


@router.get("/services")
async def services():
    results = await asyncio.gather(
        tcp_check("xiaozhi-esp32-server", 8001, "传统语音服务"),
        tcp_check("xiaozhi-esp32-server", 8003, "OTA / 视觉服务"),
    )
    items = [{"name": "管理后台", "status": "reachable", "detail": "本次请求正常返回"},
             *results]
    return {"items": items, "checked_at": db._now()}


@router.get("/resolve-preview")
async def resolve_preview(device_id: str = ""):
    if not valid_mac(device_id):
        raise HTTPException(400, "请输入有效的 12 位 MAC")
    mac = db.normalize_mac(device_id)
    device = db.get_device_by_mac(mac)
    role = db.get_role_group(device["role_group_id"]) if device and device["role_group_id"] else None
    default = db.get_default_role_group()
    released = db._release_payload_for(role["id"], device["id"]) if role else None
    effective = (db._payload_to_role(released["payload"], role) if released
                 else db._rg_payload(role) if role else None)
    return {
        "mac": db.fmt_mac(mac), "registered": bool(device), "resolved": bool(role),
        "role_group": effective,
        "release": ({"status": released["status"], "version": released["version"]}
                    if released else None),
        "would_auto_bind": not device and bool(default),
        "default_role": default["name"] if default else None,
        "read_only": True,
        "note": "仅预览：未登记设备、未绑定角色，也未刷新连接时间。",
    }


@router.get("/audit")
async def audit(q: str = "", status: str = "", page: int = Query(1, ge=1),
                size: int = Query(20, ge=1, le=100)):
    where, values = [], []
    if q:
        where.append("(path LIKE ? OR method LIKE ?)")
        values += [f"%{q[:100]}%"] * 2
    if status == "success":
        where.append("status_code<400")
    elif status == "failure":
        where.append("status_code>=400")
    elif status:
        raise HTTPException(400, "未知审计状态")
    clause = " WHERE " + " AND ".join(where) if where else ""
    conn = db.get_conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM admin_audit" + clause, values).fetchone()[0]
        rows = conn.execute("SELECT * FROM admin_audit" + clause +
                            " ORDER BY id DESC LIMIT ? OFFSET ?",
                            values + [size, (page - 1) * size]).fetchall()
        return {"items": [dict(row) for row in rows], "total": total,
                "page": page, "size": size}
    finally:
        conn.close()

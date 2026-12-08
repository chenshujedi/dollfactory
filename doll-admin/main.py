"""
玩偶 AI 管理后台 · FastAPI 服务
- 角色组 CRUD / 设备 CSV 导入 / MAC→角色组 解析接口
- 单人密码狗：单密码 + Session Cookie
- 仅供本机/内网访问（不要暴露公网）
"""
import os
import io
import csv
import json
import difflib
import secrets
import time
from datetime import datetime, timezone

from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

import db
import sync_server  # 反向同步：后台 DB -> xiaozhi 服务端本地镜像
import providers_store as pv  # 商用 API 档案：读写服务端 data/api_providers.yaml
import templates as tpl  # 角色模板库
import console

ADMIN_PASSWORD = os.environ["DOLL_ADMIN_PASSWORD"]
COOKIE_PATH = os.environ.get("DOLL_ADMIN_COOKIE_PATH", "/doll-admin/")
COOKIE_SECURE = os.environ.get("DOLL_ADMIN_COOKIE_SECURE", "true").lower() == "true"
SESSION_TTL = int(os.environ.get("DOLL_ADMIN_SESSION_TTL", "43200"))  # 12h
SESSIONS = {}  # token -> expiry_ts

db.init_db()


def _auto_sync_server_json() -> None:
    """后台角色/设备变更后，best-effort 把配置回写为本地镜像。
    任何异常都不影响后台自身 API（反向同步失败只记日志）。"""
    try:
        sync_server.sync_server_json()
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 反向同步本地镜像失败(非阻塞): {e}")

app = FastAPI(title="玩偶AI管理后台", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(console.router)
app.mount("/assets", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")),
          name="assets")

INDEX_PATH = os.path.join(os.path.dirname(__file__), "static", "console.html")


async def json_body(request: Request):
    try:
        return await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "JSON 格式不正确")


def text_value(data, key):
    value = data.get(key, "")
    if not isinstance(value, str):
        raise HTTPException(400, f"{key} 应为文本")
    return value.strip()


# ---------------- auth ----------------
def _valid_session(token: str) -> bool:
    exp = SESSIONS.get(token)
    if not exp:
        return False
    if exp < time.time():
        SESSIONS.pop(token, None)
        return False
    return True


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    root_path = request.scope.get("root_path", "")
    if root_path and path.startswith(root_path + "/"):
        path = path[len(root_path):]
    writing = request.method not in ("GET", "HEAD", "OPTIONS")
    # Reject cross-site writes even when a browser carries a valid session.
    if writing:
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            db.record_audit(request.method, path, 403)
            return JSONResponse(status_code=403, content={"error": "Origin rejected"})
    if path.startswith("/api/") and path not in (
        "/api/login",
        "/api/health",
        "/api/resolve",
    ):
        token = request.cookies.get("doll_admin")
        if not _valid_session(token or ""):
            return JSONResponse(status_code=401, content={"error": "未登录或会话已过期"})
    response = await call_next(request)
    if writing and path.startswith("/api/") and path != "/api/resolve":
        try:
            db.record_audit(request.method, path, response.status_code)
        except Exception:
            print("[warn] 管理操作审计记录失败")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'"
    )
    if path.startswith("/api/") or path == "/":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.post("/api/login")
async def login(request: Request):
    body = await json_body(request)
    pw = body.get("password", "") if isinstance(body, dict) else ""
    if not isinstance(pw, str):
        raise HTTPException(status_code=400, detail="密码格式不正确")
    if not secrets.compare_digest(pw.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")):
        raise HTTPException(status_code=401, detail="密码错误")
    token = secrets.token_hex(32)
    SESSIONS[token] = time.time() + SESSION_TTL
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        "doll_admin", token, httponly=True, secure=COOKIE_SECURE,
        samesite="strict", max_age=SESSION_TTL, path=COOKIE_PATH
    )
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    token = request.cookies.get("doll_admin")
    if token:
        SESSIONS.pop(token, None)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("doll_admin", path=COOKIE_PATH)
    return resp


@app.get("/api/me")
async def me(request: Request):
    token = request.cookies.get("doll_admin")
    return {"authenticated": _valid_session(token or "")}


# ---------------- role groups ----------------
def validate_role(data, current=None):
    if not isinstance(data, dict):
        raise HTTPException(400, "参数应为对象")
    limits = {"name": 120, "display_name": 120, "system_prompt": 12000,
              "greeting": 500, "tts_voice": 200, "llm_model": 200}
    for field, limit in limits.items():
        if field in data and (not isinstance(data[field], str) or len(data[field]) > limit):
            raise HTTPException(400, f"{field} 应为不超过 {limit} 字的文本")
    if "status" in data and data["status"] not in db.RG_STATUSES:
        raise HTTPException(400, "角色状态不合法")
    if "rag_enabled" in data and data["rag_enabled"] not in (True, False, 0, 1):
        raise HTTPException(400, "rag_enabled 应为布尔值")
    merged = {**(current or {}), **data}
    if merged.get("status") == "active" and not (merged.get("system_prompt") or "").strip():
        raise HTTPException(400, "启用前请先填写人格提示词")


@app.get("/api/role-groups")
async def api_list_rg():
    return db.list_role_groups()


@app.post("/api/role-groups")
async def api_create_rg(request: Request):
    data = await json_body(request)
    validate_role(data)
    name = (data.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 必填")
    if db.get_role_group_by_name(name):
        raise HTTPException(status_code=400, detail=f"角色组 {name} 已存在")
    data["name"] = name
    rg = db.create_role_group(data, revision_reason="新建角色")
    _auto_sync_server_json()
    return rg


@app.put("/api/role-groups/{rg_id}")
async def api_update_rg(rg_id: int, request: Request):
    data = await json_body(request)
    current = db.get_role_group(rg_id)
    if not current:
        raise HTTPException(status_code=404, detail="角色组不存在")
    validate_role(data, current)
    rg = db.update_role_group(rg_id, data, revision_reason="编辑保存")
    _auto_sync_server_json()
    return rg


@app.delete("/api/role-groups/{rg_id}")
async def api_delete_rg(rg_id: int):
    role = db.get_role_group(rg_id)
    if not role:
        raise HTTPException(404, "角色组不存在")
    if any(d["role_group_id"] == rg_id for d in db.list_devices()):
        raise HTTPException(409, "该角色仍有绑定设备，请先改绑")
    default = db.get_default_role_group()
    if default and default["id"] == rg_id:
        raise HTTPException(409, "默认角色不能直接删除，请先调整默认角色")
    db.delete_role_group(rg_id)
    _auto_sync_server_json()
    return {"ok": True}


@app.get("/api/role-groups/{rg_id}/revisions")
async def role_revisions(rg_id: int):
    if not db.get_role_group(rg_id):
        raise HTTPException(404, "角色不存在")
    return db.list_role_revisions(rg_id)


@app.get("/api/role-groups/{rg_id}/revisions/{revision_id}")
async def role_revision(rg_id: int, revision_id: int):
    revision = db.get_role_revision(rg_id, revision_id)
    if not revision:
        raise HTTPException(404, "版本不存在")
    return revision


@app.post("/api/role-groups/{rg_id}/revisions/{revision_id}/restore")
async def restore_role_revision(rg_id: int, revision_id: int):
    revision = db.get_role_revision(rg_id, revision_id)
    if not revision:
        raise HTTPException(404, "版本不存在")
    validate_role(revision["payload"], db.get_role_group(rg_id))
    result = db.update_role_group(rg_id, revision["payload"],
                                  revision_reason=f"恢复至 v{revision['version']}")
    _auto_sync_server_json()
    return result


# ---------------- devices ----------------
@app.get("/api/devices")
async def api_list_devices(role_group_id: int = None, q: str = None):
    return db.list_devices(role_group_id=role_group_id, q=q)


@app.post("/api/devices")
async def api_create_device(request: Request):
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(400, "参数应为对象")
    mac = db.normalize_mac(text_value(data, "mac"))
    if not console.valid_mac(mac):
        raise HTTPException(status_code=400, detail="MAC 需为 12 位十六进制")
    for field, limit in (("display_name", 120), ("batch_no", 120), ("notes", 2000)):
        if not isinstance(data.get(field, ""), str) or len(data.get(field, "")) > limit:
            raise HTTPException(400, f"{field} 格式不正确或过长")
    rg_name = text_value(data, "role_group")
    rg = db.get_role_group_by_name(rg_name) if rg_name else None
    if not rg:
        raise HTTPException(status_code=400, detail=f"角色组 {rg_name} 不存在")
    dev = db.upsert_device(mac, rg["id"], data.get("batch_no", ""), data.get("notes", ""),
                           display_name=data.get("display_name"))
    _auto_sync_server_json()
    return dev


@app.put("/api/devices/{device_id}")
async def api_update_device(device_id: int, request: Request):
    """改绑角色组 / 改批次备注（无需先删再建）。"""
    if not db.get_device(device_id):
        raise HTTPException(status_code=404, detail="设备不存在")
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="body 应为参数对象")
    payload = {}
    for field, limit in (("display_name", 120), ("batch_no", 120), ("notes", 2000)):
        if field in data and (not isinstance(data[field], str) or len(data[field]) > limit):
            raise HTTPException(400, f"{field} 格式不正确或过长")
    if "display_name" in data:
        payload["display_name"] = data["display_name"]
    if "role_group" in data:
        rg_name = text_value(data, "role_group")
        if rg_name:
            rg = db.get_role_group_by_name(rg_name)
            if not rg:
                raise HTTPException(status_code=400, detail=f"角色组 {rg_name} 不存在")
            payload["role_group_id"] = rg["id"]
        else:
            payload["role_group_id"] = None  # 传空 = 解绑
    if "batch_no" in data:
        payload["batch_no"] = data.get("batch_no") or ""
    if "notes" in data:
        payload["notes"] = data.get("notes") or ""
    if not payload:
        raise HTTPException(status_code=400, detail="无可更新字段")
    dev = db.update_device(device_id, payload)
    _auto_sync_server_json()
    return dev


@app.post("/api/devices/bulk-bind")
async def bulk_bind(request: Request):
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(400, "参数应为对象")
    ids = data.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 200 or any(
        not isinstance(i, int) or isinstance(i, bool) or i <= 0 for i in ids
    ):
        raise HTTPException(400, "请选择 1 至 200 台设备")
    ids = list(set(ids))
    role = db.get_role_group_by_name(text_value(data, "role_group"))
    if not role:
        raise HTTPException(400, "角色不存在")
    conn = db.get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in ids)
        count = conn.execute(f"SELECT COUNT(*) FROM devices WHERE id IN ({placeholders})",
                             ids).fetchone()[0]
        if count != len(ids):
            raise HTTPException(404, "部分设备不存在，没有执行任何改绑")
        conn.execute(f"UPDATE devices SET role_group_id=?,updated_at=? "
                     f"WHERE id IN ({placeholders})", [role["id"], db._now(), *ids])
        conn.commit()
    finally:
        conn.close()
    _auto_sync_server_json()
    return {"ok": True, "updated": len(ids)}


@app.delete("/api/devices/{device_id}")
async def api_delete_device(device_id: int):
    if not db.get_device(device_id):
        raise HTTPException(404, "设备不存在")
    db.delete_device(device_id)
    _auto_sync_server_json()
    return {"ok": True}


# ---------------- settings ----------------
@app.get("/api/settings")
async def api_settings_get():
    s = db.all_settings()
    return {
        "default_role_group": s.get(db.SETTING_DEFAULT_RG, "") or "",
        "statuses": list(db.RG_STATUSES),
        "online_window_sec": db.ONLINE_WINDOW_SEC,
        "env_default_rg": db.DEFAULT_RG_NAME,
    }


@app.put("/api/settings")
async def api_settings_put(request: Request):
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="body 应为参数对象")
    if "default_role_group" in data:
        name = text_value(data, "default_role_group")
        if name and not db.get_role_group_by_name(name):
            raise HTTPException(status_code=400, detail=f"角色组 {name} 不存在")
        db.set_setting(db.SETTING_DEFAULT_RG, name)
    _auto_sync_server_json()
    return await api_settings_get()


@app.post("/api/devices/import")
async def api_import_csv(file: UploadFile = File(...), auto_create_groups: bool = Form(True)):
    rows = console.inspect_csv(await file.read(2 * 1024 * 1024 + 1))
    imported, created_groups, errors = 0, [], []
    for row in rows:
        mac, rg_name = row["mac"], row["role_group"]
        if row["reason"]:
            errors.append({"line": row["line"], "mac": mac, "reason": row["reason"]})
            continue
        rg = db.get_role_group_by_name(rg_name)
        if not rg:
            if auto_create_groups:
                rg = db.create_role_group(
                    {"name": rg_name, "display_name": rg_name, "status": "draft", "system_prompt": ""},
                    revision_reason="CSV 自动创建草稿",
                )
                created_groups.append(rg_name)
            else:
                errors.append({"line": row["line"], "mac": mac, "reason": f"角色组 {rg_name} 不存在"})
                continue
        db.upsert_device(mac, rg["id"], row["batch_no"], row["notes"],
                         display_name=row["display_name"] or None)
        imported += 1
    _auto_sync_server_json()
    return {
        "total_rows": imported + len(errors),
        "imported": imported,
        "created_groups": created_groups,
        "errors": errors,
    }


@app.get("/api/devices/export")
async def api_export_csv():
    rows = db.list_devices()
    out = io.StringIO()
    w = csv.writer(out)
    def cell(value):
        value = str(value or "")
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value

    w.writerow(["mac", "role_group", "batch_no", "notes", "status", "last_seen_at", "display_name"])
    for r in rows:
        w.writerow([cell(r.get(k)) for k in ("mac", "role_group_name", "batch_no", "notes",
                                            "status", "last_seen_at", "display_name")])
    return PlainTextResponse(out.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=devices.csv"})


# ---------------- resolve (供 xiaozhi 服务端调用，无需登录) ----------------
@app.get("/api/resolve")
async def api_resolve(device_id: str = ""):
    return db.resolve(device_id)


@app.get("/api/resolve-test")
async def api_resolve_test(device_id: str = ""):
    return db.resolve(device_id)


@app.post("/api/sync-server-json")
async def api_sync_server_json():
    """手动触发反向同步：把后台默认角色组回写为 xiaozhi 服务端本地镜像。"""
    try:
        m = sync_server.sync_server_json()
        return {"ok": True, "default_role_group": m["*"].get("name")}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/stats")
async def api_stats():
    return db.stats()


# ---------------- providers (商用 API 档案，热切换) ----------------
@app.get("/api/providers")
async def api_providers_get():
    """整份档案（敏感字段打码）+ 服务端路径。"""
    doc = pv.load_raw()
    return {"path": pv.PROVIDERS_YAML, "doc": pv.mask_doc(doc)}


@app.put("/api/providers/{kind_url}/{name}")
async def api_providers_upsert(kind_url: str, name: str, request: Request):
    if kind_url not in pv.PROFILE_KINDS:
        raise HTTPException(status_code=400, detail=f"未知类别 {kind_url}")
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="body 应为参数对象")
    try:
        return pv.upsert_profile(kind_url, name.strip(), data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/providers/{kind_url}/{name}")
async def api_providers_delete(kind_url: str, name: str):
    try:
        pv.delete_profile(kind_url, name)
        return {"ok": True}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/providers/{kind_url}/{name}/activate")
async def api_providers_activate(kind_url: str, name: str):
    try:
        r = pv.activate_profile(kind_url, name)
        return {"ok": True, **r,
                "note": "已写入档案文件；服务端≤5秒内自动生效，仅影响新建连接"}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/providers-misc")
async def api_providers_misc_get():
    return pv.get_misc()


@app.put("/api/providers-misc")
async def api_providers_misc_put(request: Request):
    data = await json_body(request)
    if not isinstance(data, dict) or any(
        value is not None and not isinstance(value, dict)
        for value in (data.get("openviking"), data.get("plugins"))
    ):
        raise HTTPException(400, "高级配置应为 JSON 对象")
    return pv.set_misc(data.get("openviking"), data.get("plugins"))


# ---------------- templates（角色模板库） ----------------
@app.get("/api/templates")
async def api_templates():
    return {"items": tpl.public_list()}


@app.post("/api/role-groups/from-template")
async def api_role_from_template(request: Request):
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(400, "参数应为对象")
    template = tpl.get_template(str(data.get("template") or ""))
    if not template:
        raise HTTPException(400, "模板不存在")
    name = text_value(data, "name")
    if not name:
        raise HTTPException(400, "角色标识必填")
    if len(name) > 120:
        raise HTTPException(400, "角色标识过长")
    if db.get_role_group_by_name(name):
        raise HTTPException(400, f"角色组 {name} 已存在")
    display_name = text_value(data, "display_name") or template["display_name"]
    rg = db.create_role_group(
        {
            "name": name,
            "display_name": display_name[:120],
            "system_prompt": template["system_prompt"],
            "greeting": template["greeting"],
            "status": "draft",
            "rag_enabled": False,
        },
        revision_reason=f"从模板创建：{template['name']}",
    )
    release = db.create_release(rg["id"], note=f"模板草稿：{template['name']}")
    _auto_sync_server_json()
    return {"role_group": rg, "release": release, "template": template["id"]}


# ---------------- releases（发布单） ----------------
def _int_id(value, field, required=True):
    if value in (None, ""):
        if required:
            raise HTTPException(400, f"{field} 必填")
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise HTTPException(400, f"{field} 应为正整数")
    return value


def _release_or_404(release_id: int) -> dict:
    release = db.get_release(release_id)
    if not release:
        raise HTTPException(404, "发布单不存在")
    return release


@app.get("/api/releases")
async def api_releases(role_group_id: int = None):
    return db.list_releases(role_group_id)


@app.get("/api/releases/{release_id}")
async def api_release(release_id: int):
    return _release_or_404(release_id)


@app.post("/api/releases")
async def api_create_release(request: Request):
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(400, "参数应为对象")
    rg_id = _int_id(data.get("role_group_id"), "role_group_id")
    revision_id = _int_id(data.get("revision_id"), "revision_id", required=False)
    note = data.get("note") or ""
    if not isinstance(note, str) or len(note) > 500:
        raise HTTPException(400, "说明应为不超过 500 字的文本")
    try:
        release = db.create_release(rg_id, revision_id, note)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return release


@app.post("/api/releases/{release_id}/canary")
async def api_release_canary(release_id: int, request: Request):
    data = await json_body(request)
    if not isinstance(data, dict):
        raise HTTPException(400, "参数应为对象")
    note = data.get("note") or ""
    if not isinstance(note, str) or len(note) > 500:
        raise HTTPException(400, "说明应为不超过 500 字的文本")
    ids = data.get("device_ids")
    try:
        if ids is None:
            macs = data.get("macs") or []
            if not isinstance(macs, list) or any(not isinstance(m, str) for m in macs):
                raise HTTPException(400, "macs 应为 MAC 文本列表")
            ids = db.ids_for_macs(macs)
        if not isinstance(ids, list) or any(
            not isinstance(i, int) or isinstance(i, bool) or i <= 0 for i in ids
        ):
            raise HTTPException(400, "device_ids 应为设备编号列表")
        if not 1 <= len(set(ids)) <= 500:
            raise HTTPException(400, "灰度设备需为 1 至 500 台")
        return db.set_canary(release_id, ids, note)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/releases/{release_id}/publish")
async def api_release_publish(release_id: int, request: Request):
    data = await json_body(request)
    note = (data or {}).get("note") if isinstance(data, dict) else None
    if note is not None and (not isinstance(note, str) or len(note) > 500):
        raise HTTPException(400, "说明应为不超过 500 字的文本")
    try:
        return db.publish_release(release_id, note)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/releases/{release_id}/cancel-canary")
async def api_release_cancel_canary(release_id: int):
    try:
        return db.cancel_canary(release_id)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/releases/{release_id}")
async def api_release_delete(release_id: int):
    try:
        db.delete_release(release_id)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ---------------- diff / impact ----------------
DIFF_FIELDS = (
    ("display_name", "展示名称", False),
    ("system_prompt", "人格提示词", True),
    ("greeting", "问候语", False),
    ("tts_voice", "音色", False),
    ("llm_model", "模型", False),
    ("rag_enabled", "知识检索", False),
    ("status", "配置状态", False),
)


@app.get("/api/role-groups/{rg_id}/diff")
async def api_role_diff(rg_id: int, from_id: int = Query(alias="from"), to_id: int = Query(alias="to")):
    if not db.get_role_group(rg_id):
        raise HTTPException(404, "角色不存在")
    left = db.get_role_revision(rg_id, from_id)
    right = db.get_role_revision(rg_id, to_id)
    if not left or not right:
        raise HTTPException(404, "版本不存在或不属于该角色")
    fields, changed = [], 0
    for key, label, is_text in DIFF_FIELDS:
        a = (left["payload"] or {}).get(key)
        b = (right["payload"] or {}).get(key)
        if key == "rag_enabled":
            a, b = bool(a), bool(b)
        same = (a or "") == (b or "") if not isinstance(a, bool) else a == b
        item = {"field": key, "label": label, "changed": not same,
                "old": a, "new": b}
        if not same:
            changed += 1
            if is_text:
                item["lines"] = list(difflib.unified_diff(
                    str(a or "").splitlines(), str(b or "").splitlines(),
                    fromfile=f"v{left['version']}", tofile=f"v{right['version']}",
                    lineterm="", n=2,
                ))
        fields.append(item)
    return {
        "role_group_id": rg_id,
        "from": {"revision_id": left["id"], "version": left["version"], "created_at": left["created_at"]},
        "to": {"revision_id": right["id"], "version": right["version"], "created_at": right["created_at"]},
        "changed_fields": changed,
        "fields": fields,
    }


@app.get("/api/role-groups/{rg_id}/impact")
async def api_role_impact(rg_id: int, revision_id: int = 0):
    rg = db.get_role_group(rg_id)
    if not rg:
        raise HTTPException(404, "角色不存在")
    devices = db.list_devices(role_group_id=rg_id)
    releases = db.list_releases(rg_id)
    active = next((r for r in releases if r["status"] == "active"), None)
    canary = next((r for r in releases if r["status"] == "canary"), None)
    latest = db.latest_revision(rg_id)
    target_version = None
    if revision_id:
        rev = db.get_role_revision(rg_id, revision_id)
        if not rev:
            raise HTTPException(404, "版本不存在")
        target_version = rev["version"]
    return {
        "role_group_id": rg_id,
        "role_group": rg["name"],
        "device_count": len(devices),
        "batches": sorted({d["batch_no"] for d in devices if d.get("batch_no")}),
        "published_version": active["version"] if active else None,
        "canary_version": canary["version"] if canary else None,
        "canary_device_count": canary["target_count"] if canary else 0,
        "latest_version": latest["version"] if latest else None,
        "target_version": target_version,
        "unpublished_changes": bool(
            latest and active and latest["version"] > active["version"]
        ) or (not active and bool(latest)),
        "note": "影响面按当前绑定该角色的设备统计；灰度只影响名单内设备。",
    }


# ---------------- static admin UI ----------------
@app.get("/", response_class=HTMLResponse)
async def index():
    with open(INDEX_PATH, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("DOLL_ADMIN_HOST", "0.0.0.0")
    port = int(os.environ.get("DOLL_ADMIN_PORT", "8787"))
    print(f"[doll-admin] 管理后台: http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")

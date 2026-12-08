"""
玩偶 AI 管理后台 · SQLite 数据层
角色组(role group) + 设备(MAC 绑定) + 系统设置 模型。
MAC 统一归一化：大写、去分隔符(: - 空格 .)，便于固件 device-id 任意格式匹配。

2026-09-03 修订：
- status 统一为 draft/active/archived 三态，带历史别名映射（published→active）
- 在线判定改为 last_seen_at 时间窗口（原 status='online' 一旦置位永不回落，语义错误）
- 新增 settings 表：后台可显式配置「陌生设备默认角色组」，取代 id 兜底的隐式行为
"""
import sqlite3
import os
import re
import json
import threading
from datetime import datetime, timezone

DB_PATH = os.environ.get("DOLL_ADMIN_DB", os.path.join(os.path.dirname(__file__), "doll_admin.db"))

# ---------------- 角色组状态（唯一合法集合） ----------------
RG_STATUSES = ("draft", "active", "archived")
# 历史遗留取值的等价映射（迁移与容错用）
_STATUS_ALIASES = {
    "published": "active",
    "publish": "active",
    "enabled": "active",
    "enable": "active",
    "on": "active",
    "disabled": "archived",
    "off": "archived",
}

# ---------------- 在线判定窗口 ----------------
# 设备在 ONLINE_WINDOW_SEC 秒内有 resolve 记录才算在线。
# 注意：resolve 是连接建立时触发，长连接期间不会刷新 last_seen_at，
# 因此窗口需显著大于典型单次会话时长；设备断开后最多滞后一个窗口显示为在线。
ONLINE_WINDOW_SEC = int(os.environ.get("DOLL_ADMIN_ONLINE_WINDOW", "3600"))

SETTING_DEFAULT_RG = "default_role_group"

SCHEMA = """
CREATE TABLE IF NOT EXISTS role_groups (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT UNIQUE NOT NULL,
    display_name  TEXT,
    system_prompt TEXT,
    greeting      TEXT,
    tts_voice     TEXT,
    llm_model     TEXT,
    rag_enabled   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'draft',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    mac           TEXT UNIQUE NOT NULL,
    display_name  TEXT,
    role_group_id INTEGER REFERENCES role_groups(id) ON DELETE SET NULL,
    batch_no      TEXT,
    notes         TEXT,
    status        TEXT NOT NULL DEFAULT 'unbound',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    last_seen_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_devices_mac ON devices(mac);
CREATE INDEX IF NOT EXISTS idx_devices_rg ON devices(role_group_id);
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS admin_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    status_code INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS role_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_group_id INTEGER NOT NULL REFERENCES role_groups(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    UNIQUE(role_group_id, version)
);
CREATE TABLE IF NOT EXISTS role_releases (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    role_group_id    INTEGER NOT NULL REFERENCES role_groups(id) ON DELETE CASCADE,
    revision_id      INTEGER NOT NULL REFERENCES role_revisions(id) ON DELETE CASCADE,
    status           TEXT NOT NULL DEFAULT 'draft',
    note             TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    published_at     TEXT,
    UNIQUE(role_group_id, revision_id)
);
CREATE INDEX IF NOT EXISTS idx_releases_role ON role_releases(role_group_id, status);
CREATE TABLE IF NOT EXISTS release_targets (
    release_id INTEGER NOT NULL REFERENCES role_releases(id) ON DELETE CASCADE,
    device_id  INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    PRIMARY KEY (release_id, device_id)
);
CREATE INDEX IF NOT EXISTS idx_targets_device ON release_targets(device_id);
"""

# 可重入锁：init_db() 持锁调用 migrate_statuses()，必须允许嵌套获取
_lock = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def normalize_mac(raw: str) -> str:
    if not raw:
        return ""
    s = raw.strip().upper()
    s = re.sub(r"[\s:\-\.]", "", s)
    return s


def fmt_mac(raw: str) -> str:
    """归一化 MAC → 冒号分组显示（44:1B:F6:87:E5:B8）。非标准长度原样返回。"""
    s = (raw or "").strip().upper()
    if re.fullmatch(r"[0-9A-F]{12}", s):
        return ":".join(s[i:i + 2] for i in range(0, 12, 2))
    return raw or ""


def normalize_status(value, default="draft") -> str:
    """把任意历史取值收敛到 RG_STATUSES；无法识别时返回 default。

    default 传 "" 可用来识别「无法映射」，供迁移脚本跳过未知值而非强行改写。
    """
    s = (value or "").strip().lower()
    if s in RG_STATUSES:
        return s
    if s in _STATUS_ALIASES:
        return _STATUS_ALIASES[s]
    return default


def _parse_ts(s: str):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def is_online(last_seen_at: str) -> bool:
    """按最后活跃时间判定在线（替代永不回落的 status='online' 标记）。"""
    ts = _parse_ts(last_seen_at)
    if ts is None:
        return False
    return (datetime.now(timezone.utc) - ts).total_seconds() <= ONLINE_WINDOW_SEC


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with _lock:
        conn = get_conn()
        conn.executescript(SCHEMA)
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(devices)")}
        if "display_name" not in columns:
            conn.execute("ALTER TABLE devices ADD COLUMN display_name TEXT")
        conn.commit()
        conn.close()
        migrate_statuses()
        for role in list_role_groups():
            if not list_role_revisions(role["id"]):
                record_role_revision(role["id"], "升级前配置")
        seed_baseline_releases()


def _row_to_dict(row: sqlite3.Row) -> dict:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def migrate_statuses() -> int:
    """把历史遗留 status 归一化为合法三态。返回改动条数。

    只改「能映射」的值（如 published→active）；完全无法识别的值保持原样，
    由前端显式暴露为「未知」，避免静默吞掉数据。
    """
    with _lock:
        conn = get_conn()
        changed = 0
        for r in conn.execute("SELECT id, status FROM role_groups").fetchall():
            old = r["status"] or ""
            new = normalize_status(old, default="")
            if new and new != old:
                conn.execute("UPDATE role_groups SET status=? WHERE id=?", (new, r["id"]))
                changed += 1
        conn.commit()
        conn.close()
    return changed


# ---------------- settings ----------------
def get_setting(key: str, default=None):
    conn = get_conn()
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return r["value"] if r else default


def set_setting(key: str, value) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, value if value is not None else "", _now()),
    )
    conn.commit()
    conn.close()


def all_settings() -> dict:
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}


# ---------------- role_groups ----------------
def list_role_groups() -> list:
    conn = get_conn()
    rows = conn.execute(
        "SELECT rg.*, "
        "(SELECT COUNT(*) FROM devices d WHERE d.role_group_id=rg.id) AS device_count, "
        "(SELECT MAX(version) FROM role_revisions rv WHERE rv.role_group_id=rg.id) AS latest_version, "
        "(SELECT rv.version FROM role_releases rr JOIN role_revisions rv ON rv.id=rr.revision_id "
        " WHERE rr.role_group_id=rg.id AND rr.status='active' LIMIT 1) AS published_version, "
        "(SELECT COUNT(*) FROM role_releases rr WHERE rr.role_group_id=rg.id AND rr.status='canary') AS canary_count "
        "FROM role_groups rg ORDER BY rg.id"
    ).fetchall()
    conn.close()
    return [_row_to_dict(r) for r in rows]


def get_role_group(rg_id: int) -> dict:
    conn = get_conn()
    r = conn.execute("SELECT * FROM role_groups WHERE id=?", (rg_id,)).fetchone()
    conn.close()
    return _row_to_dict(r)


def get_role_group_by_name(name: str) -> dict:
    conn = get_conn()
    r = conn.execute("SELECT * FROM role_groups WHERE name=?", (name,)).fetchone()
    conn.close()
    return _row_to_dict(r)


def create_role_group(data: dict, revision_reason=None) -> dict:
    now = _now()
    conn = get_conn()
    cur = conn.execute(
        """INSERT INTO role_groups (name, display_name, system_prompt, greeting, tts_voice, llm_model, rag_enabled, status, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            data["name"],
            data.get("display_name") or data["name"],
            data.get("system_prompt") or "",
            data.get("greeting") or "",
            data.get("tts_voice") or "",
            data.get("llm_model") or "",
            1 if data.get("rag_enabled") else 0,
            normalize_status(data.get("status")),
            now,
            now,
        ),
    )
    rg_id = cur.lastrowid
    if revision_reason:
        try:
            _insert_role_revision(conn, rg_id, revision_reason)
        except Exception:
            conn.rollback()
            conn.close()
            raise
    conn.commit()
    conn.close()
    return get_role_group(rg_id)


def _pick(data: dict, key: str, cur: dict, default=""):
    """部分更新取值：未传的键保留原值，避免「只改状态却清空提示词」。"""
    v = data.get(key, cur.get(key))
    return default if v is None else v


def update_role_group(rg_id: int, data: dict, revision_reason=None) -> dict:
    now = _now()
    conn = get_conn()
    conn.execute("BEGIN IMMEDIATE")
    cur = _row_to_dict(conn.execute("SELECT * FROM role_groups WHERE id=?", (rg_id,)).fetchone())
    if not cur:
        conn.close()
        return None
    conn.execute(
        """UPDATE role_groups SET
            display_name=?, system_prompt=?, greeting=?, tts_voice=?, llm_model=?,
            rag_enabled=?, status=?, updated_at=? WHERE id=?""",
        (
            _pick(data, "display_name", cur),
            _pick(data, "system_prompt", cur),
            _pick(data, "greeting", cur),
            _pick(data, "tts_voice", cur),
            _pick(data, "llm_model", cur),
            1 if data.get("rag_enabled", cur["rag_enabled"]) else 0,
            normalize_status(data.get("status", cur["status"])),
            now,
            rg_id,
        ),
    )
    if revision_reason:
        try:
            _insert_role_revision(conn, rg_id, revision_reason)
        except Exception:
            conn.rollback()
            conn.close()
            raise
    conn.commit()
    conn.close()
    return get_role_group(rg_id)


def delete_role_group(rg_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM role_groups WHERE id=?", (rg_id,))
    conn.commit()
    conn.close()


# ---------------- devices ----------------
def list_devices(role_group_id=None, q=None) -> list:
    conn = get_conn()
    sql = (
        "SELECT d.*, rg.name AS role_group_name, rg.display_name AS role_group_display "
        "FROM devices d LEFT JOIN role_groups rg ON d.role_group_id=rg.id"
    )
    where, params = [], []
    if role_group_id:
        where.append("d.role_group_id=?")
        params.append(role_group_id)
    if q:
        where.append("(d.mac LIKE ? OR d.notes LIKE ? OR d.batch_no LIKE ?)")
        params += [f"%{q}%", f"%{q}%", f"%{q}%"]
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY d.id DESC"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = _row_to_dict(r)
        d["mac_fmt"] = fmt_mac(d.get("mac"))
        d["online"] = is_online(d.get("last_seen_at"))
        out.append(d)
    return out


def get_device(device_id: int) -> dict:
    conn = get_conn()
    r = conn.execute(
        "SELECT d.*, rg.name AS role_group_name FROM devices d "
        "LEFT JOIN role_groups rg ON d.role_group_id=rg.id WHERE d.id=?",
        (device_id,),
    ).fetchone()
    conn.close()
    d = _row_to_dict(r)
    if d:
        d["mac_fmt"] = fmt_mac(d.get("mac"))
        d["online"] = is_online(d.get("last_seen_at"))
    return d


def get_device_by_mac(mac: str) -> dict:
    conn = get_conn()
    r = conn.execute("SELECT * FROM devices WHERE mac=?", (mac,)).fetchone()
    conn.close()
    return _row_to_dict(r)


def upsert_device(mac: str, role_group_id, batch_no="", notes="", status="bound",
                  display_name=None) -> dict:
    now = _now()
    conn = get_conn()
    existing = conn.execute("SELECT id FROM devices WHERE mac=?", (mac,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE devices SET role_group_id=?, batch_no=?, notes=?, status=?, updated_at=?, "
            "display_name=COALESCE(?,display_name) WHERE mac=?",
            (role_group_id, batch_no, notes, status, now, display_name, mac),
        )
    else:
        conn.execute(
            "INSERT INTO devices (mac, role_group_id, batch_no, notes, status, created_at, updated_at, display_name) VALUES (?,?,?,?,?,?,?,?)",
            (mac, role_group_id, batch_no, notes, status, now, now, display_name or ""),
        )
    conn.commit()
    conn.close()
    return get_device_by_mac(mac)


def update_device(device_id: int, data: dict) -> dict:
    """改绑角色组 / 改批次备注。只更新传入的字段。"""
    fields, params = [], []
    if "display_name" in data:
        fields.append("display_name=?")
        params.append(data["display_name"] or "")
    if "role_group_id" in data:
        rg_id = data["role_group_id"]
        fields.append("role_group_id=?")
        params.append(None if rg_id in ("", None) else int(rg_id))
    if "batch_no" in data:
        fields.append("batch_no=?")
        params.append(data["batch_no"] or "")
    if "notes" in data:
        fields.append("notes=?")
        params.append(data["notes"] or "")
    if not fields:
        return get_device(device_id)
    fields.append("updated_at=?")
    params.append(_now())
    params.append(device_id)
    conn = get_conn()
    conn.execute(f"UPDATE devices SET {', '.join(fields)} WHERE id=?", params)
    conn.commit()
    conn.close()
    return get_device(device_id)


def delete_device(device_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM devices WHERE id=?", (device_id,))
    conn.commit()
    conn.close()


def touch_device_last_seen(mac: str) -> None:
    conn = get_conn()
    conn.execute("UPDATE devices SET last_seen_at=?, status='bound' WHERE mac=?", (_now(), mac))
    conn.commit()
    conn.close()


# ---------------- resolve ----------------
# 环境变量仅作首次部署的兜底；后台「设置」页的配置优先（见 _default_role_group）
DEFAULT_RG_NAME = os.environ.get("DOLL_ADMIN_DEFAULT_RG", "").strip()


def _rg_payload(rg: dict) -> dict:
    return {
        "id": rg["id"],
        "name": rg["name"],
        "display_name": rg["display_name"],
        "system_prompt": rg["system_prompt"],
        "greeting": rg["greeting"],
        "tts_voice": rg["tts_voice"],
        "llm_model": rg["llm_model"],
        "rag_enabled": bool(rg["rag_enabled"]),
    }


def _default_role_group() -> dict | None:
    """自动绑定时使用的默认角色组。

    优先级：后台设置(显式) > 环境变量 DOLL_ADMIN_DEFAULT_RG > 启用中的第一条 > id 最小一条。
    旧实现固定 fallback 到「id 最小」，一旦删改角色组就会静默绑错，已修正。
    """
    for name in (get_setting(SETTING_DEFAULT_RG), DEFAULT_RG_NAME):
        name = (name or "").strip()
        if name:
            rg = get_role_group_by_name(name)
            if rg:
                return rg
    conn = get_conn()
    r = conn.execute(
        "SELECT * FROM role_groups WHERE status='active' ORDER BY id LIMIT 1"
    ).fetchone()
    if r is None:
        r = conn.execute("SELECT * FROM role_groups ORDER BY id LIMIT 1").fetchone()
    conn.close()
    return _row_to_dict(r)


def get_default_role_group() -> dict | None:
    """公开封装：供反向同步生成本地镜像时取默认角色组。"""
    return _default_role_group()


def resolve(device_id: str) -> dict:
    """MAC -> 角色组。返回 {resolved, mac, auto_bound, role_group}
    陌生 MAC 首次连入 -> 自动登记设备 + 自动绑定默认角色组(auto_bound=True)。
    角色内容优先取「灰度发布（该设备在名单内）」>「线上发布」>「角色当前配置」。
    """
    mac = normalize_mac(device_id)
    if not mac:
        return {"resolved": False, "mac": device_id, "auto_bound": False, "role_group": None}
    dev = get_device_by_mac(mac)
    auto_bound = False
    if not dev:
        # 陌生 MAC 首次连入：自动登记 + 自动绑默认角色组
        rg = _default_role_group()
        rg_id = rg["id"] if rg else None
        dev = upsert_device(mac, rg_id, "", "", status="auto_bound")
        auto_bound = True
        if not rg_id:
            return {"resolved": False, "mac": mac, "auto_bound": False, "role_group": None}
    if not dev.get("role_group_id"):
        return {"resolved": False, "mac": mac, "auto_bound": auto_bound, "role_group": None}
    rg = get_role_group(dev["role_group_id"])
    if not rg:
        return {"resolved": False, "mac": mac, "auto_bound": auto_bound, "role_group": None}
    touch_device_last_seen(mac)
    released = _release_payload_for(rg["id"], dev.get("id"))
    if released:
        payload = _payload_to_role(released["payload"], rg)
        return {"resolved": True, "mac": mac, "auto_bound": auto_bound,
                "role_group": payload,
                "release": {"status": released["status"], "version": released["version"]}}
    return {"resolved": True, "mac": mac, "auto_bound": auto_bound, "role_group": _rg_payload(rg)}


def stats() -> dict:
    conn = get_conn()
    rg = conn.execute("SELECT COUNT(*) c FROM role_groups").fetchone()["c"]
    dev = conn.execute("SELECT COUNT(*) c FROM devices").fetchone()["c"]
    bound = conn.execute("SELECT COUNT(*) c FROM devices WHERE role_group_id IS NOT NULL").fetchone()["c"]
    online = sum(
        1 for r in conn.execute("SELECT last_seen_at FROM devices").fetchall()
        if is_online(r["last_seen_at"])
    )
    unconfigured = conn.execute(
        "SELECT COUNT(*) c FROM role_groups rg WHERE rg.system_prompt IS NULL OR TRIM(rg.system_prompt)=''"
    ).fetchone()["c"]
    conn.close()
    return {
        "role_groups": rg,
        "devices": dev,
        "bound": bound,
        "online": online,
        "online_window_sec": ONLINE_WINDOW_SEC,
        "unconfigured_role_groups": unconfigured,
    }


ROLE_SNAPSHOT_FIELDS = (
    "name", "display_name", "system_prompt", "greeting", "tts_voice",
    "llm_model", "rag_enabled", "status",
)


def _insert_role_revision(conn, rg_id: int, reason: str) -> None:
    role = _row_to_dict(conn.execute("SELECT * FROM role_groups WHERE id=?", (rg_id,)).fetchone())
    if not role:
        return
    payload = json.dumps({key: role.get(key) for key in ROLE_SNAPSHOT_FIELDS},
                         ensure_ascii=False)
    version = conn.execute(
        "SELECT COALESCE(MAX(version),0)+1 FROM role_revisions WHERE role_group_id=?",
        (rg_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO role_revisions(role_group_id,version,payload,created_at,reason) "
        "VALUES(?,?,?,?,?)", (rg_id, version, payload, _now(), reason),
    )


def record_role_revision(rg_id: int, reason: str) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _insert_role_revision(conn, rg_id, reason)
            conn.commit()
        finally:
            conn.close()


def list_role_revisions(rg_id: int) -> list:
    conn = get_conn()
    rows = conn.execute(
        "SELECT id,version,created_at,reason FROM role_revisions "
        "WHERE role_group_id=? ORDER BY version DESC LIMIT 100", (rg_id,),
    ).fetchall()
    conn.close()
    return [_row_to_dict(row) for row in rows]


def get_role_revision(rg_id: int, revision_id: int):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM role_revisions WHERE role_group_id=? AND id=?",
        (rg_id, revision_id),
    ).fetchone()
    conn.close()
    if not row:
        return None
    result = _row_to_dict(row)
    result["payload"] = json.loads(result["payload"])
    return result


def record_audit(method: str, path: str, status_code: int) -> None:
    # Store metadata only: passwords, provider keys and request bodies stay out.
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO admin_audit(created_at,actor,method,path,status_code) VALUES(?,?,?,?,?)",
            (_now(), "管理员", method[:12], path[:256], status_code),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------- releases（发布单：草稿 -> 灰度 -> 全量 -> 下线） ----------------
RELEASE_STATUSES = ("draft", "canary", "active", "retired")


def _payload_to_role(payload: dict, rg: dict) -> dict:
    """把版本快照套到角色上；name/id 始终以角色为准，避免历史快照改名后错位。"""
    out = _rg_payload(rg)
    for key in ("display_name", "system_prompt", "greeting", "tts_voice", "llm_model"):
        if payload.get(key) is not None:
            out[key] = payload[key]
    out["rag_enabled"] = bool(payload.get("rag_enabled"))
    return out


def _release_payload_for(rg_id: int, device_id=None):
    """设备实际生效的发布：灰度名单优先，其次线上版本；都没有则返回 None（回落到角色当前配置）。"""
    conn = get_conn()
    try:
        row = None
        if device_id:
            row = conn.execute(
                "SELECT rv.payload, rv.version, rr.status FROM release_targets rt "
                "JOIN role_releases rr ON rr.id=rt.release_id "
                "JOIN role_revisions rv ON rv.id=rr.revision_id "
                "WHERE rt.device_id=? AND rr.role_group_id=? AND rr.status='canary' LIMIT 1",
                (device_id, rg_id),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT rv.payload, rv.version, rr.status FROM role_releases rr "
                "JOIN role_revisions rv ON rv.id=rr.revision_id "
                "WHERE rr.role_group_id=? AND rr.status='active' LIMIT 1",
                (rg_id,),
            ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {"payload": json.loads(row["payload"]), "version": row["version"],
            "status": row["status"]}


def seed_baseline_releases() -> int:
    """升级基线：从未发布过的角色，把当前最新版本记为线上版本，行为与升级前一致。"""
    created = 0
    with _lock:
        conn = get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            roles = conn.execute("SELECT id FROM role_groups").fetchall()
            for role in roles:
                has = conn.execute(
                    "SELECT 1 FROM role_releases WHERE role_group_id=? LIMIT 1", (role["id"],)
                ).fetchone()
                if has:
                    continue
                latest = conn.execute(
                    "SELECT id FROM role_revisions WHERE role_group_id=? ORDER BY version DESC LIMIT 1",
                    (role["id"],),
                ).fetchone()
                if not latest:
                    continue
                now = _now()
                conn.execute(
                    "INSERT OR IGNORE INTO role_releases"
                    "(role_group_id,revision_id,status,note,created_at,updated_at,published_at) "
                    "VALUES(?,?,'active',?,?,?,?)",
                    (role["id"], latest["id"], "升级基线", now, now, now),
                )
                created += 1
            conn.commit()
        finally:
            conn.close()
    return created


def latest_revision(rg_id: int):
    conn = get_conn()
    row = conn.execute(
        "SELECT id,version FROM role_revisions WHERE role_group_id=? ORDER BY version DESC LIMIT 1",
        (rg_id,),
    ).fetchone()
    conn.close()
    return _row_to_dict(row) if row else None


def list_releases(role_group_id=None) -> list:
    sql = (
        "SELECT rr.*, rg.name AS role_group_name, rg.display_name AS role_group_display, "
        "rv.version, rv.reason AS revision_reason, "
        "(SELECT COUNT(*) FROM release_targets t WHERE t.release_id=rr.id) AS target_count "
        "FROM role_releases rr "
        "JOIN role_groups rg ON rg.id=rr.role_group_id "
        "JOIN role_revisions rv ON rv.id=rr.revision_id"
    )
    params = []
    if role_group_id:
        sql += " WHERE rr.role_group_id=?"
        params.append(role_group_id)
    sql += " ORDER BY rr.role_group_id, rv.version DESC"
    conn = get_conn()
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [_row_to_dict(r) for r in rows]


def get_release(release_id: int):
    conn = get_conn()
    row = conn.execute(
        "SELECT rr.*, rg.name AS role_group_name, rg.display_name AS role_group_display, "
        "rv.version, rv.payload, rv.reason AS revision_reason "
        "FROM role_releases rr JOIN role_groups rg ON rg.id=rr.role_group_id "
        "JOIN role_revisions rv ON rv.id=rr.revision_id WHERE rr.id=?",
        (release_id,),
    ).fetchone()
    if not row:
        conn.close()
        return None
    result = _row_to_dict(row)
    result["payload"] = json.loads(result.pop("payload"))
    result["targets"] = [
        {"device_id": t["id"], "mac": t["mac"], "mac_fmt": fmt_mac(t["mac"]),
         "display_name": t["display_name"]}
        for t in conn.execute(
            "SELECT d.id, d.mac, d.display_name FROM release_targets rt "
            "JOIN devices d ON d.id=rt.device_id WHERE rt.release_id=? ORDER BY d.id",
            (release_id,),
        ).fetchall()
    ]
    conn.close()
    result["target_count"] = len(result["targets"])
    return result


def create_release(rg_id: int, revision_id=None, note="") -> dict:
    if not get_role_group(rg_id):
        raise KeyError("角色不存在")
    if revision_id is None:
        rev = latest_revision(rg_id)
        if not rev:
            raise ValueError("该角色还没有任何配置版本")
        revision_id = rev["id"]
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rev = conn.execute(
            "SELECT id FROM role_revisions WHERE id=? AND role_group_id=?", (revision_id, rg_id)
        ).fetchone()
        if not rev:
            raise ValueError("版本不属于该角色")
        now = _now()
        conn.execute(
            "INSERT INTO role_releases(role_group_id,revision_id,status,note,created_at,updated_at) "
            "VALUES(?,?,'draft',?,?,?)",
            (rg_id, revision_id, (note or "")[:500], now, now),
        )
        release_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        conn.close()
        existing = [r for r in list_releases(rg_id) if r["revision_id"] == revision_id]
        if existing:
            return existing[0]
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return get_release(release_id)


def set_canary(release_id: int, device_ids, note=None) -> dict:
    release = get_release(release_id)
    if not release:
        raise KeyError("发布单不存在")
    if release["status"] not in ("draft", "canary"):
        raise ValueError("只有草稿或灰度中的发布单可以设置灰度")
    ids = [int(i) for i in device_ids]
    if not 1 <= len(ids) <= 500:
        raise ValueError("灰度设备需为 1 至 500 台")
    ids = sorted(set(ids))
    rg_id = release["role_group_id"]
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT id, role_group_id FROM devices WHERE id IN ({placeholders})", ids
        ).fetchall()
        if len(rows) != len(ids):
            raise ValueError("部分设备不存在")
        wrong = [r["id"] for r in rows if r["role_group_id"] != rg_id]
        if wrong:
            raise ValueError(f"{len(wrong)} 台设备未绑定该角色，请先改绑")
        now = _now()
        conn.execute(
            "UPDATE role_releases SET status='draft', updated_at=? "
            "WHERE role_group_id=? AND id<>? AND status='canary'", (now, rg_id, release_id)
        )
        conn.execute("DELETE FROM release_targets WHERE release_id=?", (release_id,))
        conn.executemany(
            "INSERT INTO release_targets(release_id,device_id) VALUES(?,?)",
            [(release_id, i) for i in ids],
        )
        conn.execute(
            "UPDATE role_releases SET status='canary', note=COALESCE(?,note), updated_at=? WHERE id=?",
            ((note or "")[:500] or None, now, release_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_release(release_id)


def publish_release(release_id: int, note=None) -> dict:
    """把发布单设为线上版本。允许重新发布已下线版本，即「回滚」。"""
    release = get_release(release_id)
    if not release:
        raise KeyError("发布单不存在")
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = _now()
        conn.execute(
            "UPDATE role_releases SET status='retired', updated_at=? "
            "WHERE role_group_id=? AND id<>? AND status IN ('active','canary')",
            (now, release["role_group_id"], release_id),
        )
        conn.execute(
            "UPDATE role_releases SET status='active', published_at=?, updated_at=?, "
            "note=COALESCE(?,note) WHERE id=?",
            (now, now, (note or "")[:500] or None, release_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_release(release_id)


def cancel_canary(release_id: int) -> dict:
    release = get_release(release_id)
    if not release:
        raise KeyError("发布单不存在")
    if release["status"] != "canary":
        raise ValueError("该发布单当前不在灰度状态")
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM release_targets WHERE release_id=?", (release_id,))
        conn.execute(
            "UPDATE role_releases SET status='draft', updated_at=? WHERE id=?", (_now(), release_id)
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_release(release_id)


def delete_release(release_id: int) -> None:
    release = get_release(release_id)
    if not release:
        raise KeyError("发布单不存在")
    if release["status"] != "draft":
        raise ValueError("只有草稿发布单可以删除；线上或灰度中的发布单请先取消/下线")
    conn = get_conn()
    try:
        conn.execute("DELETE FROM role_releases WHERE id=?", (release_id,))
        conn.commit()
    finally:
        conn.close()


def device_ids_for_role(rg_id: int) -> list:
    conn = get_conn()
    rows = conn.execute(
        "SELECT id FROM devices WHERE role_group_id=?", (rg_id,)
    ).fetchall()
    conn.close()
    return [r["id"] for r in rows]


def ids_for_macs(macs) -> list:
    normalized = [normalize_mac(m) for m in macs if normalize_mac(m)]
    if not normalized:
        return []
    conn = get_conn()
    placeholders = ",".join("?" for _ in normalized)
    rows = conn.execute(
        f"SELECT id, mac FROM devices WHERE mac IN ({placeholders})", normalized
    ).fetchall()
    conn.close()
    found = {r["mac"]: r["id"] for r in rows}
    missing = [m for m in normalized if m not in found]
    if missing:
        raise ValueError(f"{len(missing)} 个 MAC 未登记：" + "、".join(missing[:5]))
    return [found[m] for m in normalized]

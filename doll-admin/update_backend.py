"""一次性脚本：把当前小洛克精灵真实配置同步进 doll-admin 后台，
并清理 mock 角色组、绑定现有设备、设为默认。"""
import sys, json
sys.path.insert(0, "/Users/chenshu/doll-admin")
import db

LOCAL = "/Users/chenshu/xiaozhi-esp32-server/main/xiaozhi-server/data/doll_roles.json"
local = json.load(open(LOCAL, encoding="utf-8"))
cfg = local.get("*") or next(iter(local.values()))
NAME = "小洛克精灵"

data = {
    "name": NAME,
    "display_name": cfg.get("display_name") or NAME,
    "system_prompt": cfg["system_prompt"],
    "greeting": cfg.get("greeting") or "",
    "tts_voice": cfg.get("tts_voice") or "",
    "llm_model": cfg.get("llm_model") or "",
    "rag_enabled": 1 if cfg.get("rag_enabled") else 0,
    "status": "published",
}

existing = db.get_role_group_by_name(NAME)
if existing:
    rg = db.update_role_group(existing["id"], data)
    print("updated role group id", rg["id"])
else:
    rg = db.create_role_group(data)
    print("created role group id", rg["id"])
rg_id = rg["id"]

# 绑定所有现有设备到小洛克精灵
conn = db.get_conn()
devs = conn.execute("SELECT mac FROM devices").fetchall()
conn.close()
for d in devs:
    db.upsert_device(d["mac"], rg_id, "", "", status="online")
print("rebound devices:", [d["mac"] for d in devs])

# 删除 mock 角色组
mocks = ["star-bear", "moon-cat", "forest-fox", "sea-turtle", "cloud-rabbit", "shen-teng"]
for m in mocks:
    r = db.get_role_group_by_name(m)
    if r:
        db.delete_role_group(r["id"])
        print("deleted mock:", m)

# 校验（含默认自动绑定）：用临时 MAC 测试后清理
tmp = "VERIFYTEMP0001"
res = db.resolve(tmp)
print("default auto-bind test:", tmp, "->", (res["role_group"] or {}).get("name"), "auto_bound=", res["auto_bound"])
conn = db.get_conn()
conn.execute("DELETE FROM devices WHERE mac=?", (tmp,))
conn.commit(); conn.close()

print("=== role_groups now ===")
for r in db.list_role_groups():
    print(r["id"], r["name"], "| voice:", r["tts_voice"], "| rag:", r["rag_enabled"], "| status:", r["status"])
print("=== devices now ===")
for r in db.list_devices():
    print(r["id"], r["mac"], "->", r.get("role_group_name"), r["status"])

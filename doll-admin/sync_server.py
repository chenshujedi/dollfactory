"""
玩偶 AI 管理后台 · 反向同步（DB → 本地镜像）
================================================

把管理后台(admin SQLite)的权威配置回写到 xiaozhi 服务端的
data/doll_roles.json，作为「后台不可达时的降级镜像」。

重要约束（与 core/utils/doll_role_resolver.py 的优先级保持一致）：
- 运行时后台 /api/resolve 优先，本地 doll_roles.json 不驱动正常流量。
- 因此镜像只写 "*" = 默认角色组，不做逐设备条目（避免重新出现本地遮蔽后台的
  「影子配置」问题）。后台故障期间，所有设备统一回退到默认角色组——这是
  可接受的降级语义，且明确表达「后台才是唯一权威来源」。

用法：
    python sync_server.py                 # 生成镜像
    python sync_server.py --dry-run       # 仅打印，不写文件
    python sync_server.py --dir <path>    # 覆盖 XIAOZHI_DATA_DIR
"""
import os
import sys
import json
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db  # noqa: E402

# 默认指向本机 xiaozhi 服务端 data 目录；可用环境变量覆盖（便于部署到其它机器）。
XIAOZHI_DATA_DIR = os.environ.get(
    "XIAOZHI_DATA_DIR",
    "/Users/chenshu/xiaozhi-esp32-server/main/xiaozhi-server/data",
)
OUT_PATH = os.path.join(XIAOZHI_DATA_DIR, "doll_roles.json")


def build_mirror() -> dict:
    """根据后台 DB 构造本地镜像 dict（仅含 "*" 默认角色组）。"""
    default_rg = db.get_default_role_group()
    if not default_rg:
        raise RuntimeError("后台无任何角色组，无法生成镜像")
    return {"*": db._rg_payload(default_rg)}


def sync_server_json(dry_run: bool = False, data_dir: str | None = None) -> dict:
    out_path = OUT_PATH
    if data_dir:
        out_path = os.path.join(data_dir, "doll_roles.json")
    mirror = build_mirror()
    if dry_run:
        return mirror
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(mirror, f, ensure_ascii=False, indent=2)
    os.replace(tmp, out_path)  # 原子替换，避免半写文件
    return mirror


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="反向同步：后台 DB → xiaozhi 本地 doll_roles.json 镜像")
    p.add_argument("--dry-run", action="store_true", help="仅打印镜像内容，不写文件")
    p.add_argument("--dir", default=None, help="覆盖 XIAOZHI_DATA_DIR")
    args = p.parse_args()
    mirror = sync_server_json(dry_run=args.dry_run, data_dir=args.dir)
    if args.dry_run:
        print("[DRY-RUN] 镜像内容：")
        print(json.dumps(mirror, ensure_ascii=False, indent=2))
    else:
        print(f"[OK] 已写入镜像: {OUT_PATH}")
        print(f"     默认角色组: {mirror['*'].get('name')}")

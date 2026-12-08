#!/usr/bin/env python3
"""离线构建本地 RAG 知识索引。

用法：
  python scripts/build_knowledge_base.py                 # 构建 data/knowledge 下所有角色
  python scripts/build_knowledge_base.py --role 小洛克精灵 # 仅构建指定角色

依赖：config.yaml + data/.config.yaml（深度合并，复用方舟 ark key 做 embedding）。
"""
import os
import sys
import yaml
import logging

SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVER_ROOT not in sys.path:
    sys.path.insert(0, SERVER_ROOT)

from core.rag.local_rag import build_collection

logging.basicConfig(level=logging.INFO, format="%(asctime)s [RAG] %(levelname)s - %(message)s")
logger = logging.getLogger("build_kb")


def deep_merge(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        for k, v in b.items():
            if k in a and isinstance(a[k], dict) and isinstance(v, dict):
                deep_merge(a[k], v)
            else:
                a[k] = v
        return a
    return b


def load_config():
    base = yaml.safe_load(open(os.path.join(SERVER_ROOT, "config.yaml"), encoding="utf-8")) or {}
    priv = os.path.join(SERVER_ROOT, "data", ".config.yaml")
    if os.path.exists(priv):
        deep_merge(base, yaml.safe_load(open(priv, encoding="utf-8")) or {})
    return base


def main():
    import argparse
    parser = argparse.ArgumentParser(description="构建本地 RAG 知识索引")
    parser.add_argument("--role", default=None, help="仅构建指定角色（对应 data/knowledge 下的子目录名）")
    args = parser.parse_args()

    config = load_config()
    rag = config.get("RAG", {})
    if not rag.get("enabled", False):
        print("RAG 未启用（config.yaml 的 RAG.enabled=false），退出")
        sys.exit(0)

    kd = rag.get("knowledge_dir", "data/knowledge")
    kd = kd if os.path.isabs(kd) else os.path.join(SERVER_ROOT, kd)
    if not os.path.isdir(kd):
        print(f"知识目录不存在: {kd}")
        sys.exit(1)

    roles = [args.role] if args.role else sorted(
        d for d in os.listdir(kd) if os.path.isdir(os.path.join(kd, d))
    )
    if not roles:
        print(f"未在 {kd} 下发现角色知识子目录")
        sys.exit(1)

    for name in roles:
        sub = os.path.join(kd, name)
        if not os.path.isdir(sub):
            print(f"跳过：角色目录不存在 {sub}")
            continue
        n, dim = build_collection(name, sub, config, logger)
        print(f"[OK] 角色[{name}] 构建完成：{n} 段，维度 {dim}")


if __name__ == "__main__":
    main()

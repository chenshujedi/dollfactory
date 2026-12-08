# dollfactory · 玩偶语音服务工厂

自建小智玩偶语音服务的完整代码、配置模板与部署文档仓库。

## 仓库结构

```
dollfactory/
├── xiaozhi-server/          # 小智语音服务端（Python/FastAPI + WebSocket）
│   ├── app.py               # 入口
│   ├── config.yaml          # 基础配置（已脱敏）
│   ├── config/              # 配置加载、日志
│   ├── core/                # 核心逻辑（连接、ASR/TTS/LLM 适配、角色路由、Demo 模式）
│   ├── plugins_func/        # 插件函数（天气、新闻、音乐等）
│   ├── scripts/             # 运维脚本（TTS 预热、回归测试等）
│   ├── data/                # 数据与配置模板（密钥已脱敏，见下方说明）
│   └── docker-compose.yml   # 单容器部署编排
├── doll-admin/              # 玩偶管理后台（角色/设备/发布管理）
└── docs/                    # 方案与运维文档
    └── luannian/            # 奕念 Demo 拍摄方案（固定台词通道等）
```

## 安全说明（重要）

本仓库是公开仓库，**所有密钥均已脱敏**：

- `data/.config.yaml.example` / `data/api_providers.yaml.example`：火山方舟 API Key、天气插件 Key 已替换为 `YOUR_*` 占位符。部署时复制为 `data/.config.yaml` 与 `data/api_providers.yaml` 并填入真实密钥。
- `doll-admin/deployment.env`：管理后台密码不入库，部署时自建（参考 `DOLL_ADMIN_PASSWORD`）。
- 以下内容**不会**出现在仓库中：SQLite 数据库、运行日志、TTS 音频缓存、记忆数据、`.env` 文件、备份文件。

## 快速部署

1. 拉取仓库后，把 `data/.config.yaml.example` 复制为 `data/.config.yaml`，填入方舟 API Key 与插件 Key。
2. 把 `data/api_providers.yaml.example` 复制为 `data/api_providers.yaml`。
3. `docker compose up -d --build`（需先构建 `xiaozhi-esp32-server:custom` 镜像，见 docs/服务器部署说明.md）。

## 相关文档

- [服务器部署说明](docs/服务器部署说明.md)
- [玩偶出厂冻结接入方案](docs/玩偶出厂冻结接入方案.md)
- [终端固件接入检测指南](docs/终端固件接入检测指南.md)
- [栾念真机交互测试指南](docs/栾念真机交互测试指南.md)
- [奕念 Demo 服务器配置优化方案](docs/luannian/奕念demo服务器配置优化方案_v0.2_本机适配.md)

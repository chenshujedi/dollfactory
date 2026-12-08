"""本地 RAG 模块：Markdown 分块 / 多后端 embedding / numpy 向量库。

设计要点：
- 零外部向量服务依赖；向量库用 numpy 持久化到磁盘（接口可平滑替换为 chromadb）。
- embedding 后端可切换（config.RAG.embedding.provider）：
    * "local"（默认）：纯 numpy 中文 TF-IDF，无需任何外部密钥，原型可直接跑通；
    * "volc"：火山方舟 doubao-embedding，需 ark key 具备 embedding 权限。
- 角色知识在连接初始化时注入系统提示词（persona_prime），每问检索为 Phase-2 增强。
"""

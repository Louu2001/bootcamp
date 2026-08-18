# Database Query Tool

基于 `tyrchen/geektime-bootcamp-ai` 的 `w2/db_query` 改造的智能数据库查询工具（FastAPI 后端 + React 前端）。

## AI 辅助开发/使用约定

### 查询交互（用户交互要求）
- 当用户请求"查询数据"或执行 SQL 查询后，**主动询问**："需要将这次查询结果导出为 CSV 或 JSON 文件吗？"
- 用户同意后，可用 `/export` 命令一键完成，或建议使用前端结果卡的 Export 按钮。

### 导出功能
- 后端：`POST /api/v1/dbs/{name}/query/export?format=csv|json`
  - 重新执行 SQL（不受 1000 行 UI 限制，上限 100 万行），流式输出文件
  - CSV 带 UTF-8 BOM（Excel 兼容）；JSON 含 columns/rowCount/sql 元数据
  - 每次导出记录到查询历史
- 前端：查询结果卡右上 "Export CSV / Export JSON" 按钮，文件名含库名+时间戳
- CLI 一键：`/export <数据库名> <csv|json> <SQL>`

### 已知边界
- 导出基于 SQL 重新执行，两次查询间数据变化时导出内容可能与屏幕显示不一致
- 后端行数上限 1000（`EXPORT_MAX_ROWS` 仅导出端点放开）

## 开发命令

```bash
# 后端（backend/ 目录）
uv sync --extra dev
uv run pytest tests/          # 测试（上游基线自带 20 个失败，非本仓库引入）
uv run uvicorn app.main:app --port 8000

# 前端（frontend/ 目录）
npm install
npm run dev                   # 开发服务器
npm run build                 # tsc + vite 构建
```

## 技术栈

- 后端：FastAPI + SQLModel + asyncpg/aiomysql + sqlglot（SQL 校验）+ OpenAI（NL2SQL）
- 前端：React + TypeScript + antd + Refine

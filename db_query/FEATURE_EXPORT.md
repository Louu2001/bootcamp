# FEATURE_EXPORT — 数据导出功能设计思路

> 作业：为"数据库查询工具"添加数据导出功能
> 基础代码：`tyrchen/geektime-bootcamp-ai` 的 `w2/db_query`
> 新增功能：查询结果导出为 **CSV / JSON**，支持前端按钮、REST API、Claude Code 自动化命令三种触发方式

---

## 1. 功能概述

在既有"智能数据库查询工具"（FastAPI 后端 + React 前端）之上新增导出模块：

| 能力 | 说明 |
|---|---|
| 格式 | CSV（UTF-8 BOM、RFC 4180 转义）、JSON（含列元数据包装、中文不转义） |
| 触发方式 | ① 前端结果卡按钮 ② REST 端点（curl/脚本） ③ `/export` Claude Code 命令（查询+导出一键完成） |
| 数据范围 | 导出时重新执行 SQL，**不受 1000 行 UI 限制**（防误操作上限 100 万行） |
| 交互 | AI 助手在查询后主动询问导出格式（CLAUDE.md 引导） |
| 可追溯 | 每次导出均写入查询历史，JSON 文件内嵌 SQL 与 rowCount |

---

## 2. 设计思路

### 2.1 切入点分析（代码库理解）

梳理既有查询链路后找到两个关键事实，决定了导出功能的位置：

```
前端 Execute 按钮
  → POST /api/v1/dbs/{name}/query
  → query_wrapper.execute_query_with_service()
  → database_service.execute_query(limit=1000)
  → QueryResult { columns, rows, rowCount, executionTimeMs, sql }
```

- **后端返回已规范化**：`QueryResult` 的 `columns`（列名+类型）与 `rows`（dict 列表）天然适合序列化为 CSV/JSON，无需引入新数据结构；
- **行数上限是导出功能的边界**：`sql_validator.add_limit_if_missing` 与 `database_service.execute_query(limit=1000)` 双重限 1000 行。导出的价值在于"全量"，因此导出端点单独执行查询并放开限制（`EXPORT_MAX_ROWS = 1_000_000`），而日常查询端点保持 1000 行不变——**导出与浏览两种场景分开，互不影响**。

### 2.2 架构：三层各自职责

```
┌─ 自动化层 ─────────────────────────────────────────────┐
│ /export 命令（Claude Code）→ 提示词驱动 Agent 分步执行   │
│ CLAUDE.md → AI 查询后主动询问导出格式                    │
├─ API 层（新增）─────────────────────────────────────────┤
│ POST /api/v1/dbs/{name}/query/export?format=csv|json   │
│   1. 校验连接存在（404）                                 │
│   2. database_service.execute_query(limit=1_000_000)    │
│   3. save_query_history() 记录导出                       │
│   4. StreamingResponse 流式输出文件                     │
├─ Service 层（新增）─────────────────────────────────────┤
│ export_service.py：纯函数，格式处理集中于此、可单测       │
│   serialize_value / format_csv / json_encode_row /      │
│   format_json                                          │
└─ UI 层（修改）──────────────────────────────────────────┘
    execute.tsx：结果卡 "Export CSV / Export JSON" 按钮
    → axios blob → 浏览器下载（文件名含库名+时间戳）
```

### 2.3 格式处理的边界决策

| 边界 | 决策 | 理由 |
|---|---|---|
| Excel 打开中文乱码 | CSV 头加 UTF-8 BOM（`﻿`） | 国内常见痛点，一行成本 |
| 字段含逗号/引号/换行 | `csv` 标准库按 RFC 4180 转义 | 复用成熟实现，不手写正则 |
| NULL 值 | CSV → 空串；JSON → `null` | 两种格式各自的惯例 |
| datetime/date | 统一 ISO 8601 字符串 | 跨平台可解析 |
| 嵌套 dict/list | CSV 单元格内嵌紧凑 JSON 字符串 | 保持列结构稳定 |
| 中文 | `ensure_ascii=False` | 文件可读、diff 友好 |
| 空结果集 | CSV 仅表头；JSON 空数组 | 行为可预期 |
| 大结果集 | 响应层流式（64KB 分块） | 前端不卡顿（数据层仍全量驻留，见 §5 展望） |
| 误操作防护 | 上限 1,000,000 行 | 无 LIMIT 的整表导出不至于失控 |

### 2.4 交互设计（用户交互要求）

1. **前端**：查询出结果后，结果卡右上出现"Export CSV / Export JSON"，空结果禁用；导出中用 loading 防重复点击；错误以 antd message 提示（blob 响应体里解析后端 JSON detail）；
2. **AI 主动询问**：项目 CLAUDE.md 约定——用户执行查询后 AI 主动问"需要导出为 CSV 或 JSON 吗？"；
3. **一键自动化**：`/export <数据库名> <csv|json> <SQL>` 一条命令完成"执行查询 + 格式化 + 落盘 + 校验"，见 §3。

---

## 3. 自动化流程：Agent 任务分解

作业要求观察"AI Agent 如何协调子任务"。`/export` 命令把**导出数据**分解为以下子任务，由 Agent 依序协调：

```
任务：导出数据
├─ 子任务 1 获取查询结果 ── curl POST /query/export?format=…
│     （后端端点内部：校验连接 → 执行 SQL → 记历史）
├─ 子任务 2 格式化数据 ── 后端 export_service（CSV/JSON 序列化）
├─ 子任务 3 创建文件 ── curl -o export.csv
└─ 子任务 4 验证产物 ── head 表头 / python json.load 解析并统计行数
```

命令正文要求 Agent **一步完成**（不要多轮追问），并在完成后给出：文件路径、格式、行数；数据库名不确定时从 `.env`/`.rest`/查询历史推断，推断不出才询问——这正体现 Agent 对"获取参数 → 执行 → 验证 → 报告"的自主编排。

## 4. 工具链整合：Cursor 与 Claude Code 的分工

| 环节 | 工具 | 本项目中的实际运用 |
|---|---|---|
| 快速原型/代码生成 | Cursor | 两周内生成前后端骨架、SQL 校验（sqlglot）、NL2SQL、适配器体系 |
| 多步骤自动化编排 | Claude Code | `/export` 命令让"查询+导出"成为单命令流程；Claude 的 Agent 自主分解执行步骤 |
| 代码库理解 | Claude Code（本项目实践） | 稀疏克隆 → 通读 `queries.py`/`query_wrapper.py`/`execute.tsx` 找到切入点，避免盲改 |
| 验证闭环 | 两边协同 | 后端 pytest + 前端 tsc + 端到端 curl 手测（见 §6） |

**结论**：Cursor 赢在"对话式快速迭代代码"，Claude Code 赢在"确定性多步骤自动化"。本项目把它们粘合为一条完整链路——Cursor 写好工具（导出端点），Claude Code 把工具编排进流程（/export 命令），这正是两种 AI 工具在真实工程里的互补用法。

## 5. 已知边界与展望

- 导出端点仍会将结果整体载入内存后再流式响应；百万行级导出后续可改为数据库游标分页 + 真流式；
- 导出基于 SQL 重跑，两次查询间数据变化时导出结果可能与屏幕显示不一致（已在命令文档中说明）；
- 前端未提供"历史结果直接导出"（数据仅存 50 条记录，不含行数据），如需可扩展 `POST /history/{id}/export`。

## 6. 验证结果

- 后端新增单测 **19/19 通过**（`tests/unit/test_export.py`）：CSV 转义/BOM/NULL/嵌套值/datetime、JSON 结构/中文/datetime、端点成功/404/400/500/非法格式/默认格式/历史记录；
- 前端 `tsc --noEmit` **零错误**；
- 既有测试：上游原始代码自带 20 个失败（mock 路径与实现不匹配，非本次改动引入，已在原始副本验证基线）；
- ruff：新增文件 `All checks passed`（上游基线 242 个错误未在本次范围内处理）。

## 7. 使用说明

```bash
# ① 前端：执行查询后点击结果卡的 Export CSV / Export JSON

# ② REST 直接调用
curl -X POST "http://localhost:8000/api/v1/dbs/<name>/query/export?format=csv" \
  -H "Content-Type: application/json" \
  -d '{"sql": "SELECT * FROM users"}' \
  -o users.csv

# ③ Claude Code 一键（需将 .claude/commands/export.md 放入项目）
/export <name> csv "SELECT * FROM users"
```

## 8. 新增/修改文件清单

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/services/export_service.py` | 新增 | 格式处理纯函数（CSV/JSON） |
| `backend/app/api/v1/queries.py` | 修改 | 新增 `/query/export` 端点 + 流式生成器 |
| `backend/tests/unit/test_export.py` | 新增 | 19 个单元测试 |
| `backend/README.md` | 新增 | 补齐构建所需 readme，记录 API |
| `frontend/src/pages/queries/execute.tsx` | 修改 | 结果卡导出按钮 + blob 下载 |
| `.claude/commands/export.md` | 新增 | `/export` 自动化命令 |
| `CLAUDE.md` | 新增 | 项目约定 + AI 主动询问引导 |
| `FEATURE_EXPORT.md` | 新增 | 本文档 |

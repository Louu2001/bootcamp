---
description: 执行 SQL 查询并一键导出结果为 CSV 或 JSON 文件
argument-hint: <数据库名> <csv|json> <SQL 查询>
allowed-tools: Bash, Read, Write
---

# 一键查询并导出

将"执行查询 + 导出结果"作为**一个自动化流程**完成，不要拆成多轮对话。

## 参数说明

- 数据库名：后端里注册的连接名（`GET /api/v1/dbs` 可查）
- 格式：`csv`（默认）或 `json`
- SQL：要执行的查询（会重新执行，不受 1000 行 UI 限制，上限 100 万行）

## 步骤

1. **执行查询并导出（一步完成）**——调用后端导出 API，它内部完成"执行查询 → 格式化 → 文件流"：

   ```bash
   curl -s -X POST "http://localhost:8000/api/v1/dbs/<数据库名>/query/export?format=<csv|json>" \
     -H "Content-Type: application/json" \
     -d '{"sql": "<SQL>"}' \
     -o export.<csv|json>
   ```

   如果后端不在 8000 端口，先检查 `frontend/.env.local` 或询问用户。

2. **验证导出产物**（不要跳过）：

   - CSV：`head -5 export.csv` 检查表头与数据行；`wc -l export.csv` 粗略统计行数
   - JSON：用 `python -c "import json;d=json.load(open('export.json',encoding='utf-8'));print(len(d['rows']))"` 验证可解析并统计行数
   - 若文件为空或 0 字节，说明查询失败，读取错误信息并修复 SQL 后重试

3. **向用户报告**：文件绝对路径、格式、行数；若数据库名不存在（404），列出可用连接名 `curl -s http://localhost:8000/api/v1/dbs` 让用户选择。

## 提示

- 默认导出 CSV（带 UTF-8 BOM，Excel 打开中文不乱码）；用户明确要 JSON 才用 json
- 若用户只给了 SQL 没给数据库名，先从 `backend/.env`、`.rest` 测试文件或查询历史中推断，推断不出再询问

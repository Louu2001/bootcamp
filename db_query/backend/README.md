# Database Query Tool - Backend

FastAPI backend for the Database Query Tool.

## Development

```bash
uv sync
uv run uvicorn app.main:app --reload
```

## Tests

```bash
uv run pytest
```

## API

- `GET /health` — health check
- `POST /api/v1/dbs/{name}/query` — execute SQL query
- `POST /api/v1/dbs/{name}/query/export?format=csv|json` — execute query and
  download the result as CSV or JSON
- `GET /api/v1/dbs/{name}/history` — query history
- `POST /api/v1/dbs/{name}/query/natural` — natural language to SQL

See `app/api/v1/` for route implementations.

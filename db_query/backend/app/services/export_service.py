"""Data export service: format query results as CSV or JSON.

Pure functions so they can be unit tested without a database connection.
"""

import csv
import io
import json
from datetime import date, datetime
from typing import Any

#: UTF-8 BOM prefix so Excel opens exported CSV with Chinese correctly
UTF8_BOM = "﻿"

#: Safe guard against accidental full-table exports (export queries re-run
#: without the 1000-row UI limit, but never above this cap).
EXPORT_MAX_ROWS = 1_000_000


def json_default(value: Any) -> str:
    """JSON fallback for non-serializable values (e.g. datetime)."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def serialize_value(value: Any) -> Any:
    """Serialize a single cell value for CSV export.

    None -> empty string (CSV convention)
    datetime/date -> ISO 8601 string
    nested structures (dict/list) -> compact JSON string
    everything else -> unchanged
    """
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def format_csv(columns: list[dict[str, str]], rows: list[dict[str, Any]]) -> str:
    """Format query result as CSV with UTF-8 BOM.

    Args:
        columns: Column metadata, each item has a "name" key
        rows: List of row dicts keyed by column name

    Returns:
        CSV text including a UTF-8 BOM header
    """
    column_names = [col["name"] for col in columns]
    output = io.StringIO()
    output.write(UTF8_BOM)
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(column_names)
    for row in rows:
        writer.writerow([serialize_value(row.get(name)) for name in column_names])
    return output.getvalue()


def json_encode_row(row: dict[str, Any]) -> str:
    """Encode a single row for streaming JSON output."""
    return json.dumps(row, ensure_ascii=False, default=json_default)


def format_json(
    columns: list[dict[str, str]],
    rows: list[dict[str, Any]],
    *,
    sql: str | None = None,
    row_count: int | None = None,
) -> str:
    """Format query result as a JSON document.

    Wraps rows with column metadata (and optional SQL / timestamp) for
    traceability. Chinese characters are kept readable (ensure_ascii=False).

    Args:
        columns: Column metadata, each item has "name" and "dataType" keys
        rows: List of row dicts keyed by column name
        sql: Original SQL that produced the result
        row_count: Total row count (may exceed len(rows) when streaming)

    Returns:
        Pretty-printed JSON document
    """
    payload: dict[str, Any] = {
        "columns": columns,
        "rows": rows,
        "rowCount": row_count if row_count is not None else len(rows),
    }
    if sql is not None:
        payload["sql"] = sql
    return json.dumps(payload, ensure_ascii=False, indent=2, default=json_default)

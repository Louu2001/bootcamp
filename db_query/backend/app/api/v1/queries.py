"""Query execution API endpoints."""

import csv
import io
import json
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from app.database import get_session
from app.models.database import DatabaseConnection
from app.models.query import QuerySource
from app.models.schemas import (
    GeneratedSqlResponse,
    NaturalLanguageInput,
    QueryHistoryEntry,
    QueryInput,
    QueryResult,
)
from app.services import export_service
from app.services.database_service import database_service
from app.services.metadata import get_cached_metadata
from app.services.nl2sql import nl2sql_service
from app.services.query import get_query_history, save_query_history
from app.services.query_wrapper import execute_query_with_service
from app.services.sql_validator import SqlValidationError

router = APIRouter(prefix="/api/v1/dbs", tags=["queries"])


def to_history_entry(history) -> QueryHistoryEntry:
    """Convert QueryHistory to QueryHistoryEntry schema."""
    return QueryHistoryEntry(
        id=history.id,
        databaseName=history.database_name,
        sqlText=history.sql_text,
        executedAt=history.executed_at,
        executionTimeMs=history.execution_time_ms,
        rowCount=history.row_count,
        success=history.success,
        errorMessage=history.error_message,
        querySource=history.query_source.value,
    )


@router.post("/{name}/query", response_model=QueryResult)
async def execute_sql_query(
    name: str,
    input_data: QueryInput,
    session: Session = Depends(get_session),
) -> QueryResult:
    """
    Execute SQL query against a database.

    Args:
        name: Database connection name
        input_data: Query input with SQL
        session: Database session

    Returns:
        Query result with columns and rows
    """
    # Get connection
    statement = select(DatabaseConnection).where(
        DatabaseConnection.name == name
    )
    connection = session.exec(statement).first()

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Database connection '{name}' not found",
        )

    # Execute query
    try:
        result = await execute_query_with_service(
            session,
            name,
            connection.db_type,
            connection.url,
            input_data.sql,
            QuerySource.MANUAL,
        )
        return result
    except SqlValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Query execution failed: {str(e)}",
        )


def _iter_csv(columns: list[dict[str, str]], rows: list[dict[str, Any]]) -> Iterator[str]:
    """Stream rows as CSV chunks (BOM header first, then row batches)."""
    column_names = [col["name"] for col in columns]
    buffer = io.StringIO()
    buffer.write(export_service.UTF8_BOM)
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(column_names)
    yield buffer.getvalue()

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in rows:
        writer.writerow(
            [export_service.serialize_value(row.get(name)) for name in column_names]
        )
        if buffer.tell() > 64 * 1024:
            yield buffer.getvalue()
            buffer = io.StringIO()
            writer = csv.writer(buffer, lineterminator="\n")
    if buffer.tell() > 0:
        yield buffer.getvalue()


def _iter_json(
    columns: list[dict[str, str]],
    rows: list[dict[str, Any]],
    sql: str,
    row_count: int,
) -> Iterator[str]:
    """Stream rows as a single JSON document (metadata + rows array)."""
    meta = {"columns": columns, "rowCount": row_count, "sql": sql}
    meta_json = json.dumps(meta, ensure_ascii=False, default=export_service.json_default)
    yield meta_json[:-1] + ', "rows": ['
    for index, row in enumerate(rows):
        prefix = "" if index == 0 else ", "
        yield prefix + export_service.json_encode_row(row)
    yield "]}"


@router.post("/{name}/query/export")
async def export_query_result(
    name: str,
    input_data: QueryInput,
    format: str = Query("csv", pattern="^(csv|json)$"),
    session: Session = Depends(get_session),
) -> StreamingResponse:
    """
    Execute a SQL query and stream the result as a downloadable file.

    Unlike the regular query endpoint, export re-runs the query without the
    1000-row UI limit (capped at EXPORT_MAX_ROWS) so full result sets can be
    exported.

    Args:
        name: Database connection name
        input_data: Query input with SQL
        format: Export format, "csv" (default) or "json"
        session: Database session

    Returns:
        StreamingResponse with the exported file content
    """
    # Get connection
    statement = select(DatabaseConnection).where(
        DatabaseConnection.name == name
    )
    connection = session.exec(statement).first()

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Database connection '{name}' not found",
        )

    # Execute query without the 1000-row UI limit (still guarded by a hard cap)
    try:
        result, execution_time_ms = await database_service.execute_query(
            db_type=connection.db_type,
            name=name,
            url=connection.url,
            sql=input_data.sql,
            limit=export_service.EXPORT_MAX_ROWS,
        )
    except SqlValidationError as e:
        await save_query_history(
            session, name, input_data.sql, None, None, False, str(e), QuerySource.MANUAL
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        await save_query_history(
            session, name, input_data.sql, None, None, False, str(e), QuerySource.MANUAL
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Export failed: {str(e)}",
        )

    # Record successful query in history
    await save_query_history(
        session,
        name,
        input_data.sql,
        result.row_count,
        execution_time_ms,
        True,
        None,
        QuerySource.MANUAL,
    )

    columns = result.columns
    if format == "csv":
        content_iter = _iter_csv(columns, result.rows)
        media_type = "text/csv; charset=utf-8"
        filename = "query_export.csv"
    else:
        content_iter = _iter_json(columns, result.rows, input_data.sql, result.row_count)
        media_type = "application/json; charset=utf-8"
        filename = "query_export.json"

    return StreamingResponse(
        content_iter,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{name}/history", response_model=list[QueryHistoryEntry])
async def get_query_history_for_database(
    name: str,
    limit: int = 50,
    session: Session = Depends(get_session),
) -> list[QueryHistoryEntry]:
    """
    Get query history for a database.

    Args:
        name: Database connection name
        limit: Maximum number of queries to return
        session: Database session

    Returns:
        List of query history entries
    """
    # Verify connection exists
    statement = select(DatabaseConnection).where(
        DatabaseConnection.name == name
    )
    connection = session.exec(statement).first()

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Database connection '{name}' not found",
        )

    # Get history
    history_list = await get_query_history(session, name, limit)
    return [to_history_entry(h) for h in history_list]


@router.post("/{name}/query/natural", response_model=GeneratedSqlResponse)
async def natural_language_to_sql(
    name: str,
    input_data: NaturalLanguageInput,
    session: Session = Depends(get_session),
) -> GeneratedSqlResponse:
    """
    Convert natural language to SQL query using OpenAI.

    Args:
        name: Database connection name
        input_data: Natural language prompt
        session: Database session

    Returns:
        Generated SQL query with explanation
    """
    # Get connection
    statement = select(DatabaseConnection).where(DatabaseConnection.name == name)
    connection = session.exec(statement).first()

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Database connection '{name}' not found",
        )

    # Get metadata for context
    try:
        metadata_obj = await get_cached_metadata(session, connection.name)
        if not metadata_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Metadata not found for database '{name}'. Please refresh metadata first.",
            )
        metadata = json.loads(metadata_obj.metadata_json)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load metadata: {str(e)}",
        )

    # Generate SQL
    try:
        result = await nl2sql_service.generate_sql(input_data.prompt, metadata, connection.db_type)
        return GeneratedSqlResponse(
            sql=result["sql"],
            explanation=result["explanation"],
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate SQL: {str(e)}",
        )

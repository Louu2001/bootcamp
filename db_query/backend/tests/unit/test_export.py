"""Unit tests for data export (formatting functions and API endpoint)."""

import csv
import io
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

from app.adapters.base import QueryResult
from app.database import get_session
from app.main import app
from app.models.database import ConnectionStatus, DatabaseConnection
from app.models.query import QueryHistory
from app.services import export_service


@pytest.fixture
def test_session():
    """Create an in-memory SQLite session for testing."""
    engine = create_engine(
        "sqlite:///file:test_db?mode=memory&cache=shared&uri=true",
        connect_args={"check_same_thread": False, "uri": True},
    )
    SQLModel.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def client(test_session):
    """Create TestClient with test database session."""

    def get_test_session():
        return test_session

    app.dependency_overrides[get_session] = get_test_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def sample_connection(test_session):
    """Create a sample database connection."""
    conn = DatabaseConnection(
        name="test_db",
        url="postgresql://user:pass@localhost/testdb",
        description="Test database",
        status=ConnectionStatus.ACTIVE,
        last_connected_at=datetime.now(UTC).replace(tzinfo=None),
    )
    test_session.add(conn)
    test_session.commit()
    test_session.refresh(conn)
    return conn


def make_adapter_result():
    """Build a representative adapter QueryResult."""
    return QueryResult(
        columns=[
            {"name": "id", "dataType": "integer"},
            {"name": "name", "dataType": "character varying"},
            {"name": "note", "dataType": "text"},
            {"name": "tags", "dataType": "jsonb"},
            {"name": "created_at", "dataType": "timestamp"},
        ],
        rows=[
            {
                "id": 1,
                "name": "张三",
                "note": 'contains "quotes", commas and\nnewlines',
                "tags": {"a": 1, "b": 2},
                "created_at": datetime(2026, 8, 12, 10, 30, 0),
            },
            {"id": 2, "name": "Bob", "note": None, "tags": None, "created_at": None},
        ],
        row_count=2,
    )


class TestFormatCsv:
    """Test CSV formatting."""

    def test_format_csv_starts_with_bom(self):
        """CSV output must start with UTF-8 BOM (Excel compatibility)."""
        text = export_service.format_csv(
            [{"name": "id"}], [{"id": 1}]
        )
        assert text.startswith(export_service.UTF8_BOM)

    def test_format_csv_header_and_rows(self):
        """Header uses column names, rows use column order."""
        text = export_service.format_csv(
            [{"name": "id"}, {"name": "name"}],
            [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}],
        )
        content = text[len(export_service.UTF8_BOM):]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows == [["id", "name"], ["1", "Alice"], ["2", "Bob"]]

    def test_format_csv_escapes_special_characters(self):
        """Commas, quotes and newlines must be quoted per RFC 4180."""
        text = export_service.format_csv(
            [{"name": "note"}], [{"note": 'a, "b"\nc'}]
        )
        content = text[len(export_service.UTF8_BOM):]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows == [["note"], ['a, "b"\nc']]

    def test_format_csv_none_becomes_empty(self):
        """NULL values must become empty cells."""
        text = export_service.format_csv(
            [{"name": "id"}, {"name": "name"}], [{"id": None, "name": None}]
        )
        content = text[len(export_service.UTF8_BOM):]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows == [["id", "name"], ["", ""]]

    def test_format_csv_nested_values_as_json(self):
        """Nested dict/list values are serialized as JSON strings."""
        text = export_service.format_csv(
            [{"name": "tags"}, {"name": "list"}],
            [{"tags": {"a": 1}, "list": [1, 2, 3]}],
        )
        content = text[len(export_service.UTF8_BOM):]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows == [["tags", "list"], ['{"a": 1}', "[1, 2, 3]"]]

    def test_format_csv_datetime_as_iso(self):
        """datetime values must become ISO 8601 strings."""
        text = export_service.format_csv(
            [{"name": "created_at"}],
            [{"created_at": datetime(2026, 8, 12, 10, 30, 0)}],
        )
        content = text[len(export_service.UTF8_BOM):]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows == [["created_at"], ["2026-08-12T10:30:00"]]

    def test_format_csv_empty_rows(self):
        """Empty result set yields header only."""
        text = export_service.format_csv([{"name": "id"}], [])
        content = text[len(export_service.UTF8_BOM):]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows == [["id"]]

    def test_format_csv_chinese_readable(self):
        """Chinese characters are exported as-is (no escaping)."""
        text = export_service.format_csv(
            [{"name": "name"}], [{"name": "张三"}]
        )
        assert "张三" in text


class TestFormatJson:
    """Test JSON formatting."""

    def test_format_json_structure(self):
        """Output contains columns, rows, rowCount and sql."""
        result = make_adapter_result()
        text = export_service.format_json(
            result.columns,
            result.rows,
            sql="SELECT * FROM users",
            row_count=2,
        )
        data = json.loads(text)
        assert [c["name"] for c in data["columns"]] == [
            "id", "name", "note", "tags", "created_at"
        ]
        assert len(data["rows"]) == 2
        assert data["rowCount"] == 2
        assert data["sql"] == "SELECT * FROM users"

    def test_format_json_chinese_not_escaped(self):
        """Chinese characters stay readable (ensure_ascii=False)."""
        text = export_service.format_json(
            [{"name": "name"}], [{"name": "张三"}]
        )
        assert "张三" in text
        assert "\\u5f20" not in text

    def test_format_json_datetime_iso(self):
        """datetime values are serialized as ISO 8601."""
        text = export_service.format_json(
            [{"name": "created_at"}],
            [{"created_at": datetime(2026, 8, 12, 10, 30, 0)}],
        )
        data = json.loads(text)
        assert data["rows"][0]["created_at"] == "2026-08-12T10:30:00"

    def test_format_json_without_sql(self):
        """sql metadata is omitted when not provided."""
        text = export_service.format_json([{"name": "id"}], [{"id": 1}])
        data = json.loads(text)
        assert "sql" not in data


class TestExportEndpoint:
    """Test the export API endpoint."""

    def test_export_csv_success(self, client, sample_connection, test_session):
        """Successful CSV export returns BOM-prefixed CSV with headers."""
        adapter_result = make_adapter_result()
        mock = AsyncMock(return_value=(adapter_result, 42))

        with patch("app.api.v1.queries.database_service.execute_query", mock):
            response = client.post(
                "/api/v1/dbs/test_db/query/export?format=csv",
                json={"sql": "SELECT * FROM users"},
            )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert 'attachment; filename="query_export.csv"' in response.headers[
            "content-disposition"
        ]
        assert response.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        assert rows[0] == ["id", "name", "note", "tags", "created_at"]
        assert len(rows) == 3  # header + 2 data rows
        assert rows[1][1] == "张三"

        # Export was recorded in query history
        history = test_session.exec(select(QueryHistory)).all()
        assert len(history) == 1
        assert history[0].success is True
        assert history[0].row_count == 2
        assert history[0].sql_text == "SELECT * FROM users"

        # Query executed without the 1000-row UI limit
        mock.assert_awaited_once()
        call_kwargs = mock.await_args.kwargs
        assert call_kwargs["limit"] == export_service.EXPORT_MAX_ROWS

    def test_export_json_success(self, client, sample_connection):
        """Successful JSON export returns a parseable JSON document."""
        adapter_result = make_adapter_result()
        mock = AsyncMock(return_value=(adapter_result, 42))

        with patch("app.api.v1.queries.database_service.execute_query", mock):
            response = client.post(
                "/api/v1/dbs/test_db/query/export?format=json",
                json={"sql": "SELECT * FROM users"},
            )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/json")
        data = json.loads(response.content)
        assert [c["name"] for c in data["columns"]] == [
            "id", "name", "note", "tags", "created_at"
        ]
        assert len(data["rows"]) == 2
        assert data["rowCount"] == 2
        assert data["sql"] == "SELECT * FROM users"
        assert data["rows"][1]["note"] is None  # JSON keeps null

    def test_export_defaults_to_csv(self, client, sample_connection):
        """Omitting format defaults to CSV."""
        adapter_result = make_adapter_result()
        mock = AsyncMock(return_value=(adapter_result, 42))

        with patch("app.api.v1.queries.database_service.execute_query", mock):
            response = client.post(
                "/api/v1/dbs/test_db/query/export",
                json={"sql": "SELECT * FROM users"},
            )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")

    def test_export_invalid_format(self, client, sample_connection):
        """Invalid format parameter is rejected (422)."""
        response = client.post(
            "/api/v1/dbs/test_db/query/export?format=xml",
            json={"sql": "SELECT * FROM users"},
        )
        assert response.status_code == 422

    def test_export_database_not_found(self, client):
        """Export for non-existent database returns 404."""
        response = client.post(
            "/api/v1/dbs/nonexistent/query/export?format=csv",
            json={"sql": "SELECT * FROM users"},
        )
        assert response.status_code == 404
        assert "not found" in response.json()["detail"]

    def test_export_validation_error(self, client, sample_connection, test_session):
        """SQL validation errors return 400 and are recorded as failed."""
        from app.services.sql_validator import SqlValidationError

        def raise_validation(*args, **kwargs):
            raise SqlValidationError("Only SELECT statements are allowed")

        with patch(
            "app.api.v1.queries.database_service.execute_query",
            AsyncMock(side_effect=raise_validation),
        ):
            response = client.post(
                "/api/v1/dbs/test_db/query/export?format=csv",
                json={"sql": "DELETE FROM users"},
            )

        assert response.status_code == 400
        assert "Only SELECT statements are allowed" in response.json()["detail"]
        history = test_session.exec(select(QueryHistory)).all()
        assert len(history) == 1
        assert history[0].success is False

    def test_export_execution_error(self, client, sample_connection):
        """Database execution errors return 500."""

        def raise_error(*args, **kwargs):
            raise Exception("Table does not exist")

        with patch(
            "app.api.v1.queries.database_service.execute_query",
            AsyncMock(side_effect=raise_error),
        ):
            response = client.post(
                "/api/v1/dbs/test_db/query/export?format=csv",
                json={"sql": "SELECT * FROM invalid_table"},
            )

        assert response.status_code == 500
        assert "Export failed" in response.json()["detail"]
        assert "Table does not exist" in response.json()["detail"]

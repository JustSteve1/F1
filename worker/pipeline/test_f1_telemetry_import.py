"""FastF1 skip-existing includes sessions already stored in laps_live."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _import_or_stub(name: str) -> None:
    """Keep a missing optional dependency from blocking the skip-existing tests."""
    if name in sys.modules and not isinstance(sys.modules[name], MagicMock):
        return
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = MagicMock()


for _module_name in ("fastf1", "numpy", "pandas", "google.cloud.bigquery"):
    _import_or_stub(_module_name)

import f1_telemetry_import as pipe  # noqa: E402


class _Row:
    def __init__(self, season: int, session_type: str):
        self._data = {"season": season, "session_type": session_type}

    def __getitem__(self, key: str):
        return self._data[key]


class _Frame:
    def __init__(self, rows: list[_Row]):
        self._rows = rows

    def iterrows(self):
        for index, row in enumerate(self._rows):
            yield index, row


class _Job:
    def __init__(self, rows: list[_Row]):
        self._rows = rows

    def to_dataframe(self):
        return _Frame(self._rows)


class _Client:
    def __init__(self, by_table: dict[str, list[_Row]]):
        self.by_table = by_table
        self.queries: list[str] = []

    def query(self, sql: str):
        self.queries.append(sql)
        for table, rows in self.by_table.items():
            if f".{table}`" in sql or f".{table} " in sql:
                return _Job(rows)
        raise RuntimeError(f"unexpected table in {sql}")


class LiveSkipTests(unittest.TestCase):
    def test_a_live_session_is_treated_as_already_present(self) -> None:
        client = _Client(
            {
                "laps": [_Row(2026, "R")],
                "laps_live": [_Row(2026, "Q")],
                "telemetry": [_Row(2026, "FP1")],
            }
        )
        found = pipe.check_existing(client, [2026], "United States Grand Prix", ["FP1", "Q", "R"])
        self.assertEqual(set(found), {(2026, "R"), (2026, "Q")})
        self.assertTrue(any("laps_live" in query for query in client.queries))
        self.assertTrue(any(".sessions`" in query for query in client.queries))
        self.assertFalse(any(".telemetry`" in query for query in client.queries))

    def test_missing_live_table_does_not_block_the_batch_check(self) -> None:
        class BatchOnly(_Client):
            def query(self, sql: str):
                if "laps_live" in sql:
                    raise RuntimeError("laps_live is not there")
                return super().query(sql)

        client = BatchOnly({"laps": [_Row(2026, "R")]})
        found = pipe.check_existing(client, [2026], "United States Grand Prix", ["R"])
        self.assertEqual(set(found), {(2026, "R")})


class _LoadJob:
    def result(self, timeout=None):
        return None


class _LoadClient:
    def __init__(self):
        from google.cloud import bigquery

        self.loads: list[tuple[int, str]] = []
        self.schema = [bigquery.SchemaField("session_key", "INTEGER")]

    def get_table(self, table_ref: str):
        table = MagicMock()
        table.schema = self.schema
        return table

    def load_table_from_json(self, rows, table_ref, job_config=None):
        self.loads.append((len(rows), table_ref))
        return _LoadJob()

    def insert_rows_json(self, table_ref, rows):
        raise AssertionError("streaming inserts must not be used")


class LoadJobTests(unittest.TestCase):
    def test_rows_are_appended_with_load_jobs(self) -> None:
        client = _LoadClient()
        uploaded = pipe.upload_in_batches(
            client,
            "project.dataset.telemetry",
            [{"n": 1}, {"n": 2}, {"n": 3}],
            batch_size=2,
            label="telemetry points",
        )
        self.assertEqual(uploaded, 3)
        self.assertEqual(client.loads, [(2, "project.dataset.telemetry"), (1, "project.dataset.telemetry")])

    def test_empty_upload_does_not_start_a_job(self) -> None:
        client = _LoadClient()
        self.assertEqual(pipe.upload_in_batches(client, "project.dataset.laps", []), 0)
        self.assertEqual(client.loads, [])


class BearerTests(unittest.TestCase):
    def test_missing_bearer_fails_once(self) -> None:
        with patch.object(pipe, "ensure_fastf1_auth", return_value="missing"):
            with self.assertRaises(RuntimeError) as ctx:
                pipe._load_session_with_retries(2026, "Mexico City Grand Prix", "R", attempts=5)
        self.assertIn("bearer missing", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()

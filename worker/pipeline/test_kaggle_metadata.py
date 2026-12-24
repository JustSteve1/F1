"""Unit tests for Kaggle usability metadata (no network)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import kaggle_metadata as meta


class IsKaggleLapsCsvTests(unittest.TestCase):
    def test_stable_and_legacy_names(self) -> None:
        self.assertTrue(meta.is_kaggle_laps_csv("all_laps.csv"))
        self.assertTrue(meta.is_kaggle_laps_csv("All Laps - 24 October 2026.csv"))
        self.assertTrue(meta.is_kaggle_laps_csv("/tmp/All Laps - 11 October 2026.csv"))
        self.assertFalse(meta.is_kaggle_laps_csv("dataset-metadata.json"))
        self.assertFalse(meta.is_kaggle_laps_csv("notes.txt"))
        self.assertFalse(meta.is_kaggle_laps_csv("2026_mexico_city_grand_prix.csv"))

    def test_race_slug_strips_accents(self) -> None:
        self.assertEqual(
            meta.race_csv_name(2026, "São Paulo Grand Prix"),
            "2026_sao_paulo_grand_prix.csv",
        )
        self.assertEqual(
            meta.race_csv_name(2026.0, "Mexico City Grand Prix"),
            "2026_mexico_city_grand_prix.csv",
        )

    def test_metadata_lists_every_race_file(self) -> None:
        race = "2026_mexico_city_grand_prix.csv"
        built = meta.build_dataset_metadata(race_files=[race])
        paths = [item["path"] for item in built["resources"]]
        names = [item["name"] for item in built["data"]]
        self.assertEqual(paths, ["all_laps.csv", race, "README.md"])
        self.assertEqual(names, paths)
        self.assertEqual(
            built["resources"][1]["schema"]["fields"],
            built["resources"][0]["schema"]["fields"],
        )


class DatasetHandleTests(unittest.TestCase):
    def test_default_slug_stays_on_the_live_listing(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KAGGLE_DATASET", None)
            self.assertEqual(meta.kaggle_dataset(), "stevefza/f1-2026-bahrain-testing-day-2")
            self.assertEqual(
                meta.dataset_handle_candidates(),
                ["stevefza/f1-2026-bahrain-testing-day-2"],
            )

    def test_env_override_still_falls_back_to_legacy(self) -> None:
        with patch.dict(os.environ, {"KAGGLE_DATASET": "stevefza/custom-slug"}):
            self.assertEqual(
                meta.dataset_handle_candidates(),
                ["stevefza/custom-slug", meta.KAGGLE_DATASET_LEGACY],
            )


class MetadataBuilderTests(unittest.TestCase):
    def test_scores_all_five_usability_fields(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KAGGLE_LICENSE", None)
            os.environ.pop("KAGGLE_KEYWORDS", None)
            os.environ.pop("KAGGLE_DATASET_ID", None)
            built = meta.build_dataset_metadata()

        self.assertEqual(built["id"], meta.KAGGLE_DATASET_LEGACY)
        self.assertEqual(built["id_no"], 9485317)
        self.assertEqual(built["licenses"], [{"name": "CC-BY-4.0"}])
        self.assertEqual(
            built["keywords"],
            ["sports", "time series analysis", "tabular", "beginner"],
        )
        self.assertEqual(built["expectedUpdateFrequency"], "weekly")
        self.assertIn("FastF1", built["userSpecifiedSources"])
        self.assertEqual(built["resources"][0]["path"], "all_laps.csv")
        self.assertIn("2 Hz", built["resources"][0]["description"])
        field_names = [field["name"] for field in built["resources"][0]["schema"]["fields"]]
        self.assertEqual(field_names, [field["name"] for field in meta.COLUMN_FIELDS])
        self.assertGreaterEqual(len(built["subtitle"]), 20)
        self.assertLessEqual(len(built["subtitle"]), 80)
        self.assertIn("race weekend", built["subtitle"])
        self.assertIn("Singapore 2026 qualifying", built["description"])
        self.assertEqual(built["image"], meta.KAGGLE_COVER_NAME)

    def test_schema_follows_actual_column_order(self) -> None:
        built = meta.build_dataset_metadata(columns=["telemetry", "season"])
        names = [field["name"] for field in built["resources"][0]["schema"]["fields"]]
        self.assertEqual(names, ["telemetry", "season"])

    def test_preserves_existing_card_text(self) -> None:
        existing = {
            "title": "Keep this title",
            "subtitle": "Existing subtitle that is long enough!!",
            "description": "# Live card\nLeave this markdown alone.",
        }
        built = meta.build_dataset_metadata(existing=existing)
        self.assertEqual(built["title"], "Keep this title")
        self.assertEqual(built["subtitle"], meta.KAGGLE_SUBTITLE_DEFAULT)
        self.assertEqual(built["description"], meta.KAGGLE_DESCRIPTION_DEFAULT)
        self.assertNotEqual(built["description"], existing["description"])

    def test_keeps_the_named_license_already_on_the_listing(self) -> None:
        built = meta.build_dataset_metadata(existing={"licenses": [{"name": "CC-BY-SA-3.0"}]})
        self.assertEqual(built["licenses"], [{"name": "CC-BY-SA-3.0"}])

    def test_short_subtitle_is_replaced(self) -> None:
        built = meta.build_dataset_metadata(existing={"subtitle": "too short"})
        self.assertEqual(built["subtitle"], meta.KAGGLE_SUBTITLE_DEFAULT)

    def test_empty_description_gets_default(self) -> None:
        built = meta.build_dataset_metadata(existing={"description": ""})
        self.assertIn("all_laps.csv", built["description"])
        self.assertGreater(len(built["description"]), 100)

    def test_version_id_uses_live_handle_not_target_slug(self) -> None:
        built = meta.build_dataset_metadata(live_handle="stevefza/f1-2026-bahrain-testing-day-2")
        self.assertEqual(built["id"], "stevefza/f1-2026-bahrain-testing-day-2")
        self.assertEqual(built["id_no"], 9485317)

    def test_refuses_upload_to_a_different_dataset_id(self) -> None:
        with patch.dict(os.environ, {"KAGGLE_DATASET_ID": "1"}):
            with self.assertRaises(RuntimeError) as ctx:
                meta.build_dataset_metadata()
            self.assertIn("9485317", str(ctx.exception))


class MetadataFileTests(unittest.TestCase):
    def test_version_and_update_files_are_json_objects(self) -> None:
        payload = {"id": "stevefza/f1-2026-bahrain-testing-day-2"}
        with tempfile.TemporaryDirectory() as tmp:
            version_path = Path(tmp) / "dataset-metadata.json"
            meta.write_metadata_file(version_path, payload)
            self.assertIsInstance(json.loads(version_path.read_text()), dict)
            self.assertEqual(meta.load_metadata_file(version_path)["id"], payload["id"])

            update_path = Path(tmp) / "update.json"
            meta.write_metadata_file(update_path, payload, for_update=True)
            raw = json.loads(update_path.read_text())
            self.assertIsInstance(raw, dict)
            self.assertEqual(meta.load_metadata_file(update_path)["id"], payload["id"])


if __name__ == "__main__":
    unittest.main()

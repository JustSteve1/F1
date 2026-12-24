"""
Kaggle dataset identity and usability metadata.

File convention: stable all_laps.csv so file/column descriptions survive each version.
The public URL stays stevefza/f1-2026-bahrain-testing-day-2 (dataset id 9485317).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

KAGGLE_CSV_NAME = "all_laps.csv"
KAGGLE_README_NAME = "README.md"
KAGGLE_COVER_NAME = "dataset-cover-image.png"
KAGGLE_COVER_PATH = Path(__file__).resolve().parent / "assets" / KAGGLE_COVER_NAME
KAGGLE_DATASET_DEFAULT = "stevefza/f1-2026-bahrain-testing-day-2"
KAGGLE_DATASET_LEGACY = KAGGLE_DATASET_DEFAULT
KAGGLE_DATASET_ID_DEFAULT = 9485317
# Locked to the existing public listing so votes/downloads cannot move to a new slug.
KAGGLE_DATASET_ID_LOCKED = 9485317
KAGGLE_LICENSE_DEFAULT = "CC-BY-4.0"
# Newer Kaggle Settings API rejects some documented slugs. Try these in order.
KAGGLE_LICENSE_CANDIDATES = (
    "CC-BY-4.0",
    "CC-BY-SA-4.0",
    "CC0-1.0",
    "CC-BY-SA-3.0",
    "ODbL-1.0",
)
KAGGLE_KEYWORDS_DEFAULT = (
    "sports",
    "time series analysis",
    "tabular",
    "beginner",
)
KAGGLE_TITLE_DEFAULT = "Formula One (F1) - All Laps & Telemetry Dataset"
KAGGLE_SUBTITLE_DEFAULT = (
    "2026 laps and 2 Hz telemetry, one file per race weekend"
)
KAGGLE_UPDATE_FREQUENCY = "weekly"
KAGGLE_FILE_DESCRIPTION = (
    "One row per lap across the live Formula One dataset. "
    "The telemetry column is a JSON array of 2 Hz samples "
    "(speed, throttle, brake, gear, rpm, drs, x, y, z)."
)
KAGGLE_PROVENANCE = (
    "Lap and telemetry data from FastF1 / official timing feeds and OpenF1, "
    "cleaned in the Interval.ai BigQuery pipeline (f1-data-library). "
    "Telemetry is downsampled to 0.5 second / 2 Hz for export. "
    "This is not an official Formula 1 product."
)
KAGGLE_DESCRIPTION_DEFAULT = (
    "# Formula One — all laps and telemetry\n\n"
    "One row per lap, with a JSON `telemetry` column of 2 Hz samples "
    "(speed, throttle, brake, gear, rpm, DRS, and XYZ).\n\n"
    "## Files\n"
    "`all_laps.csv` is the season file. Each race weekend is also published "
    "as its own CSV, named from the season and event, with the same columns. "
    "The race files together contain the same laps as `all_laps.csv`.\n\n"
    "Columns cover season, event, circuit, session type "
    "(FP1–FP3, Q, SQ, Sprint, R, testing), driver, lap time, compound, "
    "tyre age, stint, and the telemetry array.\n\n"
    "## How it is built\n"
    "Laps and telemetry come from FastF1 / official timing and OpenF1, cleaned "
    "in BigQuery (`f1-data-library`). A session captured live is exported from "
    "that live capture. Telemetry is downsampled to 0.5 s / 2 Hz. "
    "Updated weekly when new sessions land.\n\n"
    "## Known gaps\n"
    "Some laps have an empty telemetry array when the source feed had no "
    "samples for that lap. Singapore 2026 qualifying is one of those sessions. "
    "Empty arrays are kept so the lap itself is still in the file.\n\n"
    "This is not an official Formula 1 product."
)
KAGGLE_README_DEFAULT = (
    "# Formula One all laps and telemetry\n\n"
    "This dataset has one row per lap.\n\n"
    "- `all_laps.csv` contains every lap in the dataset.\n"
    "- Each other CSV is one season and race weekend, with the same columns.\n"
    "- The race files together match `all_laps.csv`.\n\n"
    "## Columns\n\n"
    "- `season`: championship year\n"
    "- `event_name`: event name\n"
    "- `circuit`: circuit name\n"
    "- `session_type`: FP1, FP2, FP3, Q, SQ, S, R, or a testing day\n"
    "- `driver`: driver code\n"
    "- `driver_number`: race number\n"
    "- `lap_number`: lap index in that session\n"
    "- `lap_time`: formatted lap time; `0:00.000` means no valid time\n"
    "- `lap_duration`: lap time in seconds\n"
    "- `compound`: tyre compound\n"
    "- `tyre_age`: laps on the current tyre set\n"
    "- `stint_number`: stint index\n"
    "- `telemetry`: JSON array of 2 Hz samples. Each sample can include "
    "`t`, `speed`, `throttle`, `brake`, `gear`, `rpm`, `drs`, `x`, `y`, and `z`.\n\n"
    "## Gaps\n\n"
    "A lap can have `telemetry` set to `[]` when no samples were stored for "
    "that lap. Singapore 2026 qualifying is exported this way. The lap row "
    "is kept.\n\n"
    "## Source\n\n"
    "FastF1, official timing, and OpenF1, cleaned in BigQuery. "
    "This is not an official Formula 1 product.\n"
)
_NAMED_LICENSE_SKIP = {"", "other", "unknown"}
COLUMN_FIELDS: list[dict[str, str]] = [
    {"name": "season", "description": "Championship year", "type": "Integer"},
    {"name": "event_name", "description": "Official or pipeline event name", "type": "String"},
    {"name": "circuit", "description": "Circuit name", "type": "String"},
    {
        "name": "session_type",
        "description": "FP1, FP2, FP3, Q, SQ, Sprint, R, or testing day",
        "type": "String",
    },
    {"name": "driver", "description": "Driver code (VER, HAM, …)", "type": "String"},
    {"name": "driver_number", "description": "Race number", "type": "Integer"},
    {"name": "lap_number", "description": "Lap index in that session", "type": "Integer"},
    {
        "name": "lap_time",
        "description": "Formatted M:SS.mmm; 0:00.000 means no valid time",
        "type": "String",
    },
    {"name": "lap_duration", "description": "Lap time in seconds", "type": "Decimal"},
    {"name": "compound", "description": "Tyre compound", "type": "String"},
    {"name": "tyre_age", "description": "Laps on this tyre set", "type": "Integer"},
    {"name": "stint_number", "description": "Stint index", "type": "Integer"},
    {
        "name": "telemetry",
        "description": "JSON array of 0.5 s / 2 Hz samples for the lap",
        "type": "String",
    },
]
_COLUMN_FIELD_BY_NAME = {field["name"]: field for field in COLUMN_FIELDS}


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def kaggle_dataset() -> str:
    return os.environ.get("KAGGLE_DATASET", KAGGLE_DATASET_DEFAULT).strip() or KAGGLE_DATASET_DEFAULT


def kaggle_dataset_id() -> int | None:
    raw = os.environ.get("KAGGLE_DATASET_ID", str(KAGGLE_DATASET_ID_DEFAULT)).strip()
    if raw.lower() in {"", "0", "none", "null"}:
        return None
    return int(raw)


def require_existing_dataset_id() -> int:
    """Refuse any upload that is not the existing public listing."""
    dataset_id = kaggle_dataset_id()
    if dataset_id != KAGGLE_DATASET_ID_LOCKED:
        raise RuntimeError(
            "Refusing Kaggle upload: this pipeline is locked to dataset id "
            f"{KAGGLE_DATASET_ID_LOCKED} ({KAGGLE_DATASET_LEGACY}) so votes "
            "and downloads stay on the existing listing. "
            f"Got KAGGLE_DATASET_ID={dataset_id!r}."
        )
    return dataset_id


def kaggle_license() -> str:
    return os.environ.get("KAGGLE_LICENSE", KAGGLE_LICENSE_DEFAULT).strip() or KAGGLE_LICENSE_DEFAULT


def kaggle_license_candidates() -> list[str]:
    preferred = kaggle_license()
    seen: list[str] = []
    for name in (preferred, *KAGGLE_LICENSE_CANDIDATES):
        if name and name not in seen:
            seen.append(name)
    return seen


def kaggle_keywords() -> list[str]:
    raw = os.environ.get("KAGGLE_KEYWORDS", "").strip()
    if not raw:
        return list(KAGGLE_KEYWORDS_DEFAULT)
    return [part.strip() for part in raw.split(",") if part.strip()]


def dataset_handle_candidates() -> list[str]:
    """Live listing first. KAGGLE_DATASET overrides the handle but still falls back to it."""
    seen: list[str] = []
    for ref in (kaggle_dataset(), KAGGLE_DATASET_LEGACY):
        if ref and ref not in seen:
            seen.append(ref)
    return seen


def _year_label(season: Any) -> str:
    try:
        number = float(season)
    except (TypeError, ValueError):
        return str(season).strip()
    if number == int(number):
        return str(int(number))
    return str(season).strip()


def race_csv_name(season: Any, event_name: Any) -> str:
    """Stable per-race filename. Accents are stripped so the slug stays ASCII.

    ``2026`` and ``São Paulo Grand Prix`` become
    ``2026_sao_paulo_grand_prix.csv``.
    """
    year = _year_label(season)
    text = unicodedata.normalize("NFKD", str(event_name))
    text = text.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    if not year or not slug:
        raise ValueError(f"Cannot name a race file for {season!r} {event_name!r}")
    return f"{year}_{slug}.csv"


def is_kaggle_laps_csv(filename: str) -> bool:
    name = Path(filename).name
    if not name.lower().endswith(".csv"):
        return False
    if name == KAGGLE_CSV_NAME:
        return True
    return "all laps" in name.lower()


def schema_fields_for_columns(columns: Iterable[str]) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    for column in columns:
        known = _COLUMN_FIELD_BY_NAME.get(column)
        if known:
            fields.append(dict(known))
        else:
            fields.append(
                {
                    "name": column,
                    "description": column.replace("_", " "),
                    "type": "string",
                }
            )
    return fields


def race_file_description(filename: str) -> str:
    return (
        "One row per lap for this race weekend. Same columns as all_laps.csv, "
        f"including the 2 Hz telemetry array. File: {filename}."
    )


def cover_image_path() -> Path:
    return KAGGLE_COVER_PATH


def existing_license_name(existing: dict[str, Any] | None) -> str | None:
    """Return a named license already on the listing, if the card has one."""
    if not existing:
        return None
    candidates: list[Any] = [existing.get("licenses"), existing.get("licenseName"), existing.get("license")]
    nested = existing.get("info")
    if isinstance(nested, dict):
        candidates.extend([nested.get("licenses"), nested.get("licenseName"), nested.get("license")])
    for candidate in candidates:
        name = None
        if isinstance(candidate, str):
            name = candidate
        elif isinstance(candidate, list) and candidate:
            first = candidate[0]
            if isinstance(first, dict):
                name = first.get("name")
            elif isinstance(first, str):
                name = first
        elif isinstance(candidate, dict):
            name = candidate.get("name")
        if isinstance(name, str) and name.strip().lower() not in _NAMED_LICENSE_SKIP:
            return name.strip()
    return None


def build_dataset_metadata(
    *,
    columns: Iterable[str] | None = None,
    existing: dict[str, Any] | None = None,
    live_handle: str | None = None,
    race_files: Iterable[str] | None = None,
) -> dict[str, Any]:
    existing = existing or {}
    fields = schema_fields_for_columns(columns if columns is not None else [f["name"] for f in COLUMN_FIELDS])
    file_entries = [(KAGGLE_CSV_NAME, KAGGLE_FILE_DESCRIPTION)]
    for name in race_files or []:
        file_entries.append((name, race_file_description(name)))
    readme_description = (
        "How to use all_laps.csv and the per-weekend CSV files, "
        "including columns, telemetry samples, and known gaps."
    )
    subtitle = KAGGLE_SUBTITLE_DEFAULT
    license_name = existing_license_name(existing) or kaggle_license()
    # Version `id` must be the live listing. A new slug here without id_no
    # would create a second dataset and zero the stats.
    metadata: dict[str, Any] = {
        "id": live_handle or kaggle_dataset(),
        "id_no": require_existing_dataset_id(),
        "title": (existing.get("title") or KAGGLE_TITLE_DEFAULT).strip() or KAGGLE_TITLE_DEFAULT,
        "subtitle": subtitle,
        "licenses": [{"name": license_name}],
        "keywords": kaggle_keywords(),
        "expectedUpdateFrequency": KAGGLE_UPDATE_FREQUENCY,
        "userSpecifiedSources": KAGGLE_PROVENANCE,
        "resources": [
            {
                "path": path,
                "description": description,
                "schema": {"fields": fields},
            }
            for path, description in file_entries
        ]
        + [{"path": KAGGLE_README_NAME, "description": readme_description}],
        "data": [
            {
                "name": path,
                "description": description,
                "columns": fields,
            }
            for path, description in file_entries
        ]
        + [{"name": KAGGLE_README_NAME, "description": readme_description}],
    }
    # The public card has to describe the race files, so this publish
    # replaces the previous all_laps-only description.
    metadata["description"] = KAGGLE_DESCRIPTION_DEFAULT
    if cover_image_path().is_file():
        metadata["image"] = KAGGLE_COVER_NAME
    return metadata


def write_metadata_file(path: str | Path, metadata: dict[str, Any], *, for_update: bool = False) -> Path:
    """Write dataset-metadata.json as a JSON object.

    Current KaggleApi.dataset_metadata_update json.load()s the file once and
    expects a dict. Older clients double-decoded a JSON string; load_metadata_file
    still accepts that form.
    """
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(metadata, indent=2, default=str) + "\n", encoding="utf-8")
    return dest


def load_metadata_file(path: str | Path) -> dict[str, Any]:
    raw: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError(f"Expected metadata object in {path}")
    info = raw.get("info")
    if isinstance(info, dict) and ("title" in info or "subtitle" in info or "description" in info):
        return info
    return raw

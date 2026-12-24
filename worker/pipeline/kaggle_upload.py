"""
Kaggle Upload — F1 lap data from BigQuery → Kaggle dataset

Pulls laps from the laps_for_export view, replaces matching Kaggle rows
with that view, keeps rows that exist only on Kaggle, and uploads
all_laps.csv plus one CSV per race as a new dataset version.

Usage:
    python kaggle_upload.py
    python kaggle_upload.py --republish
    python kaggle_upload.py --prepare-dir /tmp/kaggle-version

Auth:
    BigQuery : gcloud auth application-default login
    Kaggle   : KAGGLE_API_TOKEN (preferred) OR ~/.kaggle/kaggle.json
               OR KAGGLE_USERNAME + KAGGLE_KEY

Output files on Kaggle: all_laps.csv plus one CSV per race, same columns.
Dataset: stevefza/f1-2026-bahrain-testing-day-2 (id 9485317)
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from google.cloud import bigquery

import kaggle_merge
from kaggle_metadata import (
    KAGGLE_COVER_NAME,
    KAGGLE_CSV_NAME,
    KAGGLE_DATASET_LEGACY,
    KAGGLE_README_DEFAULT,
    KAGGLE_README_NAME,
    build_dataset_metadata,
    cover_image_path,
    dataset_handle_candidates,
    env_flag,
    existing_license_name,
    is_kaggle_laps_csv,
    kaggle_dataset,
    kaggle_license_candidates,
    load_metadata_file,
    race_csv_name,
    require_existing_dataset_id,
    write_metadata_file,
)

# ── Config ────────────────────────────────────────────────────────────────────

def _new_kaggle_api():
    """Import Kaggle only when an upload actually needs it."""
    from kaggle.api.kaggle_api_extended import KaggleApi

    return KaggleApi()


PROJECT = os.environ.get("BQ_PROJECT", "f1-data-library")
DATASET = os.environ.get("BQ_DATASET", "f1_data_library_DS")
KAGGLE_DATASET = kaggle_dataset()

# Telemetry downsampled to 0.5s intervals for Kaggle (matches existing file format)
TELEMETRY_INTERVAL_KAGGLE = 0.5

# ── Helpers ───────────────────────────────────────────────────────────────────

def format_lap_time(seconds) -> str:
    """Convert float seconds to 'M:SS.mmm' string, matching Kaggle file format."""
    if pd.isna(seconds) or seconds is None:
        return "0:00.000"
    m = int(seconds // 60)
    s = seconds % 60
    return f"{m}:{s:06.3f}"


def build_telemetry_json(points_df: pd.DataFrame) -> str:
    """
    Convert a per-lap telemetry DataFrame (already filtered to 0.5s intervals)
    into the JSON array string expected by Kaggle.
    """
    records = []
    for _, row in points_df.iterrows():
        record = {
            "t":        round(float(row["lap_time_sec"]), 1),
            "speed":    int(row["speed"])    if pd.notna(row.get("speed"))    else None,
            "throttle": int(row["throttle"]) if pd.notna(row.get("throttle")) else None,
            "brake":    int(row["brake"])    if pd.notna(row.get("brake"))    else None,
            "gear":     int(row["gear"])     if pd.notna(row.get("gear"))     else None,
            "rpm":      int(row["rpm"])      if pd.notna(row.get("rpm"))      else None,
            "drs":      int(row["drs"])      if pd.notna(row.get("drs"))      else None,
            "x":        round(float(row["x"]), 1) if pd.notna(row.get("x")) else None,
            "y":        round(float(row["y"]), 1) if pd.notna(row.get("y")) else None,
            "z":        round(float(row["z"]), 1) if pd.notna(row.get("z")) else None,
        }
        records.append({k: v for k, v in record.items() if v is not None})
    return json.dumps(records, separators=(",", ":"))


# ── Step 1: Download current Kaggle CSV ───────────────────────────────────────

def resolve_dataset_handle(api: KaggleApi) -> str:
    """Prefer the new slug; fall back to the live listing until Kaggle Settings is renamed."""
    last_error: Exception | None = None
    for ref in dataset_handle_candidates():
        try:
            api.dataset_status(ref)
            return ref
        except Exception as exc:  # noqa: BLE001 — try the next public handle
            last_error = exc
            print(f"  Kaggle handle {ref} not reachable ({exc})")
    if last_error is not None:
        print(f"  Using {kaggle_dataset()} after handle lookup failed")
    return kaggle_dataset()


def fetch_existing_card_metadata(api: KaggleApi, handle: str) -> dict:
    """Pull title/subtitle/description so a version push does not wipe the card."""
    tmp_dir = tempfile.mkdtemp(prefix="kaggle_meta_")
    try:
        meta_path = api.dataset_metadata(handle, tmp_dir)
        return load_metadata_file(meta_path)
    except Exception as exc:  # noqa: BLE001 — card text is optional
        print(f"  Could not fetch existing Kaggle metadata ({exc})")
        return {}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def download_current_kaggle_csv(api: KaggleApi) -> str | None:
    """Download the current all_laps.csv and return its path."""
    print("  Downloading current Kaggle dataset…")
    tmp_dir = tempfile.mkdtemp(prefix="kaggle_dl_")
    last_error: Exception | None = None
    for ref in dataset_handle_candidates():
        try:
            api.dataset_download_file(ref, KAGGLE_CSV_NAME, path=tmp_dir, force=True, quiet=False)
            found = next(Path(tmp_dir).glob("*.csv"), None)
            if found is None:
                # Some clients leave the file zipped.
                zipped = next(Path(tmp_dir).glob("*.zip"), None)
                if zipped is not None:
                    shutil.unpack_archive(zipped, tmp_dir)
                    found = next(Path(tmp_dir).glob("*.csv"), None)
            if found is None:
                raise FileNotFoundError(f"{KAGGLE_CSV_NAME} was not downloaded from {ref}")
            print(f"  Downloaded {found.name} from {ref}")
            return str(found)
        except Exception as exc:  # noqa: BLE001 — try the legacy slug
            last_error = exc
            print(f"  Download failed for {ref} ({exc})")
    if last_error is not None:
        print(f"  No existing Kaggle CSV found ({last_error})")
    return None


def _prepared_matches_published(prepared: Path, published: str) -> bool:
    """Compare lap keys and telemetry without loading both files into pandas."""
    _csv_ready()

    def signature(path: Path) -> list[tuple]:
        rows = []
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                rows.append((kaggle_merge.lap_key(row), _telemetry_text(row.get("telemetry"))))
        rows.sort()
        return rows

    return signature(prepared) == signature(Path(published))


def download_current_kaggle_data(api: KaggleApi) -> pd.DataFrame:
    """Download the latest Kaggle version and return all laps CSVs (new + legacy names)."""
    print("  Downloading current Kaggle dataset…")
    tmp_dir = tempfile.mkdtemp(prefix="kaggle_dl_")
    try:
        last_error: Exception | None = None
        downloaded = False
        for ref in dataset_handle_candidates():
            try:
                listing = api.dataset_list_files(ref)
                files = getattr(listing, "dataset_files", None) or getattr(listing, "files", None) or []
                if not files and isinstance(listing, dict):
                    files = listing.get("datasetFiles") or listing.get("files") or []
                names: list[str] = []
                for item in files:
                    name = getattr(item, "name", None) or (item.get("name") if isinstance(item, dict) else None)
                    if name:
                        names.append(name)
                if not names:
                    # Newer kaggle clients 404 on DownloadDataset; per-file download still works.
                    api.dataset_download_files(ref, path=tmp_dir, unzip=True)
                else:
                    for name in names:
                        if not is_kaggle_laps_csv(name):
                            continue
                        api.dataset_download_file(ref, name, path=tmp_dir, force=True, quiet=False)
                print(f"  Downloaded {ref}")
                downloaded = True
                break
            except Exception as exc:  # noqa: BLE001 — try legacy slug
                last_error = exc
                print(f"  Download failed for {ref} ({exc})")
        if not downloaded:
            if last_error is not None:
                raise last_error
            print("  No existing Kaggle CSV found — starting fresh.")
            return pd.DataFrame()

        all_dfs = []
        for fname in os.listdir(tmp_dir):
            decoded = fname.replace("%20", " ")
            if not (is_kaggle_laps_csv(fname) or is_kaggle_laps_csv(decoded)):
                continue
            fpath = os.path.join(tmp_dir, fname)
            df = pd.read_csv(fpath, low_memory=False)
            all_dfs.append(df)
            print(f"  Found: {decoded} ({len(df):,} rows)")

        if not all_dfs:
            print("  No existing laps CSV found — starting fresh.")
            return pd.DataFrame()

        combined = pd.concat(all_dfs, ignore_index=True)
        # Normalise types for dedup comparison
        for col in ["season", "driver_number", "lap_number"]:
            if col in combined.columns:
                combined[col] = pd.to_numeric(combined[col], errors="coerce")
        combined = combined.drop_duplicates(
            subset=["season", "event_name", "session_type", "driver_number", "lap_number"]
        )
        print(f"  ✅  {len(combined):,} existing rows loaded")
        return combined
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ── Step 2: Query BigQuery for all laps ───────────────────────────────────────

def fetch_bq_laps(client: bigquery.Client) -> pd.DataFrame:
    """Fetch the Kaggle-shaped laps_for_export view.

    A session comes entirely from laps_all_live or entirely from
    laps_all_legacy. Telemetry is never taken from the other source.
    """
    print("  Querying BigQuery laps_for_export…")
    columns = ", ".join(kaggle_merge.KAGGLE_COLUMNS)
    query = f"SELECT {columns} FROM `{PROJECT}.{DATASET}.laps_for_export`"
    df = client.query(query).to_dataframe()
    print(f"  ✅  {len(df):,} laps fetched from BigQuery")
    return collapse_export_frame(df)


def collapse_export_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Drop repeated lap keys before the CSV is written."""
    if df is None or df.empty:
        return df
    key = ["season", "event_name", "session_type", "driver_number", "lap_number"]
    if not set(key).issubset(df.columns):
        return df
    work = df.copy()
    work["_telemetry_len"] = work["telemetry"].fillna("").astype(str).str.len() if "telemetry" in work.columns else 0
    work = work.sort_values("_telemetry_len", kind="mergesort")
    collapsed = work.drop_duplicates(key, keep="last").drop(columns="_telemetry_len")
    dropped = len(df) - len(collapsed)
    if dropped:
        print(f"  Collapsed {dropped:,} duplicate lap row(s)")
    columns = [column for column in kaggle_merge.KAGGLE_COLUMNS if column in collapsed.columns]
    return collapsed[columns].reset_index(drop=True)


def fetch_ready_kaggle_laps(client: bigquery.Client) -> pd.DataFrame:
    """Rows already shaped for Kaggle (including telemetry JSON) in laps_kaggle."""
    print("  Querying laps_kaggle export table…")
    query = f"""
        SELECT
            season,
            event_name,
            circuit,
            session_type,
            driver,
            CAST(driver_number AS INT64) AS driver_number,
            CAST(lap_number    AS INT64) AS lap_number,
            lap_time,
            lap_duration,
            compound,
            tyre_age,
            stint_number,
            telemetry
        FROM `{PROJECT}.{DATASET}.laps_kaggle`
        WHERE driver IS NOT NULL
          AND lap_number IS NOT NULL
          AND telemetry IS NOT NULL
    """
    try:
        df = client.query(query).to_dataframe()
    except Exception as exc:  # noqa: BLE001 — table may be missing in some envs
        print(f"  laps_kaggle unavailable ({exc})")
        return pd.DataFrame()
    print(f"  ✅  {len(df):,} ready-made Kaggle rows from laps_kaggle")
    return df


def _records(df: pd.DataFrame | None) -> list[dict]:
    if df is None or df.empty:
        return []
    return df.to_dict("records")


def combine_kaggle_export(existing_df: pd.DataFrame, view_df: pd.DataFrame) -> pd.DataFrame:
    """Replace Kaggle rows with the view. Keep Kaggle rows the view does not have."""
    rows = kaggle_merge.combine_kaggle_rows(_records(existing_df), _records(view_df))
    columns = list(kaggle_merge.KAGGLE_COLUMNS)
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows)[columns]


def export_unchanged(existing_df: pd.DataFrame, combined_df: pd.DataFrame) -> bool:
    return kaggle_merge.rows_unchanged(_records(existing_df), _records(combined_df))


# ── Step 3: Find new rows ─────────────────────────────────────────────────────

def find_new_laps(bq_df: pd.DataFrame, existing_df: pd.DataFrame) -> pd.DataFrame:
    """Return rows in bq_df that are not already in existing_df."""
    if existing_df.empty:
        return bq_df

    DEDUP_COLS = ["season", "event_name", "session_type", "driver_number", "lap_number"]

    existing_keys = set(
        zip(
            existing_df["season"].astype(float),
            existing_df["event_name"].astype(str),
            existing_df["session_type"].astype(str),
            existing_df["driver_number"].astype(float),
            existing_df["lap_number"].astype(float),
        )
    )

    mask = ~bq_df.apply(
        lambda r: (
            float(r["season"]),
            str(r["event_name"]),
            str(r["session_type"]),
            float(r["driver_number"]),
            float(r["lap_number"]),
        )
        in existing_keys,
        axis=1,
    )

    new_df = bq_df[mask].copy()
    print(f"  ✅  {len(new_df):,} new laps to append ({len(bq_df) - len(new_df):,} already on Kaggle)")
    return new_df


# ── Step 4: Fetch telemetry for new laps ─────────────────────────────────────

def fetch_telemetry_for_laps(client: bigquery.Client, new_laps: pd.DataFrame) -> pd.DataFrame:
    """
    Fetch telemetry from BigQuery for the new laps only, downsampled to 0.5s intervals.
    Returns a DataFrame grouped by (session_key, driver_number, lap_number).
    """
    if new_laps.empty:
        return pd.DataFrame()

    session_keys = new_laps["session_key"].dropna().unique().tolist()
    if not session_keys:
        return pd.DataFrame()

    keys_str = ", ".join(str(int(k)) for k in session_keys)

    print(f"  Querying telemetry for {len(session_keys)} session(s)…")

    # Filter to 0.5s intervals: lap_time_sec rounded to 1 decimal, keep only x.0 and x.5
    query = f"""
        SELECT
            session_key,
            CAST(driver_number AS INT64) AS driver_number,
            CAST(lap_number    AS INT64) AS lap_number,
            lap_time_sec,
            speed,
            CAST(throttle AS INT64) AS throttle,
            CAST(brake    AS INT64) AS brake,
            gear,
            rpm,
            drs,
            x, y, z
        FROM `{PROJECT}.{DATASET}.telemetry`
        WHERE session_key IN ({keys_str})
          AND MOD(CAST(ROUND(lap_time_sec * 10) AS INT64), 5) = 0
        ORDER BY session_key, driver_number, lap_number, lap_time_sec
    """
    df = client.query(query).to_dataframe()
    print(f"  ✅  {len(df):,} telemetry points fetched")
    return df


# ── Step 5: Build Kaggle rows ─────────────────────────────────────────────────

def build_kaggle_rows(new_laps: pd.DataFrame, telemetry_df: pd.DataFrame) -> pd.DataFrame:
    """Combine lap metadata and telemetry JSON into Kaggle-format rows."""

    rows = []
    tel_grouped = (
        telemetry_df.groupby(["session_key", "driver_number", "lap_number"])
        if not telemetry_df.empty
        else {}
    )

    for _, lap in new_laps.iterrows():
        sk  = lap["session_key"]
        dn  = int(lap["driver_number"])
        ln  = int(lap["lap_number"])

        # Build telemetry JSON
        tel_json = "[]"
        if not telemetry_df.empty:
            try:
                group = tel_grouped.get_group((sk, dn, ln))
                tel_json = build_telemetry_json(group)
            except KeyError:
                tel_json = "[]"

        rows.append({
            "season":       int(lap["season"]),
            "event_name":   lap["event_name"],
            "circuit":      lap["circuit"],
            "session_type": lap["session_type"],
            "driver":       lap["driver"],
            "driver_number": dn,
            "lap_number":   ln,
            "lap_time":     format_lap_time(lap["lap_duration"]),
            "lap_duration": lap["lap_duration"] if pd.notna(lap["lap_duration"]) else None,
            "compound":     lap["compound"] if pd.notna(lap.get("compound")) else None,
            "tyre_age":     int(lap["tyre_age"]) if pd.notna(lap.get("tyre_age")) else None,
            "stint_number": int(lap["stint_number"]) if pd.notna(lap.get("stint_number")) else None,
            "telemetry":    tel_json,
        })

    return pd.DataFrame(rows)


def ensure_kaggle_auth() -> None:
    """Ensure the Kaggle API can authenticate (prefer KAGGLE_API_TOKEN)."""
    kdir = Path(os.path.expanduser("~/.kaggle"))
    token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    if token:
        kdir.mkdir(parents=True, exist_ok=True)
        access = kdir / "access_token"
        if not access.is_file() or access.read_text().strip() != token:
            access.write_text(token)
            access.chmod(0o600)
        return
    if (kdir / "access_token").is_file() or (kdir / "kaggle.json").is_file():
        return
    user = os.environ.get("KAGGLE_USERNAME", "").strip()
    key = os.environ.get("KAGGLE_KEY", "").strip()
    if user and key:
        kdir.mkdir(parents=True, exist_ok=True)
        cfg = kdir / "kaggle.json"
        if not cfg.is_file():
            cfg.write_text(json.dumps({"username": user, "key": key}))
            cfg.chmod(0o600)
        return
    raise RuntimeError(
        "Kaggle credentials not found. Set KAGGLE_API_TOKEN "
        "(preferred) or KAGGLE_USERNAME+KAGGLE_KEY / ~/.kaggle/kaggle.json"
    )


def race_export_frames(df: pd.DataFrame) -> list[tuple[str, pd.DataFrame]]:
    """One frame per season and event. The cumulative file is not included."""
    if df is None or df.empty:
        return []
    if "season" not in df.columns or "event_name" not in df.columns:
        return []
    frames: list[tuple[str, pd.DataFrame]] = []
    grouped = df.groupby(["season", "event_name"], dropna=False, sort=True)
    for (season, event), part in grouped:
        if event is None or (isinstance(event, float) and pd.isna(event)):
            continue
        if str(event).strip() == "":
            continue
        frames.append((race_csv_name(season, event), part.reset_index(drop=True)))
    return frames


def _csv_ready() -> None:
    csv.field_size_limit(sys.maxsize)


def _row_from_bq(row) -> dict:
    return {column: row.get(column) for column in kaggle_merge.KAGGLE_COLUMNS}


def iter_export_rows(client: bigquery.Client):
    """Stream export rows in lap-key order so the CSV can be written without a full frame."""
    columns = ", ".join(kaggle_merge.KAGGLE_COLUMNS)
    query = f"""
        SELECT {columns}
        FROM `{PROJECT}.{DATASET}.laps_for_export`
        ORDER BY season, event_name, session_type, driver_number, lap_number
    """
    print("  Streaming BigQuery laps_for_export…")
    for row in client.query(query).result(page_size=200):
        yield _row_from_bq(row)


def _telemetry_text(value) -> str:
    if value is None:
        return "[]"
    text = str(value)
    return text if text else "[]"


def _has_telemetry(value) -> bool:
    return _telemetry_text(value) not in {"[]", ""}


def write_sidecar_files(dest: Path, race_files: list[str], existing_card: dict | None, live_handle: str | None) -> None:
    (dest / KAGGLE_README_NAME).write_text(KAGGLE_README_DEFAULT, encoding="utf-8")
    cover = cover_image_path()
    if cover.is_file():
        shutil.copyfile(cover, dest / KAGGLE_COVER_NAME)
    metadata = build_dataset_metadata(
        columns=list(kaggle_merge.KAGGLE_COLUMNS),
        existing=existing_card,
        live_handle=live_handle,
        race_files=race_files,
    )
    write_metadata_file(dest / "dataset-metadata.json", metadata)


def write_streamed_kaggle_version(
    rows,
    directory: str | Path,
    *,
    existing_card: dict | None = None,
    live_handle: str | None = None,
    existing_csv: str | Path | None = None,
) -> dict:
    """Write all_laps.csv and one CSV per race from an iterator of lap rows.

    When an existing Kaggle CSV is supplied, a view row with empty telemetry
    keeps the published telemetry for that lap, and laps that exist only on
    Kaggle are appended.
    """
    _csv_ready()
    dest = Path(directory)
    dest.mkdir(parents=True, exist_ok=True)
    published = _PublishedIndex(existing_csv) if existing_csv else None
    columns = list(kaggle_merge.KAGGLE_COLUMNS)
    race_handles: dict[str, tuple] = {}
    seen: set[tuple] = set()
    stats = {
        "rows": 0,
        "race_files": [],
        "events_2026": set(),
        "duplicate_lap_keys": 0,
        "empty_telemetry": 0,
        "kept_published_telemetry": 0,
        "kept_kaggle_only": 0,
    }

    all_path = dest / KAGGLE_CSV_NAME
    with all_path.open("w", encoding="utf-8", newline="") as all_file:
        all_writer = csv.DictWriter(all_file, fieldnames=columns, extrasaction="ignore")
        all_writer.writeheader()

        def emit(row: dict) -> None:
            key = kaggle_merge.lap_key(row)
            if key in seen:
                stats["duplicate_lap_keys"] += 1
                return
            seen.add(key)
            out = {column: row.get(column) for column in columns}
            out["telemetry"] = _telemetry_text(out.get("telemetry"))
            if published is not None and not _has_telemetry(out["telemetry"]):
                previous = published.get(key)
                if previous and _has_telemetry(previous.get("telemetry")):
                    out["telemetry"] = previous["telemetry"]
                    stats["kept_published_telemetry"] += 1
            if not _has_telemetry(out["telemetry"]):
                stats["empty_telemetry"] += 1
            all_writer.writerow(out)
            season = out.get("season")
            event = out.get("event_name")
            if event is not None and str(event).strip():
                name = race_csv_name(season, event)
                if name not in race_handles:
                    handle = (dest / name).open("w", encoding="utf-8", newline="")
                    writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
                    writer.writeheader()
                    race_handles[name] = (handle, writer)
                    stats["race_files"].append(name)
                race_handles[name][1].writerow(out)
            if str(season) in {"2026", "2026.0"} and event:
                stats["events_2026"].add(str(event))
            stats["rows"] += 1

        for row in rows:
            emit(row)
        if published is not None:
            for previous in published.rows():
                if kaggle_merge.lap_key(previous) not in seen:
                    stats["kept_kaggle_only"] += 1
                    emit(previous)
            published.close()

    for handle, _writer in race_handles.values():
        handle.close()

    stats["race_files"] = sorted(stats["race_files"])
    stats["events_2026"] = sorted(stats["events_2026"])
    write_sidecar_files(dest, stats["race_files"], existing_card, live_handle)
    print(
        f"  Wrote {stats['rows']:,} laps, {len(stats['race_files'])} race file(s), "
        f"{stats['empty_telemetry']:,} empty telemetry"
    )
    return stats


class _PublishedIndex:
    """Disk index of the current public CSV, keyed by lap."""

    def __init__(self, path: str | Path):
        _csv_ready()
        self._tmp = tempfile.NamedTemporaryFile(prefix="kaggle_pub_", suffix=".sqlite", delete=False)
        self._tmp.close()
        self._db = sqlite3.connect(self._tmp.name)
        self._db.execute("CREATE TABLE laps (k TEXT PRIMARY KEY, row TEXT NOT NULL)")
        source = Path(path)
        if source.is_file():
            with source.open(encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                batch = []
                for row in reader:
                    projected = {column: row.get(column) for column in kaggle_merge.KAGGLE_COLUMNS}
                    batch.append((json.dumps(kaggle_merge.lap_key(projected)), json.dumps(projected)))
                    if len(batch) >= 500:
                        self._db.executemany("INSERT OR REPLACE INTO laps (k, row) VALUES (?, ?)", batch)
                        batch.clear()
                if batch:
                    self._db.executemany("INSERT OR REPLACE INTO laps (k, row) VALUES (?, ?)", batch)
            self._db.commit()

    def get(self, key: tuple) -> dict | None:
        found = self._db.execute("SELECT row FROM laps WHERE k = ?", (json.dumps(key),)).fetchone()
        if not found:
            return None
        return json.loads(found[0])

    def rows(self):
        for (payload,) in self._db.execute("SELECT row FROM laps"):
            yield json.loads(payload)

    def close(self) -> None:
        self._db.close()
        Path(self._tmp.name).unlink(missing_ok=True)


def streamed_quality_report(stats: dict) -> str:
    lines = [
        "===== KAGGLE EXPORT QUALITY =====",
        f"rows: {stats['rows']}",
        f"race files: {len(stats['race_files'])}",
        f"2026 events: {len(stats['events_2026'])}",
        f"duplicate lap keys skipped: {stats['duplicate_lap_keys']}",
        f"empty telemetry: {stats['empty_telemetry']}",
        f"kept published telemetry: {stats['kept_published_telemetry']}",
        f"kept kaggle-only rows: {stats['kept_kaggle_only']}",
        "kaggle upload: not run",
        "===== END REPORT =====",
    ]
    return "\n".join(lines)


def write_kaggle_version(
    df: pd.DataFrame,
    directory: str | Path,
    *,
    existing_card: dict | None = None,
    live_handle: str | None = None,
) -> Path:
    """Write all_laps.csv, one CSV per race, and dataset-metadata.json.

    A Kaggle version replaces the whole file set, so the race files are
    written beside the cumulative file every time.
    """
    dest = Path(directory)
    dest.mkdir(parents=True, exist_ok=True)
    df = collapse_export_frame(df)
    race_frames = race_export_frames(df)
    df.to_csv(dest / KAGGLE_CSV_NAME, index=False)
    for name, part in race_frames:
        part.to_csv(dest / name, index=False)
    (dest / KAGGLE_README_NAME).write_text(KAGGLE_README_DEFAULT, encoding="utf-8")
    cover = cover_image_path()
    if cover.is_file():
        shutil.copyfile(cover, dest / KAGGLE_COVER_NAME)
    metadata = build_dataset_metadata(
        columns=list(df.columns),
        existing=existing_card,
        live_handle=live_handle,
        race_files=[name for name, _ in race_frames],
    )
    write_metadata_file(dest / "dataset-metadata.json", metadata)
    return dest


def export_quality_report(df: pd.DataFrame) -> str:
    """Text report for a local export. No upload."""
    lines = ["===== KAGGLE EXPORT QUALITY ====="]
    if df is None or df.empty:
        lines.append("rows: 0")
        lines.append("kaggle upload: not run")
        lines.append("===== END REPORT =====")
        return "\n".join(lines)
    lines.append(f"rows: {len(df)}")
    race_rows = sum(len(part) for _, part in race_export_frames(df))
    lines.append(f"race file rows: {race_rows}")
    if {"season", "event_name"}.issubset(df.columns):
        events_2026 = sorted({
            str(value)
            for value in df.loc[df["season"].astype(str).isin(["2026", "2026.0"]), "event_name"]
            if str(value) not in {"", "nan", "None"}
        })
        lines.append(f"2026 events: {len(events_2026)}")
    lines.append(f"columns: {', '.join(df.columns)}")
    missing_cols = [column for column in kaggle_merge.KAGGLE_COLUMNS if column not in df.columns]
    lines.append(f"missing columns: {missing_cols or 'none'}")
    if {"season", "event_name", "session_type", "driver_number", "lap_number"}.issubset(df.columns):
        dupes = int(df.duplicated(
            ["season", "event_name", "session_type", "driver_number", "lap_number"]
        ).sum())
        lines.append(f"duplicate lap keys: {dupes}")
    for name, part in race_export_frames(df):
        sessions = sorted({str(value) for value in part.get("session_type", [])})
        drivers = sorted({str(value) for value in part.get("driver", []) if str(value) not in {"", "nan", "None"}})
        empty_trace = 0
        if "telemetry" in part.columns:
            empty_trace = int(part["telemetry"].fillna("[]").isin(["", "[]"]).sum())
        duration = ""
        if "lap_duration" in part.columns:
            numbers = pd.to_numeric(part["lap_duration"], errors="coerce").dropna()
            if not numbers.empty:
                duration = (
                    f" lap_sec=({numbers.min():.3f}, {numbers.median():.3f}, {numbers.max():.3f})"
                )
        event = part["event_name"].iloc[0]
        lines.append(
            f"{name}: event={event} laps={len(part)} sessions={sessions} "
            f"drivers={len(drivers)} empty_telemetry={empty_trace}{duration}"
        )
    lines.append("kaggle upload: not run")
    lines.append("===== END REPORT =====")
    return "\n".join(lines)


def combine_kaggle_frames(existing_df: pd.DataFrame, new_rows: pd.DataFrame) -> pd.DataFrame:
    if existing_df.empty:
        combined = new_rows
    else:
        existing_trimmed = existing_df[new_rows.columns.intersection(existing_df.columns)]
        combined = pd.concat([existing_trimmed, new_rows], ignore_index=True)
    return combined.drop_duplicates(
        subset=["season", "event_name", "session_type", "driver_number", "lap_number"]
    ).sort_values(["season", "event_name", "session_type", "driver_number", "lap_number"])


# ── Step 6: Upload to Kaggle ──────────────────────────────────────────────────

def wait_for_kaggle_version(api: KaggleApi, handle: str, expected_files: list[str] | None = None) -> None:
    """Wait until the new version is ready and its files are listed.

    A metadata update sent while Kaggle is still registering the version is
    rejected with "The dataset doesn't contain a file named ...".
    """
    deadline = time.time() + 15 * 60
    expected = set(expected_files or [])
    while True:
        status = api.dataset_status(handle)
        if not isinstance(status, str):
            return
        ready = status.strip().lower() == "ready"
        listed: set[str] = set()
        if ready and expected:
            token = None
            while True:
                page = api.dataset_list_files(handle, page_token=token, page_size=50)
                for item in getattr(page, "dataset_files", None) or []:
                    name = getattr(item, "name", None)
                    if name:
                        listed.add(name)
                token = getattr(page, "next_page_token", None)
                if not token:
                    break
        if ready and expected.issubset(listed):
            return
        if time.time() >= deadline:
            missing = sorted(expected - listed)
            raise RuntimeError(
                f"Kaggle version for {handle} was not ready in time"
                + (f"; missing files: {', '.join(missing)}" if missing else f" (status {status})")
            )
        time.sleep(5)


def apply_kaggle_metadata(
    api: KaggleApi,
    handle: str,
    columns: list[str] | None = None,
    race_files: list[str] | None = None,
) -> None:
    """Write dataset-metadata.json and PATCH license/tags/schema on the live listing."""
    require_existing_dataset_id()
    existing_card = fetch_existing_card_metadata(api, handle)
    last_error: Exception | None = None
    tmp_dir = tempfile.mkdtemp(prefix="kaggle_meta_")
    license_names = kaggle_license_candidates()
    live_license = existing_license_name(existing_card)
    if live_license:
        license_names = [live_license, *[name for name in license_names if name != live_license]]
    try:
        for license_name in license_names:
            metadata = build_dataset_metadata(
                columns=columns,
                existing=existing_card,
                live_handle=handle,
                race_files=race_files,
            )
            metadata["licenses"] = [{"name": license_name}]
            write_metadata_file(os.path.join(tmp_dir, "dataset-metadata.json"), metadata)
            cover = cover_image_path()
            if cover.is_file():
                shutil.copyfile(cover, os.path.join(tmp_dir, KAGGLE_COVER_NAME))
            print(f"  Updating dataset settings (license={license_name}, tags, provenance)…")
            try:
                api.dataset_metadata_update(handle, tmp_dir)
                print(f"  ✅  Dataset settings updated with license {license_name}")
                return
            except SystemExit as exc:
                last_error = RuntimeError(f"Kaggle metadata update exited ({exc})")
                print(f"  License {license_name} rejected, trying next…")
            except Exception as exc:  # noqa: BLE001 — try next standard license
                last_error = exc
                print(f"  License {license_name} failed ({exc}), trying next…")
        if last_error is not None:
            raise last_error
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def upload_prepared_version(directory: str | Path, row_count: int, race_count: int, api: KaggleApi) -> None:
    """Publish an already written version folder."""
    require_existing_dataset_id()
    today = datetime.now().strftime("%-d %B %Y")
    handle = resolve_dataset_handle(api)
    size_mb = os.path.getsize(os.path.join(directory, KAGGLE_CSV_NAME)) / 1024 / 1024
    print(
        f"  Saved: {KAGGLE_CSV_NAME} ({size_mb:.1f} MB, {row_count:,} rows) "
        f"and {race_count} race file(s)"
    )
    notes = f"Auto-update: {row_count:,} laps as of {today} ({race_count} race files)"
    print(f"  Uploading → kaggle.com/datasets/{kaggle_dataset()} (handle {handle})…")
    api.dataset_create_version(str(directory), notes, quiet=False, convert_to_csv=False)
    expected_files = sorted(
        path.name for path in Path(directory).iterdir() if path.suffix.lower() in {".csv", ".md"}
    )
    print("  Waiting for the new version to finish registering…")
    wait_for_kaggle_version(api, handle, expected_files)
    print("  Updating dataset settings (license, tags, provenance)…")
    try:
        api.dataset_metadata_update(handle, str(directory))
    except SystemExit:
        print("  Named license was rejected; retrying standard license names…")
        race_files = sorted(
            path.name
            for path in Path(directory).glob("*.csv")
            if path.name != KAGGLE_CSV_NAME
        )
        apply_kaggle_metadata(api, handle, race_files=race_files)
    print(f"  ✅  Uploaded {KAGGLE_CSV_NAME} with usability metadata")


def upload_to_kaggle(combined_df: pd.DataFrame, api: KaggleApi | None = None):
    """Save all_laps.csv and publish a version plus usability metadata."""
    require_existing_dataset_id()
    ensure_kaggle_auth()
    if api is None:
        api = _new_kaggle_api()
        api.authenticate()

    today = datetime.now().strftime("%-d %B %Y")
    handle = resolve_dataset_handle(api)
    existing_card = fetch_existing_card_metadata(api, handle)
    metadata = build_dataset_metadata(
        columns=list(combined_df.columns),
        existing=existing_card,
        live_handle=handle,
    )

    tmp_dir = tempfile.mkdtemp(prefix="kaggle_upload_")
    try:
        write_kaggle_version(
            combined_df,
            tmp_dir,
            existing_card=existing_card,
            live_handle=handle,
        )
        size_mb = os.path.getsize(os.path.join(tmp_dir, KAGGLE_CSV_NAME)) / 1024 / 1024
        race_count = len(race_export_frames(combined_df))
        print(
            f"  Saved: {KAGGLE_CSV_NAME} ({size_mb:.1f} MB, {len(combined_df):,} rows) "
            f"and {race_count} race file(s)"
        )
        notes = f"Auto-update: {len(combined_df):,} laps as of {today} ({race_count} race files)"
        print(f"  Uploading → kaggle.com/datasets/{metadata['id']} (handle {handle})…")
        api.dataset_create_version(tmp_dir, notes, quiet=False, convert_to_csv=False)
        expected_files = sorted(
            path.name for path in Path(tmp_dir).iterdir() if path.suffix.lower() in {".csv", ".md"}
        )
        print("  Waiting for the new version to finish registering…")
        wait_for_kaggle_version(api, handle, expected_files)

        print("  Updating dataset settings (license, tags, provenance)…")
        try:
            api.dataset_metadata_update(handle, tmp_dir)
        except SystemExit:
            # Current Kaggle client exit(1)s on a rejected license name.
            print("  Named license was rejected; retrying standard license names…")
            apply_kaggle_metadata(
                api,
                handle,
                columns=list(combined_df.columns),
                race_files=[name for name, _ in race_export_frames(combined_df)],
            )
        print(f"  ✅  Uploaded {KAGGLE_CSV_NAME} with usability metadata")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def run_kaggle_upload(
    *,
    republish: bool = False,
    metadata_only: bool = False,
    prepare_dir: str | None = None,
) -> None:
    print("\n📤  F1 → Kaggle Upload")
    print(f"    BigQuery : {PROJECT}.{DATASET}")
    print(f"    Kaggle   : {kaggle_dataset()}")
    if kaggle_dataset() != KAGGLE_DATASET_LEGACY:
        print(f"    Legacy   : {KAGGLE_DATASET_LEGACY} (fallback until slug rename)\n")
    else:
        print()

    if prepare_dir:
        bq = bigquery.Client(project=PROJECT)
        print("── Prepare local version (no Kaggle upload)…")
        stats = write_streamed_kaggle_version(iter_export_rows(bq), prepare_dir)
        print(streamed_quality_report(stats))
        print(f"  Wrote version folder: {prepare_dir}")
        return

    ensure_kaggle_auth()
    api = _new_kaggle_api()
    api.authenticate()
    print("  ✅  Kaggle authenticated\n")

    if metadata_only:
        handle = resolve_dataset_handle(api)
        apply_kaggle_metadata(api, handle)
        print("\n✅  Kaggle metadata update complete.\n")
        return

    bq = bigquery.Client(project=PROJECT)

    print("── Step 1: Download existing Kaggle data…")
    existing_csv = download_current_kaggle_csv(api)

    print("\n── Step 2: Stream laps from BigQuery and write the version…")
    handle = resolve_dataset_handle(api)
    existing_card = fetch_existing_card_metadata(api, handle)
    tmp_dir = tempfile.mkdtemp(prefix="kaggle_upload_")
    try:
        stats = write_streamed_kaggle_version(
            iter_export_rows(bq),
            tmp_dir,
            existing_card=existing_card,
            live_handle=handle,
            existing_csv=existing_csv,
        )
        if stats["rows"] == 0:
            print("  No laps in BigQuery. Nothing to upload.")
            return
        print(streamed_quality_report(stats))
        if not republish and existing_csv and _prepared_matches_published(Path(tmp_dir) / KAGGLE_CSV_NAME, existing_csv):
            print("  Nothing new to upload. Kaggle dataset is already up to date.")
            return
        print("\n── Step 6: Upload to Kaggle…")
        upload_prepared_version(tmp_dir, stats["rows"], len(stats["race_files"]), api)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        if existing_csv:
            Path(existing_csv).unlink(missing_ok=True)
    print("\n✅  Kaggle upload complete.\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Upload F1 laps to Kaggle")
    parser.add_argument(
        "--republish",
        action="store_true",
        help="Re-upload the current CSV with metadata even if no new laps exist",
    )
    parser.add_argument(
        "--metadata-only",
        action="store_true",
        help="PATCH license/tags/schema on the live listing without uploading files",
    )
    parser.add_argument(
        "--prepare-dir",
        default=None,
        help="Write all_laps.csv and one CSV per race locally. Does not upload.",
    )
    args = parser.parse_args(argv)
    run_kaggle_upload(
        republish=args.republish or env_flag("KAGGLE_REPUBLISH"),
        metadata_only=args.metadata_only,
        prepare_dir=args.prepare_dir,
    )


if __name__ == "__main__":
    main()

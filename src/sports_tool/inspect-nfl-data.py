from collections import defaultdict
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RAW_DIR = DATA_DIR / "raw" / "nfl"
REPORT_DIR = DATA_DIR / "reports" / "nfl"
SAMPLE_SIZE = 5

# A trade ID can cover several players or picks.
IDENTIFIERS = {
    "player_stats_weekly": ["player_id", "game_id"],
    "team_stats_weekly": ["team", "game_id"],
    "schedules": ["game_id"],
    "teams": ["team_abbr"],
    "trades": ["trade_id"],
}
for period in ("regular", "postseason", "combined"):
    IDENTIFIERS[f"player_stats_{period}"] = ["player_id", "season"]
    IDENTIFIERS[f"team_stats_{period}"] = ["team", "season"]

REFERENCES = {
    "game_id": ("schedules", "game_id"),
    "team": ("teams", "team_abbr"),
    "opponent_team": ("teams", "team_abbr"),
    "recent_team": ("teams", "team_abbr"),
    "home_team": ("teams", "team_abbr"),
    "away_team": ("teams", "team_abbr"),
    "gave": ("teams", "team_abbr"),
    "received": ("teams", "team_abbr"),
}


def find_files() -> dict[str, list[Path]]:
    groups = defaultdict(list)
    for path in sorted(RAW_DIR.rglob("*.parquet")):
        folder = path.parent.relative_to(RAW_DIR).as_posix()
        name = folder.replace("-", "_").replace("/", "_")
        groups[name].append(path)
    if not groups:
        raise ValueError("No Parquet files found. Run collect-nfl-data.py first.")
    return dict(groups)


def read_dataset(paths: list[Path], inventory: list[dict]) -> pa.Table:
    tables = []
    for path in paths:
        try:
            table = pq.read_table(path)
            table.validate(full=True)
        except (OSError, pa.ArrowException) as error:
            raise ValueError(f"Could not read {path.name}: {error}") from error
        if tables and not table.schema.equals(tables[0].schema, check_metadata=False):
            raise ValueError(
                f"Schema mismatch: {path.name} differs from {paths[0].name}"
            )
        tables.append(table)
        inventory.append(
            {
                "file": path.relative_to(RAW_DIR).as_posix(),
                "rows": table.num_rows,
                "columns": table.num_columns,
                "bytes": path.stat().st_size,
            }
        )
    return pa.concat_tables(tables)


def inspect_columns(name: str, frame: pd.DataFrame) -> list[dict]:
    results = []
    for column, values in frame.items():
        missing = int(values.isna().sum())
        percent = round(100 * missing / len(frame), 3) if len(frame) else None
        dtype = values.dtype.pyarrow_dtype
        has_range = (
            pa.types.is_integer(dtype)
            or pa.types.is_floating(dtype)
            or pa.types.is_date(dtype)
        )
        results.append(
            {
                "dataset": name,
                "column": column,
                "type": str(dtype),
                "missing": missing,
                "missing_percent": percent,
                "distinct_non_null": values.nunique(),
                "minimum": values.min() if has_range else None,
                "maximum": values.max() if has_range else None,
            }
        )
    return results


def check_duplicates(name: str, frame: pd.DataFrame) -> dict:
    keys = IDENTIFIERS[name]
    ids = frame[keys]
    complete = ids.dropna()
    repeated = int(complete.duplicated().sum())
    return {
        "dataset": name,
        "identifier_columns": " + ".join(keys),
        "incomplete_ids": len(ids) - len(complete),
        "distinct_complete_ids": len(complete) - repeated,
        "repeated_complete_ids": repeated,
        "exact_duplicate_rows": int(frame.duplicated().sum()),
    }


def check_relationships(identifiers: dict[tuple[str, str], set]) -> list[dict]:
    results = []
    for (name, column), values in identifiers.items():
        if column not in REFERENCES:
            continue
        target = REFERENCES[column]
        if name == target[0]:
            continue
        unmatched = values - identifiers[target]
        results.append(
            {
                "dataset": name,
                "column": column,
                "reference": ".".join(target),
                "distinct_non_null": len(values),
                "unmatched": len(unmatched),
                "unmatched_examples": ", ".join(
                    sorted(map(str, unmatched))[:SAMPLE_SIZE]
                ),
            }
        )
    return results


def inspect_data(groups: dict[str, list[Path]]) -> dict[str, pd.DataFrame]:
    inventory, summaries, columns, duplicates = [], [], [], []
    identifiers = {}
    reports = {}
    for name, paths in groups.items():
        table = read_dataset(paths, inventory)
        frame = table.to_pandas(types_mapper=pd.ArrowDtype)
        seasons = sorted(frame["season"].dropna().unique()) if "season" in frame else []
        summaries.append(
            {
                "dataset": name,
                "files": len(paths),
                "rows": len(frame),
                "columns": table.num_columns,
                "seasons": ", ".join(map(str, seasons)),
            }
        )
        columns.extend(inspect_columns(name, frame))
        duplicates.append(check_duplicates(name, frame))
        for column in frame.columns:
            if column in REFERENCES or (name, column) in REFERENCES.values():
                identifiers[name, column] = set(frame[column].dropna().unique())

        reports[f"samples/{name}"] = frame.sample(
            min(SAMPLE_SIZE, len(frame)), random_state=42
        )

    reports["file_summary"] = pd.DataFrame(inventory)
    reports["dataset_summary"] = pd.DataFrame(summaries)
    column_info = pd.DataFrame(columns)
    reports["column_information"] = column_info
    reports["missing_values"] = column_info[column_info["missing"] > 0]
    reports["duplicate_summary"] = pd.DataFrame(duplicates)
    reports["relationships"] = pd.DataFrame(check_relationships(identifiers))
    return reports


def generate_report(reports: dict[str, pd.DataFrame]) -> None:
    for name, report in reports.items():
        path = REPORT_DIR / f"{name}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        report.to_csv(path, index=False, encoding="utf-8-sig")


def main() -> int:
    try:
        groups = find_files()
        missing = IDENTIFIERS.keys() - groups.keys()
        unknown = groups.keys() - IDENTIFIERS.keys()
        if missing or unknown:
            raise ValueError(
                f"Missing datasets: {sorted(missing)}. Unknown: {sorted(unknown)}"
            )
        reports = inspect_data(groups)
        generate_report(reports)
    except (OSError, ValueError, KeyError, pa.ArrowException) as error:
        print(f"Inspection failed: {error}")
        return 1

    summary = reports["dataset_summary"]
    print(summary[["dataset", "files", "rows", "columns"]].to_string(index=False))
    print(f"\n{summary['files'].sum()} files, {summary['rows'].sum():,} rows")
    duplicates = reports["duplicate_summary"]
    print(f"Rows with incomplete identifiers: {duplicates['incomplete_ids'].sum()}")
    print(f"Extra exact duplicates: {duplicates['exact_duplicate_rows'].sum()}")
    relationships = reports["relationships"]
    print(
        f"Relationships with unmatched values: {(relationships['unmatched'] > 0).sum()} of {len(relationships)}"
    )
    print(f"Reports: {REPORT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

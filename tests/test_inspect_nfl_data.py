from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "src/sports_tool/inspect-nfl-data.py"
spec = spec_from_file_location("inspect_nfl_data", SCRIPT)
inspector = module_from_spec(spec)
spec.loader.exec_module(inspector)


def test_profile_distinguishes_repeated_ids_from_duplicate_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(inspector, "RAW_DIR", tmp_path)
    folder = tmp_path / "player-stats" / "weekly"
    folder.mkdir(parents=True)
    first = pa.table(
        {
            "player_id": ["one", "one", None],
            "game_id": ["g1", "g1", "g2"],
            "yards": [0, 4, None],
        }
    )
    pq.write_table(first, folder / "a.parquet")
    pq.write_table(first.slice(0, 1), folder / "b.parquet")
    (tmp_path / "schedules").mkdir()
    pq.write_table(pa.table({"game_id": ["g1"]}), tmp_path / "schedules/games.parquet")

    reports = inspector.inspect_data(inspector.find_files())
    summary = (
        reports["duplicate_summary"].set_index("dataset").loc["player_stats_weekly"]
    )
    assert summary["incomplete_ids"] == 1
    assert summary["repeated_complete_ids"] == 2
    assert summary["exact_duplicate_rows"] == 1
    yards = reports["missing_values"].set_index("column").loc["yards"]
    assert yards["missing_percent"] == 25
    assert yards["minimum"] == 0
    assert reports["relationships"]["unmatched_examples"].tolist() == ["g2"]


def test_schema_change_names_both_files(tmp_path, monkeypatch):
    monkeypatch.setattr(inspector, "RAW_DIR", tmp_path)
    paths = [tmp_path / "a.parquet", tmp_path / "b.parquet"]
    pq.write_table(pa.table({"season": [2024]}), paths[0])
    pq.write_table(pa.table({"season": ["2025"]}), paths[1])
    with pytest.raises(
        ValueError, match=r"Schema mismatch: b\.parquet differs from a\.parquet"
    ):
        inspector.read_dataset(paths, [])


def test_unreadable_file_is_identified(tmp_path):
    path = tmp_path / "broken.parquet"
    path.write_bytes(b"incomplete data")
    with pytest.raises(ValueError, match=r"Could not read broken\.parquet"):
        inspector.read_dataset([path], [])

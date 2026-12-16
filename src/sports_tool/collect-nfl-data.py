"""Download NFL statistics and reference data from nflverse."""

from collections import Counter
from datetime import date
from http.client import HTTPException
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pyarrow.parquet as pq
from pyarrow import ArrowException

URL = "https://github.com/nflverse/nflverse-data/releases/download"
OUTPUT_DIR = Path(__file__).resolve().parents[2] / "data" / "raw" / "nfl"
START_YEAR = 2020
END_YEAR = 2026
OVERWRITE = False  # Set to True to refresh historical seasons too.

STAT_FOLDERS = {
    "week": "weekly",
    "reg": "regular",
    "post": "postseason",
    "regpost": "combined",
}
REFERENCE_FILES = {
    "schedules": "games.parquet",
    "teams": "teams_colors_logos.parquet",
    "trades": "trades.parquet",
}


def datasets():
    today = date.today()
    # January and February games belong to the previous year's NFL season.
    current_season = today.year - 1 if today.month <= 2 else today.year
    for kind in ("player", "team"):
        tag = f"stats_{kind}"
        for summary, folder in STAT_FOLDERS.items():
            for season in range(START_YEAR, END_YEAR + 1):
                filename = f"{tag}_{summary}_{season}.parquet"
                path = OUTPUT_DIR / f"{kind}-stats" / folder / filename
                yield tag, path, OVERWRITE or season == current_season

    for tag, filename in REFERENCE_FILES.items():
        yield tag, OUTPUT_DIR / tag / filename, True


def download(tag: str, destination: Path, refresh: bool) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    exists = destination.is_file()
    if exists and not refresh:
        return "Skipped"

    request = Request(
        f"{URL}/{tag}/{destination.name}", headers={"User-Agent": "SportStat-491Final"}
    )
    # Keep the original until the entire replacement has been read successfully.
    with NamedTemporaryFile(
        dir=destination.parent, suffix=".part", delete_on_close=False
    ) as temp:
        try:
            with urlopen(request, timeout=60) as response:
                copyfileobj(response, temp)
        except HTTPError as error:
            if error.code == 404:
                return "Unavailable"
            raise
        temp.close()
        path = Path(temp.name)
        pq.read_table(path).validate(full=True)
        path.replace(destination)
    return "Updated" if exists else "Downloaded"


def main() -> int:
    counts = Counter()
    for tag, destination, refresh in datasets():
        try:
            status = download(tag, destination, refresh)
            print(f"{status}: {destination.relative_to(OUTPUT_DIR)}")
        except (OSError, HTTPException, ArrowException, ValueError) as error:
            status = "Failed"
            print(f"Failed: {destination.name} ({error})")
        counts[status] += 1

    print(f"\nNFL data collection ({START_YEAR}-{END_YEAR})")
    print(f"Files requested: {counts.total()}")
    for status in ("Downloaded", "Updated", "Skipped", "Unavailable", "Failed"):
        print(f"{status}: {counts[status]}")
    return 1 if counts["Failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

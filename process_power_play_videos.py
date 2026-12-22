
#!/usr/bin/env python3

# ============================================================
# NHL POWER PLAY LIBRARY
# Collect NHL power-play goals, download highlights,
# trim videos, and upload to Cloudflare R2.
#
# Manual date entry only.
# Uploads the CSV to GitHub when the run finishes.
# No automatic scheduling.
# ============================================================


# ------------------------------------------------------------
# 1. IMPORTS
# ------------------------------------------------------------

import os
import sys
import csv
import json
import time
import ssl
import certifi
import shutil
import tempfile
import subprocess

from pathlib import Path
from datetime import datetime
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError


# ------------------------------------------------------------
# 2. SETTINGS
# ------------------------------------------------------------

# Your project folder (the GitHub repository)
REPO_DIR = Path.home() / "Documents/hockey/nhl-pp-goal-clips"

CSV_FILE = REPO_DIR / "pp_goal_clips.csv"

NHL_BASE = "https://api-web.nhle.com/v1"

BRIGHTCOVE_PLAYER = (
    "https://players.brightcove.net/6415718365001/"
    "EXtG1xJ7H_default/index.html?videoId="
)

# Video settings
VIDEO_LENGTH_SECONDS = 100
MAX_VIDEO_SIZE_MB = 100

# TESTING:
# 1 = process one video
# None = process every outstanding video
TEST_LIMIT = None

# Only collect power-play goals
POWER_PLAY_ONLY = True

# Cloudflare R2
R2_ACCOUNT_ID = "0a6005a0a1780242c630356790f77a06"
R2_BUCKET = "power-play-videos"

R2_ENDPOINT = (
    f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
)

R2_PUBLIC_BASE_URL = (
    "https://pub-713a75863afd4aac93021f7aef834fba.r2.dev"
)

# Local executables
HOME = Path.home()

YTDLP = HOME / "yt-dlp-env/bin/yt-dlp"
PYTHON = HOME / "yt-dlp-env/bin/python"

FFMPEG = Path("/opt/homebrew/bin/ffmpeg")
FFPROBE = Path("/opt/homebrew/bin/ffprobe")

# Temporary downloads
TEMP_FOLDER = REPO_DIR / "temp_videos"

# CSV columns
CSV_COLUMNS = [
    "game_date",
    "game_id",
    "matchup",
    "period",
    "time_in_period",
    "team",
    "scorer",
    "strength",
    "away_score",
    "home_score",
    "player_url",
    "clip_url",
    "processed_video_url",
    "in_r2",
]


# ------------------------------------------------------------
# 3. LOAD CREDENTIALS FROM ~/.Renviron
# ------------------------------------------------------------

def load_renviron():

    """Load the R2 credentials from ~/.Renviron, overriding stale shell values."""

    renviron_file = HOME / ".Renviron"

    if not renviron_file.exists():
        raise FileNotFoundError(
            "Could not find ~/.Renviron. R2 credentials are required."
        )

    with open(renviron_file, "r", encoding="utf-8") as f:

        for line in f:

            line = line.strip()

            if not line or line.startswith("#"):
                continue

            if "=" not in line:
                continue

            key, value = line.split("=", 1)

            key = key.strip()
            value = value.strip().strip('"').strip("'")

            if key in ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
                # Always prefer ~/.Renviron over potentially stale shell values.
                os.environ[key] = value

    if not os.getenv("R2_ACCESS_KEY_ID"):
        raise RuntimeError("R2_ACCESS_KEY_ID is missing from ~/.Renviron.")

    if not os.getenv("R2_SECRET_ACCESS_KEY"):
        raise RuntimeError("R2_SECRET_ACCESS_KEY is missing from ~/.Renviron.")

    print("R2 credentials loaded from ~/.Renviron.")


load_renviron()


# ------------------------------------------------------------
# 4. START-UP CHECKS
# ------------------------------------------------------------

def check_setup():

    print("\nChecking software...")

    required_files = [
        YTDLP,
        FFMPEG,
        FFPROBE,
    ]

    for file in required_files:

        if not file.exists():
            raise FileNotFoundError(
                f"Required program not found: {file}"
            )

    try:
        import boto3
    except ImportError:
        raise RuntimeError(
            "boto3 is missing. Install it using:\n"
            "~/yt-dlp-env/bin/pip install boto3"
        )

    access_key = os.getenv("R2_ACCESS_KEY_ID")
    secret_key = os.getenv("R2_SECRET_ACCESS_KEY")

    if not access_key or not secret_key:
        raise RuntimeError(
            "Cloudflare R2 credentials were not found.\n"
            "Check your ~/.Renviron file."
        )

    print("yt-dlp:", run_version([str(YTDLP), "--version"]))
    print("FFmpeg:", FFMPEG)
    print("SSL certificates:", certifi.where())
    print("CSV:", CSV_FILE)

    TEMP_FOLDER.mkdir(exist_ok=True)


def run_version(command):

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=True
    )

    return result.stdout.strip()


# ------------------------------------------------------------
# 5. NHL API REQUEST
# ------------------------------------------------------------

def get_json(url):

    headers = {
        "User-Agent": "NHL-Power-Play-Library/1.0",
        "Accept": "application/json",
    }

    request = Request(
        url,
        headers=headers
    )

    # IMPORTANT:
    # Use certifi's certificate bundle to fix the SSL
    # verification error encountered with the NHL API.

    ssl_context = ssl.create_default_context(
        cafile=certifi.where()
    )

    last_error = None

    for attempt in range(1, 4):

        try:

            with urlopen(
                request,
                timeout=30,
                context=ssl_context
            ) as response:

                return json.loads(
                    response.read().decode("utf-8")
                )

        except Exception as error:

            last_error = error

            print(
                f"NHL request attempt {attempt} failed: "
                f"{error}"
            )

            if attempt < 3:
                time.sleep(3)

    raise RuntimeError(
        f"Unable to retrieve NHL data: {last_error}"
    )


def nhl_get(path):

    return get_json(
        f"{NHL_BASE}{path}"
    )


# ------------------------------------------------------------
# 6. SMALL HELPER FUNCTIONS
# ------------------------------------------------------------

def as_text(value):

    if value is None:
        return ""

    if isinstance(value, dict):

        if "default" in value:
            value = value["default"]
        else:
            return ""

    return str(value)


def get_started_game_ids(game_date):

    print("\nRetrieving NHL schedule...")

    schedule = nhl_get(
        f"/schedule/{game_date}"
    )

    game_week = schedule.get("gameWeek", [])

    selected_day = next(
        (
            day for day in game_week
            if day.get("date") == game_date
        ),
        None
    )

    if selected_day is None:
        return []

    games = selected_day.get("games", [])

    game_ids = []

    for game in games:

        state = game.get("gameState", "")

        if state not in ("FUT", "PRE"):

            game_id = game.get("id")

            if game_id:
                game_ids.append(str(game_id))

    return game_ids


# ------------------------------------------------------------
# 7. CREATE A GOAL RECORD
# ------------------------------------------------------------

def create_goal_row(
    goal,
    game_id,
    matchup,
    period_label,
    game_date
):

    scorer = as_text(
        goal.get("name")
    )

    if not scorer:

        first = as_text(
            goal.get("firstName")
        )

        last = as_text(
            goal.get("lastName")
        )

        scorer = f"{first} {last}".strip()

    highlight_clip = as_text(
        goal.get("highlightClip")
    )

    sharing_url = as_text(
        goal.get("highlightClipSharingUrl")
    )

    player_url = ""

    if highlight_clip:

        player_url = (
            BRIGHTCOVE_PLAYER + highlight_clip
        )

    clip_url = sharing_url or player_url

    return {
        "game_date": game_date,
        "game_id": str(game_id),
        "matchup": matchup,
        "period": period_label,
        "time_in_period": as_text(
            goal.get("timeInPeriod")
        ),
        "team": as_text(
            goal.get("teamAbbrev")
        ),
        "scorer": scorer,
        "strength": as_text(
            goal.get("strength")
        ),
        "away_score": as_text(
            goal.get("awayScore")
        ),
        "home_score": as_text(
            goal.get("homeScore")
        ),
        "player_url": player_url,
        "clip_url": clip_url,
        "processed_video_url": "",
        "in_r2": "FALSE",
    }


# ------------------------------------------------------------
# 8. GET GOALS FOR ONE GAME
# ------------------------------------------------------------

def get_goals_for_game(game_id, game_date):

    landing = nhl_get(
        f"/gamecenter/{game_id}/landing"
    )

    scoring = (
        landing.get("summary", {})
        .get("scoring", [])
    )

    if not scoring:
        return []

    away_team = (
        landing.get("awayTeam", {})
        .get("abbrev", "")
    )

    home_team = (
        landing.get("homeTeam", {})
        .get("abbrev", "")
    )

    matchup = f"{away_team} @ {home_team}"

    rows = []

    for period in scoring:

        descriptor = period.get(
            "periodDescriptor", {}
        )

        period_type = as_text(
            descriptor.get("periodType")
        )

        period_number = as_text(
            descriptor.get("number")
        )

        period_label = (
            f"{period_type}{period_number}"
        )

        for goal in period.get("goals", []):

            strength = as_text(
                goal.get("strength")
            ).lower()

            if POWER_PLAY_ONLY and strength != "pp":
                continue

            row = create_goal_row(
                goal,
                game_id,
                matchup,
                period_label,
                game_date
            )

            # Only keep goals with a Brightcove video ID.
            if row["player_url"]:
                rows.append(row)

    return rows


# ------------------------------------------------------------
# 9. COLLECT ALL GOALS FOR A DATE
# ------------------------------------------------------------

def collect_clips(game_date):

    game_ids = get_started_game_ids(
        game_date
    )

    print(
        f"\nGames found: {len(game_ids)}"
    )

    if not game_ids:
        print("No completed or started games found.")
        return []

    all_goals = []

    for index, game_id in enumerate(game_ids, start=1):

        print(
            f"\nChecking game {index}/{len(game_ids)} "
            f"(ID: {game_id})"
        )

        try:

            goals = get_goals_for_game(
                game_id,
                game_date
            )

            print(
                f"Power-play highlights found: {len(goals)}"
            )

            all_goals.extend(goals)

        except Exception as error:

            print(
                f"Game {game_id} failed: {error}"
            )

    print(
        f"\nTotal eligible highlights: {len(all_goals)}"
    )

    return update_local_csv(all_goals)


# ------------------------------------------------------------
# 10. CSV MANAGEMENT
# ------------------------------------------------------------

def read_csv():

    if not CSV_FILE.exists():
        return []

    with open(
        CSV_FILE,
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as f:

        reader = csv.DictReader(f)

        rows = []

        for row in reader:

            cleaned = {
                column: row.get(column, "") or ""
                for column in CSV_COLUMNS
            }

            rows.append(cleaned)

    return rows


def goal_key(row):

    return (
        str(row.get("game_id", "")),
        str(row.get("period", "")),
        str(row.get("time_in_period", "")),
        str(row.get("team", "")),
    )


def save_csv(rows):

    with open(
        CSV_FILE,
        "w",
        newline="",
        encoding="utf-8"
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=CSV_COLUMNS
        )

        writer.writeheader()

        for row in rows:

            writer.writerow({
                column: row.get(column, "")
                for column in CSV_COLUMNS
            })


def update_local_csv(new_rows):

    existing_rows = read_csv()

    lookup = {
        goal_key(row): row
        for row in existing_rows
    }

    added = 0

    for new_row in new_rows:

        key = goal_key(new_row)

        if key in lookup:

            existing = lookup[key]

            for column in CSV_COLUMNS:

                new_value = new_row.get(column, "")

                if new_value:

                    if (
                        column != "processed_video_url"
                        or not existing.get(column)
                    ):
                        existing[column] = new_value

        else:

            lookup[key] = {
                column: new_row.get(column, "")
                for column in CSV_COLUMNS
            }

            added += 1

    all_rows = list(lookup.values())

    all_rows.sort(
        key=lambda row: (
            row.get("game_date", ""),
            row.get("game_id", ""),
            row.get("period", ""),
            row.get("time_in_period", ""),
        )
    )

    save_csv(all_rows)

    print("\nCSV updated.")
    print("New records added:", added)
    print("Total records:", len(all_rows))

    return all_rows


# ------------------------------------------------------------
# 11. CONNECT TO CLOUDFLARE R2
# ------------------------------------------------------------

def connect_r2():

    import boto3

    print("\nConnecting to Cloudflare R2...")

    # These are the credentials explicitly loaded from ~/.Renviron above.
    s3 = boto3.client(
        "s3",
        endpoint_url=R2_ENDPOINT,
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        verify=certifi.where(),
    )

    # Use list_objects_v2 for the connection test. head_bucket can return
    # 403 with this R2 token even when bucket object listing is permitted.
    response = s3.list_objects_v2(
        Bucket=R2_BUCKET,
        MaxKeys=5
    )

    print("SUCCESS: R2 connection confirmed.")
    print("Bucket:", R2_BUCKET)
    print("Objects returned:", len(response.get("Contents", [])))

    return s3


# ------------------------------------------------------------
# 12. GET EXISTING R2 VIDEOS
# ------------------------------------------------------------

def get_existing_r2_videos(s3):

    print("\nChecking existing R2 videos...")

    existing = set()

    paginator = s3.get_paginator(
        "list_objects_v2"
    )

    for page in paginator.paginate(
        Bucket=R2_BUCKET
    ):

        for item in page.get("Contents", []):

            key = item["Key"]

            if key.lower().endswith(".mp4"):
                existing.add(key)

    print(
        f"Videos already in R2: {len(existing)}"
    )

    return existing


# ------------------------------------------------------------
# 13. EXTRACT BRIGHTCOVE VIDEO ID
# ------------------------------------------------------------

def get_video_id(player_url):

    if not player_url:
        return None

    marker = "videoId="

    if marker not in player_url:
        return None

    video_id = player_url.split(
        marker,
        1
    )[1].split("&", 1)[0]

    return video_id.strip() or None


# ------------------------------------------------------------
# 14. DOWNLOAD VIDEO USING YT-DLP
# ------------------------------------------------------------

def download_video(player_url, output_folder):

    output_template = str(
        output_folder / "download.%(ext)s"
    )

    command = [
        str(YTDLP),
        "--no-playlist",
        "--no-warnings",
        "--no-progress",
        "--force-overwrites",
        "--merge-output-format",
        "mp4",
        "-o",
        output_template,
        player_url,
    ]

    # Make certifi available to libraries using standard
    # Python/OpenSSL certificate environment variables.

    env = os.environ.copy()

    env["SSL_CERT_FILE"] = certifi.where()
    env["REQUESTS_CA_BUNDLE"] = certifi.where()
    env["CURL_CA_BUNDLE"] = certifi.where()

    print("\nDownloading Brightcove video...")

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=env,
    )

    if result.returncode != 0:

        print(result.stdout[-3000:])
        print(result.stderr[-3000:])

        raise RuntimeError(
            "yt-dlp download failed."
        )

    downloaded_files = [
        file for file in output_folder.iterdir()
        if file.is_file()
        and file.name.startswith("download.")
    ]

    if not downloaded_files:
        raise RuntimeError(
            "yt-dlp completed but no video file was found."
        )

    downloaded_files.sort(
        key=lambda file: file.stat().st_mtime,
        reverse=True
    )

    return downloaded_files[0]


# ------------------------------------------------------------
# 15. GET VIDEO DURATION
# ------------------------------------------------------------

def get_video_duration(video_file):

    command = [
        str(FFPROBE),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video_file),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=True,
    )

    duration = float(
        result.stdout.strip()
    )

    if duration <= 0:
        raise RuntimeError(
            "Invalid video duration."
        )

    return duration


# ------------------------------------------------------------
# 16. TRIM FINAL 100 SECONDS AND ENCODE MP4
# ------------------------------------------------------------

def trim_video(input_file, output_file):

    duration = get_video_duration(
        input_file
    )

    start_time = max(
        0,
        duration - VIDEO_LENGTH_SECONDS
    )

    print(
        f"Original duration: {duration:.1f} seconds"
    )

    print(
        f"Starting trim at: {start_time:.1f} seconds"
    )

    command = [
        str(FFMPEG),
        "-y",
        "-ss",
        str(start_time),
        "-i",
        str(input_file),
        "-t",
        str(VIDEO_LENGTH_SECONDS),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_file),
    ]

    print("\nTrimming and encoding video...")

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:

        print(result.stderr[-3000:])

        raise RuntimeError(
            "FFmpeg video processing failed."
        )

    if not output_file.exists():
        raise RuntimeError(
            "FFmpeg did not create the output video."
        )

    size_mb = (
        output_file.stat().st_size / 1_000_000
    )

    print(
        f"Processed video size: {size_mb:.2f} MB"
    )

    if size_mb > MAX_VIDEO_SIZE_MB:

        raise RuntimeError(
            f"Video exceeds {MAX_VIDEO_SIZE_MB} MB."
        )

    return output_file


# ------------------------------------------------------------
# 17. UPLOAD TO R2
# ------------------------------------------------------------

def upload_to_r2(s3, video_file, video_id):

    object_key = f"{video_id}.mp4"

    print(
        f"\nUploading {object_key} to R2..."
    )

    s3.upload_file(
        str(video_file),
        R2_BUCKET,
        object_key,
        ExtraArgs={
            "ContentType": "video/mp4"
        }
    )

    public_url = (
        f"{R2_PUBLIC_BASE_URL}/{object_key}"
    )

    print("Upload successful.")
    print("Public URL:", public_url)

    return public_url


# ------------------------------------------------------------
# 18. UPDATE CSV VIDEO URL
# ------------------------------------------------------------

def update_processed_url(video_id, public_url):

    rows = read_csv()

    for row in rows:

        existing_id = get_video_id(
            row.get("player_url", "")
        )

        if existing_id == video_id:

            row["processed_video_url"] = public_url
            row["in_r2"] = "TRUE"

    save_csv(rows)


def sync_csv_r2_status(existing_r2):

    """Refresh in_r2 for every CSV record using the live R2 object listing."""

    rows = read_csv()
    true_count = 0
    false_count = 0

    for row in rows:

        video_id = get_video_id(row.get("player_url", ""))
        object_key = f"{video_id}.mp4" if video_id else ""

        if object_key and object_key in existing_r2:

            row["in_r2"] = "TRUE"
            row["processed_video_url"] = (
                f"{R2_PUBLIC_BASE_URL}/{object_key}"
            )
            true_count += 1

        else:

            row["in_r2"] = "FALSE"
            false_count += 1

    save_csv(rows)

    print("\nCSV R2 status refreshed:")
    print("  TRUE:", true_count)
    print("  FALSE:", false_count)

    return rows


# ------------------------------------------------------------
# GITHUB SYNC
# ------------------------------------------------------------

def run_git(*args):

    """Run a git command in the project folder and return its output."""

    env = os.environ.copy()

    # Fail with a message instead of waiting for a password.
    env["GIT_TERMINAL_PROMPT"] = "0"

    result = subprocess.run(
        ["git", "-C", str(REPO_DIR), *args],
        capture_output=True,
        text=True,
        env=env,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed:\n{result.stderr.strip()}"
        )

    return result.stdout.strip()


def pull_from_github():

    """Get the latest files before the CSV is changed."""

    print("\nGetting the latest files from GitHub...")

    run_git("pull", "--rebase", "--autostash")

    if run_git("diff", "--name-only", "--diff-filter=U"):
        raise RuntimeError(
            "There is a merge conflict. Resolve it before running again."
        )


def push_csv_to_github():

    """Commit the CSV if it changed, then push."""

    print("\nUploading the CSV to GitHub...")

    csv_name = CSV_FILE.name

    run_git("add", csv_name)

    if run_git("status", "--porcelain", "--", csv_name):

        message = f"Update clip list {datetime.now():%Y-%m-%d %H:%M}"

        run_git("commit", "-m", message, "--", csv_name)

    # Also sends any earlier commit that failed to upload.
    run_git("push")

    print("GitHub is up to date.")


# ------------------------------------------------------------
# 19. PROCESS VIDEOS
# ------------------------------------------------------------

def process_all_videos(rows, game_date):

    s3 = connect_r2()

    existing_r2 = get_existing_r2_videos(
        s3
    )

    # Refresh TRUE/FALSE status for every goal using the live bucket contents.
    rows = sync_csv_r2_status(existing_r2)

    # Only process the chosen date, so that videos you removed
    # for other dates are not uploaded again.

    eligible_rows = [
        row for row in rows
        if row.get("player_url")
        and row.get("game_date") == game_date
    ]

    print(
        f"\nVideos available in CSV: {len(eligible_rows)}"
    )

    processed_count = 0
    uploaded_count = 0
    skipped_count = 0
    failed_count = 0

    for index, row in enumerate(
        eligible_rows,
        start=1
    ):

        video_id = get_video_id(
            row.get("player_url", "")
        )

        if not video_id:
            continue

        object_key = f"{video_id}.mp4"

        public_url = (
            f"{R2_PUBLIC_BASE_URL}/{object_key}"
        )

        print("\n" + "=" * 55)
        print(
            f"VIDEO {index}/{len(eligible_rows)}"
        )
        print("=" * 55)

        print("Scorer:", row.get("scorer", ""))
        print("Game:", row.get("matchup", ""))
        print("Date:", row.get("game_date", ""))
        print("Video ID:", video_id)

        # If video is already in R2, update the CSV and skip.

        if object_key in existing_r2:

            print(
                "Video already exists in R2. Skipping download."
            )

            update_processed_url(
                video_id,
                public_url
            )

            skipped_count += 1
            continue

        # It is not currently in R2. Keep the NHL record, but mark it FALSE.
        row["in_r2"] = "FALSE"

        if (
            TEST_LIMIT is not None
            and processed_count >= TEST_LIMIT
        ):

            print(
                "\nTest limit reached. Stopping."
            )

            break

        processed_count += 1

        try:

            with tempfile.TemporaryDirectory(
                dir=TEMP_FOLDER
            ) as temporary_directory:

                temp_path = Path(
                    temporary_directory
                )

                # Download original Brightcove video.

                downloaded_file = download_video(
                    row["player_url"],
                    temp_path
                )

                # Create processed MP4.

                processed_file = (
                    temp_path / f"{video_id}.mp4"
                )

                trim_video(
                    downloaded_file,
                    processed_file
                )

                # Upload processed MP4.

                public_url = upload_to_r2(
                    s3,
                    processed_file,
                    video_id
                )

                # Update CSV immediately after successful upload.

                update_processed_url(
                    video_id,
                    public_url
                )

                existing_r2.add(object_key)

                uploaded_count += 1

                print("\nVIDEO COMPLETED SUCCESSFULLY")

        except Exception as error:

            failed_count += 1

            print(
                f"\nVIDEO FAILED: {error}"
            )

            continue

    print("\n" + "=" * 55)
    print("VIDEO PROCESSING SUMMARY")
    print("=" * 55)

    print("Videos examined:", len(eligible_rows))
    print("Videos attempted:", processed_count)
    print("Videos uploaded:", uploaded_count)
    print("Already in R2:", skipped_count)
    print("Failed:", failed_count)

    print("=" * 55)


# ------------------------------------------------------------
# 20. MANUAL DATE ENTRY
# ------------------------------------------------------------

def get_manual_date():

    print("\nEnter the NHL game date to collect.")
    print("Format: YYYY-MM-DD")
    print("Example: 2026-12-20")

    while True:

        game_date = input(
            "\nGame date: "
        ).strip()

        try:

            datetime.strptime(
                game_date,
                "%Y-%m-%d"
            )

            return game_date

        except ValueError:

            print(
                "Invalid date. Please use YYYY-MM-DD."
            )


# ------------------------------------------------------------
# 21. MAIN PROGRAM
# ------------------------------------------------------------

def main():

    print("\n")
    print("=" * 55)
    print("NHL POWER PLAY LIBRARY VIDEO PROCESSOR")
    print("=" * 55)

    check_setup()

    game_date = get_manual_date()

    pull_from_github()

    print(
        f"\nSelected date: {game_date}"
    )

    # Collect clips and update local CSV.

    rows = collect_clips(
        game_date
    )

    if not rows:

        print(
            "\nNo CSV records available to process."
        )

        push_csv_to_github()

        return

    # Process outstanding videos for the chosen date.

    process_all_videos(rows, game_date)

    push_csv_to_github()

    print("\n")
    print("=" * 55)
    print("PROCESSING RUN FINISHED")
    print("=" * 55)


# ------------------------------------------------------------
# 22. RUN
# ------------------------------------------------------------

if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        print("\nProcessing cancelled by user.")

    except Exception as error:

        print("\n")
        print("=" * 55)
        print("PROCESSING ERROR")
        print("=" * 55)
        print(error)

        sys.exit(1)

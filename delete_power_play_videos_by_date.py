
#!/usr/bin/env python3

"""
POWER PLAY LIBRARY
Delete R2 videos for one game date.

- Retains all CSV records.
- Retains processed_video_url history.
- Uses the confirmed working R2 connection.
- Updates in_r2 only after confirming deletion.
- Uploads the CSV to GitHub afterwards.
"""

import csv
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, unquote

try:
    import boto3
except ImportError:
    print("ERROR: boto3 is not installed.")
    print("Run: ~/yt-dlp-env/bin/python -m pip install boto3")
    sys.exit(1)


# ------------------------------------------------------------
# SETTINGS
# ------------------------------------------------------------

# Your project folder (the GitHub repository)
REPO_DIR = Path.home() / "Documents/hockey/nhl-pp-goal-clips"

CSV_FILE = REPO_DIR / "pp_goal_clips.csv"

R2_ACCOUNT_ID = "0a6005a0a1780242c630356790f77a06"
R2_BUCKET = "power-play-videos"

R2_ENDPOINT = (
    f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
)


# ------------------------------------------------------------
# LOAD CREDENTIALS
# ------------------------------------------------------------

def load_renviron():

    path = Path.home() / ".Renviron"

    if not path.exists():
        raise FileNotFoundError("Could not find ~/.Renviron")

    for raw in path.read_text(encoding="utf-8").splitlines():

        line = raw.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)

        key = key.strip()
        value = value.strip().strip('"').strip("'")

        if key in ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
            os.environ[key] = value

    access = os.getenv("R2_ACCESS_KEY_ID")
    secret = os.getenv("R2_SECRET_ACCESS_KEY")

    if not access or not secret:
        raise RuntimeError(
            "R2 credentials missing from ~/.Renviron"
        )

    print("Credentials loaded from ~/.Renviron.")
    print("Access key present:", bool(access))
    print("Secret key present:", bool(secret))


# ------------------------------------------------------------
# CONNECT TO R2
# ------------------------------------------------------------

def connect_r2():

    load_renviron()

    client = boto3.client(
        "s3",
        endpoint_url=R2_ENDPOINT,
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )

    # Use the same test that succeeded in test_r2_connection.py.
    response = client.list_objects_v2(
        Bucket=R2_BUCKET,
        MaxKeys=5
    )

    print("\nSUCCESS: R2 connection confirmed.")
    print(
        "Objects returned:",
        len(response.get("Contents", []))
    )

    return client


# ------------------------------------------------------------
# GET VIDEO FILENAME FROM URL
# ------------------------------------------------------------

def filename_from_url(url):

    if not url:
        return None

    filename = unquote(
        Path(urlparse(url.strip()).path).name
    )

    if re.fullmatch(r"\d+\.mp4", filename, re.I):
        return filename

    return None


# ------------------------------------------------------------
# LOAD CSV RECORDS FOR DATE
# ------------------------------------------------------------

def load_matching_rows(game_date):

    if not CSV_FILE.exists():
        raise FileNotFoundError(
            f"CSV not found: {CSV_FILE}"
        )

    with CSV_FILE.open(
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as f:

        reader = csv.DictReader(f)

        if not reader.fieldnames:
            raise RuntimeError("CSV has no header.")

        required = {
            "game_date",
            "processed_video_url"
        }

        missing = required - set(reader.fieldnames)

        if missing:
            raise RuntimeError(
                "CSV missing columns: "
                + ", ".join(sorted(missing))
            )

        fieldnames = list(reader.fieldnames)

        if "in_r2" not in fieldnames:
            fieldnames.append("in_r2")

        rows = list(reader)

    selected = {}
    date_row_indexes = []

    for index, row in enumerate(rows):

        if (row.get("game_date") or "").strip() != game_date:
            continue

        date_row_indexes.append(index)

        filename = filename_from_url(
            row.get("processed_video_url", "")
        )

        if filename:
            selected.setdefault(filename, []).append(index)

    return rows, fieldnames, selected, date_row_indexes


# ------------------------------------------------------------
# SAVE CSV
# ------------------------------------------------------------

def save_csv(rows, fieldnames):

    with CSV_FILE.open(
        "w",
        newline="",
        encoding="utf-8"
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
            extrasaction="ignore"
        )

        writer.writeheader()
        writer.writerows(rows)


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
# MAIN
# ------------------------------------------------------------

def main():

    print("\nPOWER PLAY LIBRARY - DELETE VIDEOS BY DATE")
    print("-------------------------------------------")

    game_date = input(
        "Enter game date (YYYY-MM-DD): "
    ).strip()

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", game_date):
        print("ERROR: Use YYYY-MM-DD.")
        sys.exit(1)

    pull_from_github()

    rows, fieldnames, selected, date_row_indexes = (
        load_matching_rows(game_date)
    )

    if not date_row_indexes:
        print("No CSV records found for that date.")
        return

    if not selected:
        print("No processed video URLs found for that date.")
        return

    print("\nGame date:", game_date)
    print("Unique videos identified:", len(selected))

    for filename in sorted(selected):
        print(" ", filename)

    print("\nCSV records will be retained.")
    print("Historical video URLs will be retained.")

    confirmation = input(
        '\nType DELETE to permanently delete these videos: '
    ).strip()

    if confirmation != "DELETE":
        print("Cancelled. No files were deleted.")
        return

    # Connect before modifying the CSV.
    s3 = connect_r2()

    deleted = missing = failed = 0

    # Process each unique video.
    for filename in sorted(selected):

        try:

            # Check whether the object exists.
            try:
                s3.head_object(
                    Bucket=R2_BUCKET,
                    Key=filename
                )
                exists = True

            except s3.exceptions.ClientError as error:

                status = error.response.get(
                    "ResponseMetadata", {}
                ).get("HTTPStatusCode")

                code = error.response.get(
                    "Error", {}
                ).get("Code")

                if status == 404 or code in (
                    "404",
                    "NoSuchKey",
                    "NotFound"
                ):
                    exists = False
                else:
                    raise

            if not exists:

                print("NOT FOUND:", filename)

                for index in selected[filename]:
                    rows[index]["in_r2"] = "FALSE"

                missing += 1
                continue

            # Delete the object.
            s3.delete_object(
                Bucket=R2_BUCKET,
                Key=filename
            )

            # Confirm that it is gone.
            try:
                s3.head_object(
                    Bucket=R2_BUCKET,
                    Key=filename
                )

                raise RuntimeError(
                    "Object still exists after deletion."
                )

            except s3.exceptions.ClientError as error:

                status = error.response.get(
                    "ResponseMetadata", {}
                ).get("HTTPStatusCode")

                code = error.response.get(
                    "Error", {}
                ).get("Code")

                if status != 404 and code not in (
                    "404",
                    "NoSuchKey",
                    "NotFound"
                ):
                    raise

            print("DELETED:", filename)

            for index in selected[filename]:
                rows[index]["in_r2"] = "FALSE"

            deleted += 1

        except Exception as error:

            print("FAILED:", filename, "|", error)

            failed += 1

    # Save CSV only after processing.
    save_csv(rows, fieldnames)

    print("\n-------------------------------------------")
    print("DELETION SUMMARY")
    print("-------------------------------------------")

    print("Game date:", game_date)
    print("Videos deleted:", deleted)
    print("Videos already missing:", missing)
    print("Failures:", failed)
    print("CSV records retained: Yes")
    print("Historical URLs retained: Yes")

    print("\nCSV updated:", CSV_FILE)

    push_csv_to_github()


if __name__ == "__main__":

    try:
        main()

    except KeyboardInterrupt:
        print("\nCancelled by user.")

    except Exception as error:
        print("\nERROR:", error)
        sys.exit(1)

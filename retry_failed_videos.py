#!/usr/bin/env python3
"""
NHL POWER PLAY LIBRARY - RETRY FAILED VIDEOS

Reads pp_goal_clips.csv, lets you select a game with in_r2 = FALSE,
and retries only the outstanding videos from that game.

Place this file in the same project folder as:
    process_power_play_videos.py

Run with:
    ~/yt-dlp-env/bin/python retry_failed_videos.py
"""

import sys
import tempfile
from collections import defaultdict
from pathlib import Path

# The original processor contains the download, trim, encode, R2 and CSV
# functions. Importing it does not run its main() function.
REPO_DIR = Path.home() / "Documents/hockey/nhl-pp-goal-clips"
sys.path.insert(0, str(REPO_DIR))

try:
    import process_power_play_videos as processor
except ImportError as error:
    raise SystemExit(
        "\nCould not import process_power_play_videos.py.\n"
        "Make sure retry_failed_videos.py is in your project folder and "
        "the original script is named process_power_play_videos.py.\n"
        f"Details: {error}"
    )


def has_blank_processed_url(row):
    """A blank processed_video_url means this video has never been processed/uploaded."""
    return not str(row.get("processed_video_url", "") or "").strip()


def find_failed_games(rows):
    """Return rows with no processed video URL, grouped by game ID."""
    failed = [
        row for row in rows
        if has_blank_processed_url(row) and row.get("player_url")
    ]

    games = defaultdict(list)
    for row in failed:
        game_id = str(row.get("game_id", "")).strip()
        if game_id:
            games[game_id].append(row)

    return games


def choose_game(games):
    """Display failed games and ask which game to retry."""
    if not games:
        print("\nThere are no CSV records with a blank processed_video_url.")
        return None

    print("\nGames with blank processed_video_url")
    print("=" * 78)

    game_ids = sorted(
        games,
        key=lambda gid: (
            games[gid][0].get("game_date", ""),
            gid
        )
    )

    for game_id in game_ids:
        rows = games[game_id]
        game_date = rows[0].get("game_date", "")
        matchup = rows[0].get("matchup", "")
        video_ids = {
            processor.get_video_id(row.get("player_url", ""))
            for row in rows
        }
        video_ids.discard(None)

        print(
            f"Game ID: {game_id} | {game_date} | {matchup} "
            f"| Outstanding videos: {len(video_ids)}"
        )

    print("=" * 78)

    while True:
        selected = input(
            "\nEnter the game_id you want to retry (or Q to quit): "
        ).strip()

        if selected.upper() == "Q":
            return None

        if selected in games:
            return selected

        print("That game_id is not in the outstanding-games list. Try again.")


def retry_game(game_id, failed_rows):
    """Retry only the failed videos associated with the selected game."""
    print(f"\nPreparing retry for game ID: {game_id}")

    # Connect and check the live bucket before attempting downloads.
    s3 = processor.connect_r2()
    existing_r2 = processor.get_existing_r2_videos(s3)

    # Deduplicate video IDs in case the CSV contains repeated references.
    videos = {}
    for row in failed_rows:
        video_id = processor.get_video_id(row.get("player_url", ""))
        if video_id and video_id not in videos:
            videos[video_id] = row

    print(f"\nUnique outstanding videos for this game: {len(videos)}")

    attempted = 0
    uploaded = 0
    already_present = 0
    failed = 0

    for index, (video_id, row) in enumerate(videos.items(), start=1):
        object_key = f"{video_id}.mp4"
        public_url = f"{processor.R2_PUBLIC_BASE_URL}/{object_key}"

        print("\n" + "=" * 60)
        print(f"RETRY VIDEO {index}/{len(videos)}")
        print("=" * 60)
        print("Game:", row.get("matchup", ""))
        print("Date:", row.get("game_date", ""))
        print("Scorer:", row.get("scorer", ""))
        print("Video ID:", video_id)

        # The upload may have succeeded even if the earlier run reported
        # an error. Confirm against the current R2 bucket before retrying.
        if object_key in existing_r2:
            print("Video is already in R2. Updating CSV and skipping download.")
            processor.update_processed_url(video_id, public_url)
            already_present += 1
            continue

        attempted += 1

        try:
            with tempfile.TemporaryDirectory(
                dir=processor.TEMP_FOLDER
            ) as temporary_directory:

                temp_path = Path(temporary_directory)

                downloaded_file = processor.download_video(
                    row["player_url"],
                    temp_path
                )

                processed_file = temp_path / f"{video_id}.mp4"

                processor.trim_video(
                    downloaded_file,
                    processed_file
                )

                public_url = processor.upload_to_r2(
                    s3,
                    processed_file,
                    video_id
                )

                # Update the CSV immediately after a successful upload.
                processor.update_processed_url(video_id, public_url)
                existing_r2.add(object_key)
                uploaded += 1

                print("\nVIDEO COMPLETED SUCCESSFULLY")

        except Exception as error:
            failed += 1
            print(f"\nVIDEO FAILED AGAIN: {error}")
            print("The CSV record will remain marked FALSE.")
            continue

    print("\n" + "=" * 60)
    print("RETRY SUMMARY")
    print("=" * 60)
    print("Game ID:", game_id)
    print("Videos selected:", len(videos))
    print("Upload attempts:", attempted)
    print("Successfully uploaded:", uploaded)
    print("Already present in R2:", already_present)
    print("Failed again:", failed)
    print("=" * 60)


def main():
    print("\n")
    print("=" * 60)
    print("NHL POWER PLAY LIBRARY - RETRY FAILED VIDEOS")
    print("=" * 60)

    processor.check_setup()

    # Work from the latest CSV so that the retry does not overwrite
    # more recent changes already pushed to GitHub.
    processor.pull_from_github()

    rows = processor.read_csv()
    games = find_failed_games(rows)

    selected_game_id = choose_game(games)
    if selected_game_id is None:
        print("\nNo retry started.")
        return

    retry_game(selected_game_id, games[selected_game_id])

    # Push successful status changes, while leaving failed records FALSE.
    processor.push_csv_to_github()

    print("\nRetry run finished.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nRetry cancelled by user.")
    except Exception as error:
        print("\nRETRY PROCESSING ERROR")
        print(error)
        sys.exit(1)

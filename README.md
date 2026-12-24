# NHL Power Play Library

An automated NHL power-play goal video library that collects scoring data from the NHL API, processes video clips, stores them in Cloudflare R2, and displays them through a searchable web-based library.

The project is designed to build and maintain a historical collection of NHL power-play goals, providing an accessible resource for hockey coaching, video analysis, and special-teams research.

---

## 1. Project Overview

The NHL Power Play Library combines several technologies to automate the collection, processing, storage, and presentation of NHL power-play goal footage.

The workflow consists of five main components:

1. **NHL API:** Collects power-play goal information and game details.
2. **Python:** Processes the collected data and manages video downloads.
3. **yt-dlp:** Downloads the associated NHL video footage from Brightcove.
4. **FFmpeg:** Trims and converts videos into standardized MP4 files.
5. **Cloudflare R2:** Stores processed videos and provides public video URLs for the website.

The website reads the CSV database and displays only videos that have been successfully uploaded to Cloudflare R2.

---

## 2. Project Workflow

The overall process follows this sequence:

```text
             NHL API
                |
                v
       Collect Power Play Goals
                |
                v
          pp_goal_clips.csv
                |
                v
      Check Cloudflare R2 Storage
                |
         Video Not Found
                |
                v
         Extract Brightcove ID
                |
                v
              yt-dlp
                |
                v
       Download Original Video
                |
                v
             FFmpeg
                |
                v
       Trim Final 100 Seconds
                |
                v
        Convert to MP4 (H.264)
                |
                v
         Upload to Cloudflare R2
                |
                v
        Verify Successful Upload
                |
                v
       Update CSV Database
       processed_video_url
             in_r2 = TRUE
                |
                v
          GitHub Website
                |
                v
        NHL Power Play Library
```

This process maintains a historical record of NHL power-play goals, regardless of whether the associated video has been downloaded.

---

## 3. Data Management

### pp_goal_clips.csv

This is the central database for the project.

It contains the information collected from the NHL API and tracks the availability of processed video footage.

Important fields include:

| Column | Description |
|---|---|
| game_date | Date of the NHL game |
| game_id | Unique NHL game identifier |
| matchup | Away and home teams |
| period | Period in which the goal occurred |
| time_in_period | Time of the goal |
| team | Team scoring the goal |
| scorer | Player scoring the goal |
| strength | Scoring strength, including power-play status |
| away_score | Away team score |
| home_score | Home team score |
| player_url | Original NHL/Brightcove video reference |
| clip_url | Original video clip reference |
| processed_video_url | Public URL of the processed video in Cloudflare R2 |
| in_r2 | TRUE/FALSE indicator of whether the processed video exists in R2 |

**Important:** The CSV retains all collected power-play goal records. The `in_r2` column determines whether a video is available for the website.

- `TRUE`: The processed video has been successfully uploaded and verified.
- `FALSE`: The video is not currently available in Cloudflare R2.

This separation allows the database to maintain a complete historical record without requiring every goal to have an available video.

---

## 4. Video Processing

### process_power_play_videos.py

This is the primary video processing script.

It reads `pp_goal_clips.csv`, identifies goals requiring video processing, downloads the corresponding Brightcove footage, converts the video, and uploads the finished file to Cloudflare R2.

#### Processing steps

1. Reads the CSV database.
2. Identifies the Brightcove video ID from the video reference.
3. Checks whether the video already exists in Cloudflare R2.
4. Skips videos that have already been uploaded.
5. Downloads the original video using yt-dlp.
6. Uses FFmpeg to retain the final 100 seconds of footage.
7. Converts the video into MP4 format.
8. Uploads the processed video to Cloudflare R2.
9. Verifies the uploaded object.
10. Updates the CSV with the public video URL and availability status.

#### Video specifications

| Setting | Value |
|---|---|
| Output format | MP4 |
| Video codec | H.264 (libx264) |
| Encoding preset | Medium |
| CRF | 23 |
| Audio codec | AAC |
| Audio bitrate | 128 kbps |
| Video duration | Final 100 seconds |
| Maximum file size | 100 MB |
| Fast start | Enabled |

The `+faststart` setting moves the MP4 metadata to the beginning of the file, allowing videos to begin playing without downloading the entire file first.

#### Duplicate prevention

Before downloading a video, the script checks Cloudflare R2 for an existing video file.

Video files are named using their unique Brightcove video ID:

```text
VIDEO_ID.mp4
```

This prevents unnecessary downloads and duplicate uploads when the script is run multiple times.

The CSV is also saved as processing progresses so that completed work is retained if a later video encounters an error.

#### Testing

The script includes a test limit:

```python
TEST_LIMIT = 1
```

This processes only one video.

For normal processing, change it to:

```python
TEST_LIMIT = None
```

Optional validation settings are also available for checking a specific game date and expected number of videos.

---

## 5. Cloudflare R2 Storage

Cloudflare R2 is used to store the processed video files.

### Storage configuration

| Setting | Value |
|---|---|
| Bucket | power-play-videos |
| Storage provider | Cloudflare R2 |
| File format | MP4 |
| File naming | Brightcove Video ID |
| Public delivery | Cloudflare R2 public endpoint |

Public video URL structure:

```text
https://pub-713a75863afd4aac93021f7aef834fba.r2.dev/VIDEO_ID.mp4
```

The public URL is stored in the `processed_video_url` column of the CSV.

The website uses these URLs directly to stream video footage.

### Security

Cloudflare R2 credentials must never be stored in the GitHub repository or website source code.

Local credentials are stored in:

```text
~/.Renviron
```

The required environment variables are:

```text
R2_ACCESS_KEY_ID
R2_SECRET_ACCESS_KEY
R2_ACCOUNT_ID
R2_BUCKET
```

The Python scripts retrieve these credentials from the environment.

The public R2 endpoint can be included in the website because it provides read access to the video files without exposing account credentials.

---

## 6. Video Deletion and Maintenance

### delete_power_play_videos_by_date.py

This script allows videos to be removed from Cloudflare R2 based on their game date.

It is useful for managing storage and removing footage from specific dates without deleting the historical records from the CSV.

#### Processing steps

1. Reads `pp_goal_clips.csv`.
2. Identifies records matching the selected game date.
3. Retrieves the video ID from `processed_video_url`.
4. Checks whether the corresponding video exists in R2.
5. Deletes the video.
6. Verifies that the video has been removed.
7. Updates `in_r2` to `FALSE` once deletion is confirmed.

The original CSV records and historical video URLs are retained.

This means the project maintains a record of every collected goal, even when its video is no longer stored.

---

## 7. Website

### index.html

The website provides the user interface for browsing and watching NHL power-play goals.

It reads the CSV database and displays the available videos.

The website uses the `in_r2` column to determine which records should be displayed.

Only records with:

```text
in_r2 = TRUE
```

are included in the available video library.

Video playback is delivered directly from Cloudflare R2 using the `processed_video_url` field.

This approach keeps the website lightweight because video files are not stored in the GitHub repository.

### Website hosting

The website is hosted through GitHub Pages or Cloudflare Pages.

The repository contains the website code and CSV database, while Cloudflare R2 handles video storage and delivery.

---

## 8. Software Requirements

The project uses the following software:

| Software | Purpose |
|---|---|
| Python 3.13 | Video processing and automation |
| yt-dlp | Brightcove video downloads |
| FFmpeg | Video trimming and conversion |
| FFprobe | Video validation |
| boto3 | Cloudflare R2 connectivity |
| pandas | CSV data management |
| certifi | SSL certificate verification |
| Cloudflare R2 | Video storage |
| GitHub | Source code and website hosting |

### Python environment

The project uses a dedicated Python virtual environment:

```bash
~/yt-dlp-env/
```

The installed yt-dlp executable is:

```bash
~/yt-dlp-env/bin/yt-dlp
```

The scripts are run using the Python executable inside this environment to ensure the required packages are available.

---

## 9. Running the Scripts

Open Terminal and navigate to the project directory:

```bash
cd ~/Documents/hockey/nhl-pp-goal-clips
```

### Process videos

```bash
~/yt-dlp-env/bin/python process_power_play_videos.py
```

### Delete videos by game date

```bash
~/yt-dlp-env/bin/python delete_power_play_videos_by_date.py
```

The scripts use the configuration and credentials stored in the local environment.

---

## 10. GitHub Actions and Automation

GitHub Actions can be used to automate scheduled data collection and processing.

When configuring GitHub Actions, sensitive Cloudflare credentials should be stored as repository secrets.

Required secrets:

```text
R2_ACCESS_KEY_ID
R2_SECRET_ACCESS_KEY
```

Required repository variables:

```text
R2_ACCOUNT_ID
R2_BUCKET
```

These values should be passed to the Python scripts as environment variables.

This allows automated workflows to access Cloudflare R2 without committing credentials to GitHub.

---

## 11. Important Design Principles

The project follows several principles to maintain data integrity and reduce unnecessary processing.

**1. Maintain a complete historical database**

All collected NHL power-play goals remain in the CSV, even if their videos are unavailable.

**2. Avoid duplicate downloads**

The video processor checks Cloudflare R2 before downloading footage.

**3. Verify uploads**

The CSV is updated to indicate successful video availability only after the upload has been verified.

**4. Separate data from video storage**

The CSV and website are maintained in GitHub, while video files are stored in Cloudflare R2.

**5. Protect credentials**

Private R2 credentials remain outside the public repository.

**6. Preserve historical records**

Deleting a video does not delete its corresponding goal record from the CSV.

---

## 12. Future Development

Potential future improvements include:

- Automated daily NHL power-play goal collection.
- Expanded video analysis and tagging.
- Additional filtering and team-specific video libraries.
- Coaching and special-teams analysis tools.
- Improved video organization by season and team.
- Integration with player and team performance statistics.

---

## 13. Project Summary

The NHL Power Play Library is designed to provide a continuously growing collection of NHL power-play goal footage.

By combining NHL data collection, automated video processing, cloud storage, and a web-based interface, the project provides a practical resource for studying power-play scoring across the NHL.

**Technologies:** Python | NHL API | yt-dlp | FFmpeg | Cloudflare R2 | GitHub | HTML/CSS/JavaScript

**Project:** NHL Power Play Library

#!/usr/bin/env Rscript

# ============================================================
# NHL POWER-PLAY VIDEO PROCESSING
#
# Reads pp_goal_clips.csv and downloads any clips that are
# missing from videos/.
#
# Existing MP4 files are kept and skipped. The script does not
# re-encode or re-inspect the historical video archive.
#
# New videos:
#   - downloaded with yt-dlp
#   - trimmed to the final 100 seconds
#   - encoded as MP4 (H.264 video / AAC audio)
#   - checked with ffprobe
#   - limited to 100 MB
#
# Optional environment variables:
#   VIDEO_CHECK_DATE       e.g. 2026-12-08
#   EXPECTED_VIDEO_COUNT  e.g. 19
#
# These two variables are used by the manual GitHub workflow
# to verify a particular date's expected number of clips.
# ============================================================


# ------------------------------------------------------------
# SETTINGS
# ------------------------------------------------------------

CSV_FILE       <- "pp_goal_clips.csv"
OUTPUT_FOLDER  <- "videos"
LOG_FOLDER     <- "logs"

MAX_DURATION   <- 100
MAXIMUM_SIZE   <- 100 * 1000 * 1000  # 100 MB (decimal)

YTDLP  <- Sys.which("yt-dlp")
FFMPEG <- Sys.which("ffmpeg")
FFPROBE <- Sys.which("ffprobe")

CHECK_DATE <- Sys.getenv("VIDEO_CHECK_DATE", unset = "")
EXPECTED_VIDEO_COUNT <- Sys.getenv(
  "EXPECTED_VIDEO_COUNT",
  unset = ""
)

NEW_VIDEO_LOG <- file.path(LOG_FOLDER, "new_video_files.txt")


# ------------------------------------------------------------
# START-UP CHECKS
# ------------------------------------------------------------

dir.create(OUTPUT_FOLDER, showWarnings = FALSE, recursive = TRUE)
dir.create(LOG_FOLDER, showWarnings = FALSE, recursive = TRUE)

if (!file.exists(CSV_FILE)) {
  stop("CSV file not found: ", CSV_FILE)
}

if (!nzchar(YTDLP)) {
  stop("yt-dlp was not found. Install yt-dlp and try again.")
}

if (!nzchar(FFMPEG)) {
  stop("ffmpeg was not found. Install ffmpeg and try again.")
}

if (!nzchar(FFPROBE)) {
  stop("ffprobe was not found. Install ffmpeg and try again.")
}

writeLines(character(), NEW_VIDEO_LOG)

message("==============================================")
message("NHL POWER-PLAY VIDEO PROCESSING")
message("==============================================")
message("CSV: ", CSV_FILE)
message("Video folder: ", OUTPUT_FOLDER)
message("Maximum duration: ", MAX_DURATION, " seconds")
message("Maximum file size: ", MAXIMUM_SIZE / 1000000, " MB")


# ------------------------------------------------------------
# HELPER: EXTRACT BRIGHTCOVE VIDEO ID
# ------------------------------------------------------------

get_video_id <- function(url) {

  if (is.na(url) || !nzchar(trimws(url))) {
    return(NA_character_)
  }

  match <- regmatches(
    url,
    regexpr(
      "(?<=videoId=)[^&]+",
      url,
      perl = TRUE
    )
  )

  if (length(match) == 0 || !nzchar(match)) {
    return(NA_character_)
  }

  match
}


# ------------------------------------------------------------
# HELPER: RUN A COMMAND AND REPORT ERRORS
# ------------------------------------------------------------

run_command <- function(command, args, description) {

  # system2() invokes a shell on Unix-like systems. Quote every
  # argument so characters in URLs and yt-dlp's output template
  # (notably the parentheses in %(ext)s) are passed literally.
  safe_args <- vapply(
    as.character(args),
    shQuote,
    character(1),
    type = "sh"
  )

  output <- tryCatch(
    system2(
      command,
      args = safe_args,
      stdout = TRUE,
      stderr = TRUE
    ),
    error = function(e) {
      stop(
        description,
        " failed to start: ",
        conditionMessage(e)
      )
    }
  )

  status <- attr(output, "status")

  if (is.null(status)) {
    status <- 0L
  }

  if (status != 0L) {
    details <- paste(tail(output, 20), collapse = "\n")

    stop(
      description,
      " failed (exit status ",
      status,
      ").\n",
      details
    )
  }

  invisible(output)
}


# ------------------------------------------------------------
# HELPER: GET VIDEO DURATION
# ------------------------------------------------------------

get_duration <- function(file) {

  output <- run_command(
    FFPROBE,
    c(
      "-v", "error",
      "-show_entries", "format=duration",
      "-of", "default=noprint_wrappers=1:nokey=1",
      file
    ),
    "ffprobe duration check"
  )

  duration <- suppressWarnings(
    as.numeric(trimws(output[1]))
  )

  if (length(duration) != 1 || is.na(duration) ||
      !is.finite(duration) || duration <= 0) {
    stop("Could not determine video duration: ", file)
  }

  duration
}


# ------------------------------------------------------------
# HELPER: VALIDATE A NEW MP4
# ------------------------------------------------------------

validate_video <- function(file) {

  if (!file.exists(file)) {
    stop("Output file was not created: ", file)
  }

  size <- file.info(file)$size

  if (is.na(size) || size <= 0) {
    stop("Output file is empty: ", file)
  }

  if (size > MAXIMUM_SIZE) {
    stop(
      "Output exceeds the 100 MB limit: ",
      round(size / 1000000, 2),
      " MB"
    )
  }

  duration <- get_duration(file)

  if (duration > MAX_DURATION + 2) {
    stop(
      "Output is longer than ",
      MAX_DURATION,
      " seconds: ",
      round(duration, 2)
    )
  }

  streams <- run_command(
    FFPROBE,
    c(
      "-v", "error",
      "-select_streams", "v:0",
      "-show_entries", "stream=codec_type",
      "-of", "default=noprint_wrappers=1:nokey=1",
      file
    ),
    "ffprobe video-stream check"
  )

  if (!any(trimws(streams) == "video")) {
    stop("No video stream found in output: ", file)
  }

  invisible(TRUE)
}


# ------------------------------------------------------------
# DOWNLOAD AND PROCESS ONE VIDEO
# ------------------------------------------------------------

process_video <- function(url, video_id) {

  output_file <- file.path(
    OUTPUT_FOLDER,
    paste0(video_id, ".mp4")
  )

  # Keep the existing archive intact. A non-empty existing file
  # is considered already downloaded and is not reprocessed.
  if (file.exists(output_file)) {

    existing_size <- file.info(output_file)$size

    if (!is.na(existing_size) && existing_size > 0) {
      message(
        "Already in archive; skipping: ",
        basename(output_file)
      )

      return(list(
        status = "existing",
        file = output_file
      ))
    }

    message(
      "Found an empty file; attempting to replace it: ",
      output_file
    )

    unlink(output_file)
  }

  message("----------------------------------------------")
  message("Downloading video ID: ", video_id)

  temp_folder <- tempfile("nhl_pp_video_")
  dir.create(temp_folder)

  on.exit(
    unlink(temp_folder, recursive = TRUE, force = TRUE),
    add = TRUE
  )

  download_template <- file.path(
    temp_folder,
    "source.%(ext)s"
  )

  run_command(
    YTDLP,
    c(
      "--no-warnings",
      "--no-progress",
      "--retries", "5",
      "--fragment-retries", "5",
      "--merge-output-format", "mp4",
      "-o", download_template,
      url
    ),
    paste0("yt-dlp download for ", video_id)
  )

  downloaded_files <- list.files(
    temp_folder,
    pattern = "\\.(mp4|mkv|webm|mov)$",
    full.names = TRUE,
    ignore.case = TRUE
  )

  if (length(downloaded_files) == 0) {
    stop("yt-dlp completed but no video file was found.")
  }

  source_file <- downloaded_files[1]

  source_duration <- get_duration(source_file)

  start_time <- max(0, source_duration - MAX_DURATION)

  message(
    "Source duration: ",
    round(source_duration, 2),
    " seconds"
  )

  message(
    "Keeping final ",
    min(source_duration, MAX_DURATION),
    " seconds"
  )

  # Encode to a temporary output first. Only move it into the
  # archive after all checks pass.
  temp_output <- file.path(
    temp_folder,
    paste0(video_id, "_processed.mp4")
  )

  run_command(
    FFMPEG,
    c(
      "-y",
      "-ss", format(start_time, scientific = FALSE, trim = TRUE),
      "-i", source_file,
      "-t", as.character(MAX_DURATION),
      "-map", "0:v:0",
      "-map", "0:a?",
      "-c:v", "libx264",
      "-preset", "fast",
      "-crf", "23",
      "-c:a", "aac",
      "-movflags", "+faststart",
      temp_output
    ),
    paste0("ffmpeg processing for ", video_id)
  )

  validate_video(temp_output)

  if (!file.rename(temp_output, output_file)) {
    copied <- file.copy(
      temp_output,
      output_file,
      overwrite = TRUE
    )

    if (!copied) {
      stop("Could not move processed video into archive.")
    }
  }

  validate_video(output_file)

  message(
    "Saved: ",
    output_file,
    " (",
    round(file.info(output_file)$size / 1000000, 2),
    " MB)"
  )

  list(
    status = "downloaded",
    file = output_file
  )
}


# ------------------------------------------------------------
# READ AND PREPARE CSV
# ------------------------------------------------------------

clips <- read.csv(
  CSV_FILE,
  colClasses = "character",
  stringsAsFactors = FALSE,
  na.strings = c("", "NA")
)

required_columns <- c("game_date", "player_url")

missing_columns <- setdiff(
  required_columns,
  names(clips)
)

if (length(missing_columns) > 0) {
  stop(
    "CSV is missing required column(s): ",
    paste(missing_columns, collapse = ", ")
  )
}

clips$player_url <- trimws(clips$player_url)

valid_rows <- !is.na(clips$player_url) &
  nzchar(clips$player_url)

clips <- clips[valid_rows, , drop = FALSE]

if (nrow(clips) == 0) {
  stop("No video URLs were found in the CSV.")
}

clips$video_id <- vapply(
  clips$player_url,
  get_video_id,
  character(1)
)

clips <- clips[
  !is.na(clips$video_id) & nzchar(clips$video_id),
  ,
  drop = FALSE
]

if (nrow(clips) == 0) {
  stop("No valid Brightcove video IDs were found.")
}

# One MP4 per unique Brightcove ID.
video_index <- unique(
  clips[, c("video_id", "player_url"), drop = FALSE]
)

video_index <- video_index[
  order(video_index$video_id),
  ,
  drop = FALSE
]

message("CSV rows with video URLs: ", nrow(clips))
message("Unique video IDs in archive database: ", nrow(video_index))


# ------------------------------------------------------------
# PROCESS MISSING VIDEOS
# ------------------------------------------------------------

new_files <- character()
failed <- character()

downloaded_count <- 0L
existing_count <- 0L

for (i in seq_len(nrow(video_index))) {

  video_id <- video_index$video_id[i]
  url <- video_index$player_url[i]

  result <- tryCatch(
    process_video(url, video_id),
    error = function(e) {

      message(
        "ERROR for ",
        video_id,
        ": ",
        conditionMessage(e)
      )

      failed <<- c(
        failed,
        paste0(video_id, ": ", conditionMessage(e))
      )

      NULL
    }
  )

  if (is.null(result)) {
    next
  }

  if (identical(result$status, "downloaded")) {

    downloaded_count <- downloaded_count + 1L
    new_files <- c(new_files, result$file)

  } else if (identical(result$status, "existing")) {

    existing_count <- existing_count + 1L
  }
}

writeLines(
  new_files,
  NEW_VIDEO_LOG
)


# ------------------------------------------------------------
# OPTIONAL DATE-SPECIFIC EXPECTED COUNT CHECK
# ------------------------------------------------------------

if (nzchar(EXPECTED_VIDEO_COUNT)) {

  expected_n <- suppressWarnings(
    as.integer(EXPECTED_VIDEO_COUNT)
  )

  if (is.na(expected_n) || expected_n < 0) {
    stop("EXPECTED_VIDEO_COUNT must be a non-negative whole number.")
  }

  if (!nzchar(CHECK_DATE)) {
    stop(
      "VIDEO_CHECK_DATE must be supplied when ",
      "EXPECTED_VIDEO_COUNT is set."
    )
  }

  date_rows <- clips[
    !is.na(clips$game_date) &
      clips$game_date == CHECK_DATE,
    ,
    drop = FALSE
  ]

  date_ids <- unique(date_rows$video_id)

  message("----------------------------------------------")
  message("Date-specific clip check: ", CHECK_DATE)
  message("Expected unique videos: ", expected_n)
  message("Unique video URLs in CSV: ", length(date_ids))

  if (length(date_ids) != expected_n) {
    stop(
      "Expected ",
      expected_n,
      " unique video URLs for ",
      CHECK_DATE,
      " but found ",
      length(date_ids),
      " in ",
      CSV_FILE,
      "."
    )
  }

  expected_files <- file.path(
    OUTPUT_FOLDER,
    paste0(date_ids, ".mp4")
  )

  missing_expected <- expected_files[
    !file.exists(expected_files) |
      is.na(file.info(expected_files)$size) |
      file.info(expected_files)$size <= 0
  ]

  if (length(missing_expected) > 0) {
    stop(
      "The following expected date-specific videos are missing:\n",
      paste(missing_expected, collapse = "\n")
    )
  }

  message(
    "Date check passed: all ",
    expected_n,
    " videos for ",
    CHECK_DATE,
    " are present."
  )
}


# ------------------------------------------------------------
# FINAL REPORT
# ------------------------------------------------------------

message("==============================================")
message("VIDEO PROCESSING SUMMARY")
message("==============================================")
message("Unique video IDs in CSV: ", nrow(video_index))
message("Already in archive: ", existing_count)
message("Newly downloaded: ", downloaded_count)
message("Failed: ", length(failed))
message("New video log: ", NEW_VIDEO_LOG)

if (length(failed) > 0) {

  message("")
  message("Failed videos:")

  for (item in failed) {
    message(" - ", item)
  }

  stop(
    length(failed),
    " video(s) failed. See workflow logs for details."
  )
}

message("Video processing completed successfully.")

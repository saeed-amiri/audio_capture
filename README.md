# audio_capture

Pipeline for discovering, downloading, converting, transcribing, tagging, and
preparing YouTube audio for Telegram delivery. Each stage is an independent worker that
reads/writes JSON files under `data/jobs/` and shares configuration from
`config/settings.yaml`.

## Configuration

All workers read `config/settings.yaml` by default. Override the path with the
`CONFIG_FILE` environment variable, or pass an explicit path where supported.

Relevant settings for the workers below (`config/settings.yaml`):

```yaml
naming:
  item_folder_pattern: "{index:04d}__{video_id}__{safe_title}"
  safe_title_max_length: 80
  replace_whitespace_with: "_"

download:
  retry_count: 3
  retry_backoff_seconds: 5
  overwrite_existing: false   # if true, existing item folders are recreated instead of skipped
  audio_format_selector: bestaudio
  write_thumbnail: true
  write_info_json: true
  write_description: true
  write_subtitles: true
  subtitle_languages: [de, en]

conversion:
  enabled: false
  target_format: mp3
  bitrate_kbps: 192
  remove_original_format: false  # if true, delete source audio after successful conversion

transcript:
  enabled: true
  prefer_manual_subtitles: true
  fallback_to_auto_subtitles: true
  output_text_file: transcript.txt
```

## worker-discovery

Resolves a YouTube URL (single video, search results, playlist, or channel)
into a discovery manifest: a JSON array of items with `index`, `video_id`,
`title`, `url`, `folder_name`, `source_type`, and `overwrite_existing`
(copied from `download.overwrite_existing` at discovery time).

Source: [apps/worker-discovery](apps/worker-discovery)

### Run with Docker directly

```bash
docker build -f docker/worker-discovery/Dockerfile -t audio-capture-discovery .

docker run --rm \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/config:/app/config:ro" \
  -e CONFIG_FILE=/app/config/settings.yaml \
  audio-capture-discovery \
  python /app/apps/worker-discovery/main.py "https://www.youtube.com/watch?v=VIDEO_ID"
```

The manifest is written to `data/jobs/discovery_manifest.json` by default.
Pass `--output /app/data/jobs/<name>.json` to change it.

### Run with Docker Compose

```bash
docker compose run --rm worker-discovery "https://www.youtube.com/watch?v=VIDEO_ID"
```

## worker-download

Reads a discovery manifest and downloads each item's audio via yt-dlp
(plus optional thumbnail/description/subtitles), writing into
`data/jobs/<folder_name>/`. Existing folders are skipped with a warning
unless the manifest item's `overwrite_existing` flag is set, in which case
the folder is recreated.

Source: [apps/worker-download](apps/worker-download)

### Run with Docker directly

```bash
docker build -f docker/worker-download/Dockerfile -t audio-capture-download .

docker run --rm \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/config:/app/config:ro" \
  -e CONFIG_FILE=/app/config/settings.yaml \
  audio-capture-download \
  python /app/apps/worker-download/main.py /app/data/jobs/discovery_manifest.json
```

Pass `--output-dir /app/data/jobs` to change where items are downloaded to
(defaults to `data/jobs`).

### Run with Docker Compose

```bash
docker compose run --rm worker-download /app/data/jobs/discovery_manifest.json
```

## worker-trimmer

Trims a downloaded audio file before conversion, optionally into any number of
ordered pieces. It accepts downloaded formats such as WebM/M4A/Opus as well as
an existing MP3. FFmpeg writes every piece to temporary siblings first, so a
failure does not leave partial output.

The input times can be seconds or clock values, for example `4`, `00:00:04`, or
`00:00:04.250`. Each end must be later than its own start. When a range is added, or the
previous end is edited while the next start is blank, that end is copied into
the next start. Starts remain editable, and gaps or overlaps are allowed.

By default the source is deleted only after all pieces succeed. Use
`--keep-source` to keep it. One range with source deletion replaces the source
under its original name. All other cases use numbered names:
`original__part_01.ext`, `original__part_02.ext`, and so on.

Each range carries its own final `output_name` and `cover_path`. The Trim tab
shows both fields beside the range. Blank fields use safe defaults: the source
name for one range, `source__part_NN.mp3` for multiple ranges, and the matching
source cover. A selected cover is copied to a piece-specific file, then that
copied path is stored in the manifest.

The worker:

- updates the selected item in the source manifest with every `trim.ranges[]`
  entry, normalized seconds, output paths, cover paths, deletion choice, and
  `trimmed_at`
- exposes every piece to Convert, which uses its `output_name` as the converted
  target and carries `output_name`, `cover_path`, and `piece_index` into
  conversion_manifest.json
- writes `data/jobs/trim_manifest.json` with all items that have trim data
- writes `data/jobs/<folder_name>/trim_manifest.json` with the selected item
- copies the full, updated source manifest into the item folder under its
  original filename

Source: [apps/worker-trimmer](apps/worker-trimmer)

### Run with Docker directly

```bash
docker build -f docker/worker-trimmer/Dockerfile -t audio-capture-trimmer .

docker run --rm -v "$(pwd)/data:/app/data" audio-capture-trimmer \
  /app/data/jobs/discovery_manifest.json \
  --input-file /app/data/jobs/0001__Example/Example.webm \
  --range 00:00:04 00:15:00 \
  --range 00:15:00 00:28:48 \
  --output-dir /app/data/jobs
```

### Run with Docker Compose

```bash
docker compose run --rm worker-trimmer \
  /app/data/jobs/discovery_manifest.json \
  --input-file /app/data/jobs/0001__Example/Example.webm \
  --range 00:00:04 00:15:00 \
  --range 00:15:00 00:28:48
```

Add `--keep-source` to retain the original after all pieces are complete. To set
piece metadata directly from the CLI, repeat
`--piece START END FINAL_NAME COVER_PATH`. The legacy `--start START --end END`
form remains available for a single range.

## worker-convert

Reads a discovery manifest and converts each downloaded item's source audio
inside the same item folder (`data/jobs/<folder_name>/`) into the configured
target format. The ordinary no-Trim flow remains one item with its previous
default name and cover. When an item contains `trim.ranges`, every range's
`output_path` is converted as a separate result. Convert honors the range's
`output_name` and passes its `cover_path` and `piece_index` into
conversion_manifest.json.

By default, the source audio file is kept. Set
`conversion.remove_original_format: true` to delete the source file after a
successful conversion.

Source: [apps/worker-convert](apps/worker-convert)

### Run with Docker directly

```bash
docker build -f docker/worker-convert/Dockerfile -t audio-capture-convert .

docker run --rm \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/config:/app/config:ro" \
  -e CONFIG_FILE=/app/config/settings.yaml \
  audio-capture-convert \
  python /app/apps/worker-convert/main.py /app/data/jobs/discovery_manifest.json
```

Pass `--output-dir /app/data/jobs` to point at a different jobs directory.
By default, worker-convert also writes a summary JSON file to
`<output-dir>/conversion_manifest.json`.
Override this with `--manifest-output /app/data/jobs/my_conversion_manifest.json`.

### Run with Docker Compose

```bash
docker compose run --rm worker-convert /app/data/jobs/discovery_manifest.json
```

## worker-transcript

Reads a conversion manifest and produces a transcript file for each item folder.
For each item it looks for:

1. an existing transcript file (already transcribed, skipped)
2. existing subtitle files in the item folder (`.vtt`, `.srt`, `.txt`), written into the
   transcript file as-is
3. otherwise, it fetches captions directly from the item's source URL via yt-dlp:
   manual subtitles first (if `transcript.prefer_manual_subtitles` is enabled), then
   auto-generated captions as a fallback (if `transcript.fallback_to_auto_subtitles` is
   enabled), using `download.subtitle_languages` for the language preference

The worker writes a summary JSON file to `<output-dir>/transcript_manifest.json`.

Source: [apps/worker-transcript](apps/worker-transcript)

### Run with Docker directly

```bash
docker build -f docker/worker-transcript/Dockerfile -t audio-capture-transcript .

docker run --rm \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/config:/app/config:ro" \
  -e CONFIG_FILE=/app/config/settings.yaml \
  audio-capture-transcript \
  python /app/apps/worker-transcript/main.py /app/data/jobs/conversion_manifest.json
```

Pass `--output-dir /app/data/jobs` to point at a different jobs directory.
Override the output manifest with `--manifest-output /app/data/jobs/my_transcript_manifest.json`.

### Run with Docker Compose

```bash
docker compose run --rm worker-transcript /app/data/jobs/conversion_manifest.json
```

## worker-metadata

Reads a conversion manifest and writes ID3 tags and cover art into each item's
converted audio file with FFmpeg.

For every item it builds a metadata entry from the tags already in the audio
file, the item title and source URL, and the first cover image found in the
item folder (`.webp`, `.png`, `.jpg`, `.jpeg`). All entries are written to a
single `<output-dir>/metadata_manifest.json`, which is **rewritten from scratch
on every run** (it is never appended to).

Each converted piece has its own item. It contains independent `output_name`,
`cover_path`, and `metadata` values, plus `piece_index`. Piece-specific covers
created by the trimmer are matched by audio stem, so changing one piece's cover
or title does not affect another. URLs and missing files are never passed to
ffmpeg as cover inputs.

Each item has:

- `metadata`: tags to embed (`title`, `artist`, `album_artist`, `album`, `genre`,
  `date`, `language`, `narrator`, `comment`, `source`, `url`, ... and `cover_path`)
- `output_name`: file name of the tagged file, default `Title-Artist.mp3` with
  spaces replaced by underscores. If you leave it at the default, it follows
  your edited `title`/`artist`; if you change it, your name is used as written.
  Paths are stripped, and a missing extension is added.

By default the worker pauses after writing the manifest so you can review it:

```text
Apply metadata now? [Y/n/e]:
```

- Enter or `y`: apply the metadata
- `n`: skip (nothing is changed)
- `e`: open the manifest in `$EDITOR` (default `nano`), then confirm

The manifest is re-read after review, so your edits are what gets applied. If
the edited file is not valid JSON, the run stops and nothing is applied.

The tagged file is written next to the source under `output_name`. After the
final file has been written successfully, the original untagged source is
removed when the final name differs. When `output_name` matches the source name,
the file is replaced in place. After tagging, the reviewed entry is also copied
into that folder as `metadata_manifest.json`, including `output_path` and
`removed_original`. For pieces, the copy is named
`<final-output-stem>.metadata_manifest.json` so one piece cannot overwrite
another. Covers that
are not JPEG/PNG (for example WebP) are converted to JPEG first, because MP3
attached pictures need a known image type.

Source: [apps/worker-metadata](apps/worker-metadata)

### Run with Docker directly

```bash
docker build -f docker/worker-metadata/Dockerfile -t audio-capture-metadata .

docker run --rm -it \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/config:/app/config:ro" \
  -e CONFIG_FILE=/app/config/settings.yaml \
  audio-capture-metadata \
  python /app/apps/worker-metadata/main.py /app/data/jobs/conversion_manifest.json
```

Pass `--output-dir /app/data/jobs` to point at a different jobs directory.
Pass `--no-prompt` to skip the review step and apply immediately (for
automation; run without `-it`).

The two halves can also run separately with `--stage`:

- `--stage prepare <conversion_manifest>`: write `metadata_manifest.json` only
- `--stage apply`: tag the files from the existing (edited) `metadata_manifest.json`
  without regenerating it

The web UI uses these two stages.

### Run with Docker Compose

```bash
docker compose run --rm -it worker-metadata /app/data/jobs/conversion_manifest.json
```

Use `-it` so the review prompt can read your input. For unattended runs:

```bash
docker compose run --rm worker-metadata /app/data/jobs/conversion_manifest.json --no-prompt
```

FFmpeg runs inside the container, so a `cover_path` outside `data/` must be
mounted. The compose service mounts `${HOME}/Musik` read-only at the same path;
add another volume to `worker-metadata` in `docker-compose.yml` for other
folders. Rebuild the image after code changes:
`docker compose build worker-metadata`.

## ui-gradio

A small web UI to run every worker and edit the JSON files, instead of typing
commands. It has one tab per step:

1. **Discover**: paste a URL and run
2. **Download**: pick a manifest and download it
3. **Trim**: optionally add contiguous ranges, setting each piece's output name and cover path
4. **Convert**, 5. **Transcript**: pick a manifest and run
6. **Metadata**: prepare the manifest, edit it in a large JSON editor, save, then
   apply it to the audio files
7. **JSON files**: open, edit and save any `.json` file under the jobs folder

Each run streams the worker's output live and shows a status badge. Stop cancels
the running worker. Only one worker runs at a time. Metadata **Apply** saves the
editor first, and refuses to run if the JSON is invalid. Invalid JSON is never
written to disk.

The UI runs the workers as subprocesses, so it needs their dependencies (yt-dlp,
ffmpeg, Node.js); the Docker image includes them.

The UI has no login and can run workers and write JSON files, so it only listens
on `127.0.0.1`. File access is limited to `.json` files inside the jobs folder.

Source: [apps/ui-gradio](apps/ui-gradio)

### Run with Docker Compose

```bash
docker compose up -d ui-gradio
```

Then open <http://localhost:7860>. The service mounts `./data`, `./config` and
`${HOME}/Musik` (read-only, for cover images) like the metadata worker. Rebuild
after code changes: `docker compose build ui-gradio`.

### Run locally

```bash
uv sync --group ui
uv run python apps/ui-gradio/app.py
```

Set `JOBS_ROOT` to use a jobs folder other than `data/jobs`, and
`GRADIO_SERVER_PORT` to change the port.

## Typical end-to-end flow

```bash
docker compose run --rm worker-discovery "https://www.youtube.com/watch?v=VIDEO_ID"
docker compose run --rm worker-download /app/data/jobs/discovery_manifest.json
docker compose run --rm worker-trimmer /app/data/jobs/discovery_manifest.json \
  --input-file /app/data/jobs/0001__Example/Example.webm --start 00:00:04 --end 00:00:31
docker compose run --rm worker-convert /app/data/jobs/discovery_manifest.json
docker compose run --rm worker-transcript /app/data/jobs/conversion_manifest.json
docker compose run --rm -it worker-metadata /app/data/jobs/conversion_manifest.json
```

## Local development (without Docker)

```bash
uv sync
uv run python apps/worker-discovery/main.py "https://www.youtube.com/watch?v=VIDEO_ID"
uv run python apps/worker-download/main.py data/jobs/discovery_manifest.json
uv run python apps/worker-trimmer/main.py data/jobs/discovery_manifest.json \
  --input-file data/jobs/0001__Example/Example.webm --start 00:00:04 --end 00:00:31
uv run python apps/worker-convert/main.py data/jobs/conversion_manifest.json
uv run python apps/worker-transcript/main.py data/jobs/conversion_manifest.json
uv run python apps/worker-metadata/main.py data/jobs/conversion_manifest.json
uv run pytest -q tests/
uv run ruff check .
```

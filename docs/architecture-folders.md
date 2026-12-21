# Folder Architecture

This layout supports channel jobs and single-video jobs with the same pipeline.

## Root

- apps/: application services and workers
- docker/: one subdirectory per service, each containing its Dockerfile
- docker-compose.yml: compose definition in root
- config/: runtime constants shared by all services
- .github/workflows/: standard GitHub Actions CI/CD workflows
- data/: persistent outputs
- ops/: operational scripts and backups
- docs/: architecture and runbooks

## Config Layout

- config/settings.yaml: default runtime config
- config/settings.local.example.yaml: optional override template

All containers mount config read-only at /app/config and use CONFIG_FILE=/app/config/settings.yaml.

## Docker Layout

- docker/api/Dockerfile
- docker/ui-streamlit/Dockerfile
- docker/worker-discovery/Dockerfile
- docker/worker-download/Dockerfile
- docker/worker-trimmer/Dockerfile
- docker/worker-convert/Dockerfile
- docker/worker-metadata/Dockerfile
- docker/ui-gradio/Dockerfile
- docker/worker-telegram-prep/Dockerfile
- docker/worker-transcript/Dockerfile

## Services

- apps/api
- apps/ui-streamlit
- apps/worker-discovery
- apps/worker-download
- apps/worker-trimmer
- apps/worker-convert
- apps/worker-telegram-prep
- apps/worker-transcript
- apps/worker-metadata
- apps/ui-gradio

## Data

- data/jobs/<job_id>/manifest
- data/jobs/<job_id>/items/<item_folder>/raw
- data/jobs/<job_id>/items/<item_folder>/meta
- data/jobs/<job_id>/items/<item_folder>/converted
- data/jobs/<job_id>/items/<item_folder>/publish
- data/jobs/<job_id>/items/<item_folder>/logs
- data/jobs/<job_id>/reports
- data/shared/cache
- data/shared/tmp

## Trimmer Worker Scope

The trimmer runs after download and before conversion. It accepts one or more
independent ranges. With one range and source deletion enabled it replaces
the selected file in place; otherwise it writes `__part_NN` files. All piece files
are staged before commit, and the source is deleted only after every piece succeeds.

Each range may provide `output_name` and `cover_path`. Blank values default to the
source name/cover for one piece, or `source__part_NN` values for multiple pieces.
A selected cover is copied to each piece's matching stem. The trimmer updates the
source manifest in place and writes:

- data/jobs/trim_manifest.json: every item with `trim.ranges[]`
- data/jobs/<item_folder>/trim_manifest.json: the selected item's trim record
- data/jobs/<item_folder>/<source_manifest>: full updated source manifest

Convert expands `trim.ranges` into one conversion job per piece and writes
`piece_index`, `output_name`, `cover_path`, and the piece-specific input/output
path to conversion_manifest.json. Items without trim data remain single conversion
items with the existing defaults.

## Transcript Worker Scope

The transcript worker tries to collect subtitle/transcript artifacts for each item when available from YouTube and stores them under:

- data/jobs/<job_id>/items/<item_folder>/meta/subtitles.<lang>.vtt
- data/jobs/<job_id>/items/<item_folder>/meta/transcript.txt

## Metadata Worker Scope

The metadata worker reads `conversion_manifest.json` and tags each converted audio file (ID3 tags plus cover art) with FFmpeg. It uses one manifest as the source of truth:

- data/jobs/metadata_manifest.json: rewritten on every run, reviewed/edited by the user, then re-read and applied
- data/jobs/<item_folder>/<output_name>: tagged file (default `Title-Artist.mp3`); the converted source is removed after a successful rename
- data/jobs/<item_folder>/metadata_manifest.json: copy of a single non-piece entry
- data/jobs/<item_folder>/<output_stem>.metadata_manifest.json: separate copy for each piece

Trimmed conversion items become one metadata row per piece. The row consumes the
`output_name` and `cover_path` prepared in Trim, so applying metadata does not
require renaming pieces or choosing their covers again. Non-trim items continue
to calculate their normal default output name and shared-folder cover.

The compose service mounts `${HOME}/Musik` read-only at the same path so cover images stored there are visible inside the container.

## Gradio UI Scope

The Gradio UI (apps/ui-gradio) is a front end for the workers, not a new pipeline stage:

- ui_core.py: Gradio-free logic (worker commands, JSON file access, streaming runs), unit tested
- app.py: the Gradio layout, one tab per worker plus a JSON file browser/editor
- It starts each worker as a subprocess, so its image contains every worker plus their dependencies
- File access is restricted to `.json` files below the jobs folder (JOBS_ROOT, default data/jobs)
- The compose port is bound to 127.0.0.1 because the UI has no authentication

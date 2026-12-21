# ADR 0001: Represent trimmed pieces as ranges on one discovery item

- Status: Accepted
- Date: 2026-12-21

## Context

The Trim stage may split one downloaded file into multiple adjacent ranges. Each
piece must continue through conversion and metadata without overwriting another
piece's audio, cover, output name, or manifest copy.

The existing pipeline is organized around one discovery item and one item folder.
Creating new discovery items for every piece would duplicate folder-level
artifacts and make it harder to relate a piece to its source URL. Treating every
piece as an unrelated download would also bypass the existing source manifest.

## Decision

The source discovery item remains the identity of the recording. The trimmer
adds:

- `trim.ranges[]`: ordered ranges with independently editable start times
- final `output_name`, input/output path, and piece-specific `cover_path` per range
- `trim.outputs[]`: all produced audio paths
- `trim.delete_source` and `trim.original_removed`

Each range validates its own start/end pair before ffmpeg is started. Gaps and
overlaps between ranges are allowed. Every ffmpeg output is staged
under a temporary name. Only after all outputs succeed are final files moved into
place and the source removed when requested.

The trimmer copies the source cover to each numbered piece using the same stem.
For example:

- `chapter__part_01.webm`
- `chapter__part_01.webp`
- `chapter__part_02.webm`
- `chapter__part_02.webp`

Convert expands `trim.ranges[]` into one work item per piece. The resulting
`conversion_manifest.json` contains one item per piece with the shared source
identity plus `piece_index`, `output_name`, `cover_path`, and distinct input/output
paths. Empty per-piece values receive defaults in Trim, so Convert and Metadata
do not independently guess different names.

Metadata prepares one editable row per converted piece. It matches a cover by the
audio stem before using a shared folder cover. Its output name and cover path are
independent for each row. Per-piece manifest copies use
`<output-stem>.metadata_manifest.json` so they cannot overwrite each other.

## Consequences

- Discovery, trim, conversion, and metadata retain a clear relationship to one
  source recording.
- Convert and Metadata fan out only when piece ranges exist; ordinary jobs keep
  the previous single-item flow and calculate one default name/cover as before.
- The UI can capture all piece-specific naming and cover choices in the Trim
  step, avoiding repeated edits in the later Metadata manifest.
- A source cover can be edited or replaced independently per piece.
- A failed trim, conversion, or metadata apply does not silently commit a partial
  set of audio outputs from the trimmer.
- `trim.ranges[]` must be kept in the source manifest for later pipeline stages.

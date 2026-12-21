"""Trim a downloaded audio file in place and record the operation in the manifests."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

AUDIO_EXTENSIONS = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm"}
TIME_PATTERN = re.compile(r"^(?:\d+:)?[0-5]?\d:[0-5]?\d(?:\.\d+)?$|^\d+(?:\.\d+)?$")


def parse_time(value: str) -> float:
    text = str(value or "").strip()
    if not text or not TIME_PATTERN.fullmatch(text):
        raise ValueError(f"Invalid time '{value}'; use seconds or HH:MM:SS.mmm")
    fields = text.split(":")
    if len(fields) == 1:
        seconds = float(fields[0])
    elif len(fields) == 2:
        seconds = float(fields[0]) * 60 + float(fields[1])
    else:
        seconds = float(fields[0]) * 3600 + float(fields[1]) * 60 + float(fields[2])
    if seconds < 0:
        raise ValueError("Trim times cannot be negative")
    return seconds


def normalize_times(start: str, end: str) -> tuple[float, float]:
    start_seconds = parse_time(start)
    end_seconds = parse_time(end)
    if end_seconds <= start_seconds:
        raise ValueError("End time must be later than start time")
    return start_seconds, end_seconds


def normalize_ranges(
    ranges: list[tuple[str, ...]],
) -> list[tuple[str, str, float, float, str, str]]:
    if not ranges:
        raise ValueError("Add at least one trim range")
    normalized = []
    for values in ranges:
        if len(values) == 2:
            start, end = values
            output_name = cover_path = ""
        elif len(values) == 4:
            start, end, output_name, cover_path = values
        else:
            raise ValueError("Each trim range must contain start/end, or start/end/output name/cover path")
        start_seconds, end_seconds = normalize_times(start, end)
        normalized.append((
            start.strip(),
            end.strip(),
            start_seconds,
            end_seconds,
            str(output_name).strip(),
            str(cover_path).strip(),
        ))
    return normalized


def load_manifest(path: Path) -> tuple[list[dict[str, Any]] | dict[str, Any], list[dict[str, Any]]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Manifest '{path}' is not valid JSON: {exc}") from exc
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict) and isinstance(payload.get("items"), list):
        items = payload["items"]
    else:
        raise ValueError(f"Manifest '{path}' must be an array or an object containing an 'items' array")
    if not all(isinstance(item, dict) for item in items):
        raise ValueError(f"Manifest '{path}' items must all be JSON objects")
    return payload, items


def list_audio_files(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(
        path for path in folder.iterdir() if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS
    )


def choose_audio_file(item_dir: Path, requested_file: Path | None = None) -> Path:
    if requested_file is not None:
        candidate = requested_file.resolve()
        root = item_dir.resolve().parent
        if not candidate.is_relative_to(root):
            raise ValueError("The selected audio file must be inside the jobs directory")
        if candidate.suffix.lower() not in AUDIO_EXTENSIONS:
            raise ValueError("The selected file is not a supported audio file")
        if not candidate.is_file():
            raise ValueError(f"Selected audio file does not exist: {candidate}")
        return candidate

    files = list_audio_files(item_dir)
    if not files:
        raise ValueError(f"No downloaded audio file found in {item_dir}")
    return next((path for path in files if path.suffix.lower() != ".mp3"), files[0])


def build_ffmpeg_command(input_path: Path, output_path: Path, start: str, end: str) -> list[str]:
    normalize_times(start, end)
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-ss",
        start,
        "-to",
        end,
        "-map",
        "0:a:0",
        "-c",
        "copy",
        str(output_path),
    ]


def find_item(items: list[dict[str, Any]], audio_path: Path, output_dir: Path) -> dict[str, Any]:
    relative = audio_path.resolve().relative_to(output_dir.resolve())
    folder_name = relative.parts[0]
    matches = [item for item in items if str(item.get("folder_name")) == folder_name]
    if len(matches) != 1:
        raise ValueError(f"Could not match audio file '{audio_path}' to exactly one manifest item")
    return matches[0]


def copy_piece_covers(
    audio_path: Path,
    outputs: list[Path],
    requested_covers: list[str] | None = None,
) -> list[Path | None]:
    image_extensions = (".webp", ".png", ".jpg", ".jpeg")
    source_covers = [
        audio_path.with_suffix(extension)
        for extension in image_extensions
        if audio_path.with_suffix(extension).is_file()
    ]
    fallback = source_covers[0] if source_covers else None
    requested = requested_covers or [""] * len(outputs)
    copies: list[Path | None] = []
    for output, requested_path in zip(outputs, requested, strict=True):
        source = Path(requested_path) if requested_path else fallback
        if source is None:
            copies.append(None)
            continue
        if output == audio_path and source == audio_path.with_suffix(source.suffix):
            copies.append(source)
            continue
        cover_copy = output.with_suffix(source.suffix)
        if cover_copy != source:
            shutil.copy2(source, cover_copy)
        copies.append(cover_copy)
    return copies


def write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def trim_audio_file(
    manifest_path: Path,
    input_file: Path,
    output_dir: Path,
    start: str,
    end: str,
    *,
    delete_source: bool = True,
) -> dict[str, Any]:
    """Compatibility wrapper for one trim range."""
    return trim_audio_pieces(
        manifest_path,
        input_file,
        output_dir,
        [(start, end)],
        delete_source=delete_source,
    )


def trim_audio_pieces(
    manifest_path: Path,
    input_file: Path,
    output_dir: Path,
    ranges: list[tuple[str, ...]],
    *,
    delete_source: bool,
) -> dict[str, Any]:
    """Trim ordered pieces, committing files and manifests only after every ffmpeg run succeeds."""
    normalized = normalize_ranges(ranges)
    document, items = load_manifest(manifest_path)
    audio_path = choose_audio_file(Path(input_file.parent), input_file)
    item = find_item(items, audio_path, output_dir)
    use_original_name = len(normalized) == 1 and delete_source
    outputs = [
        audio_path
        if use_original_name
        else audio_path.with_name(f"{audio_path.stem}__part_{index:02d}{audio_path.suffix}")
        for index in range(1, len(normalized) + 1)
    ]
    staged = [
        output.with_name(f".{output.stem}.trim{output.suffix}")
        for output in outputs
    ]
    for path in staged:
        path.unlink(missing_ok=True)
    for index, (_, _, _, _, _, requested_cover) in enumerate(normalized, start=1):
        if requested_cover and not Path(requested_cover).is_file():
            raise ValueError(f"Range {index} cover does not exist: {requested_cover}")

    try:
        for (start, end, _, _, _, _), path in zip(normalized, staged, strict=True):
            result = subprocess.run(
                build_ffmpeg_command(audio_path, path, start, end),
                check=False,
                capture_output=True,
                text=True,
            )
            if result.returncode != 0 or not path.exists() or path.stat().st_size == 0:
                raise RuntimeError(result.stderr.strip() or "ffmpeg trimming failed")
    except Exception:
        for path in staged:
            path.unlink(missing_ok=True)
        raise

    for stage_path, output_path in zip(staged, outputs, strict=True):
        stage_path.replace(output_path)
    piece_covers = copy_piece_covers(
        audio_path,
        outputs,
        [row[5] for row in normalized],
    )
    if delete_source and not use_original_name:
        audio_path.unlink()

    range_records = []
    for index, ((start, end, start_seconds, end_seconds, requested_name, _requested_cover), output_path) in enumerate(
        zip(normalized, outputs, strict=True), start=1
    ):
        default_name = (
            output_path.with_suffix(".mp3").name
            if len(normalized) > 1
            else audio_path.with_suffix(".mp3").name
        )
        output_name = Path(requested_name).name if requested_name else default_name
        if not Path(output_name).suffix:
            output_name += ".mp3"
        selected_cover = str(piece_covers[index - 1]) if piece_covers[index - 1] else None
        range_records.append({
            "index": index,
            "start": start,
            "end": end,
            "start_seconds": start_seconds,
            "end_seconds": end_seconds,
            "output_path": str(output_path),
            "output_name": output_name,
            "cover_path": selected_cover,
        })
    record = {
        "start": range_records[0]["start"],
        "end": range_records[-1]["end"],
        "start_seconds": range_records[0]["start_seconds"],
        "end_seconds": range_records[-1]["end_seconds"],
        "input_path": str(audio_path),
        "output_path": str(outputs[0]),
        "outputs": [str(path) for path in outputs],
        "ranges": range_records,
        "delete_source": delete_source,
        "original_removed": delete_source,
        "trimmed_at": datetime.now(UTC).isoformat(),
    }
    item["trim"] = record
    item["output_path"] = str(outputs[0])

    write_json_atomic(manifest_path, document)
    root_manifest = {
        "source_manifest": str(manifest_path),
        "output_dir": str(output_dir),
        "items": [manifest_item for manifest_item in items if manifest_item.get("trim")],
    }
    write_json_atomic(output_dir / "trim_manifest.json", root_manifest)
    write_json_atomic(audio_path.parent / "trim_manifest.json", item)
    write_json_atomic(audio_path.parent / manifest_path.name, document)
    return item

"""Trim a downloaded audio file in place and record the operation in the manifests."""

from __future__ import annotations

import json
import re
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
) -> dict[str, Any]:
    """Trim audio in place, then update the source manifest and write trim manifests."""
    document, items = load_manifest(manifest_path)
    normalized_start, normalized_end = normalize_times(start, end)
    audio_path = choose_audio_file(Path(input_file.parent), input_file)
    item = find_item(items, audio_path, output_dir)

    temporary = audio_path.with_name(f".{audio_path.stem}.trim{audio_path.suffix}")
    temporary.unlink(missing_ok=True)
    result = subprocess.run(
        build_ffmpeg_command(audio_path, temporary, start, end),
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not temporary.exists() or temporary.stat().st_size == 0:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(result.stderr.strip() or "ffmpeg trimming failed")

    temporary.replace(audio_path)
    record = {
        "start": start,
        "end": end,
        "start_seconds": normalized_start,
        "end_seconds": normalized_end,
        "input_path": str(audio_path),
        "output_path": str(audio_path),
        "original_removed": True,
        "trimmed_at": datetime.now(UTC).isoformat(),
    }
    item["trim"] = record
    item["output_path"] = str(audio_path)

    write_json_atomic(manifest_path, document)
    root_manifest = {
        "source_manifest": str(manifest_path),
        "output_dir": str(output_dir),
        "items": [manifest_item for manifest_item in items if manifest_item.get("trim")],
    }
    write_json_atomic(output_dir / "trim_manifest.json", root_manifest)
    item_manifest = audio_path.parent / "trim_manifest.json"
    write_json_atomic(item_manifest, item)
    write_json_atomic(audio_path.parent / manifest_path.name, document)
    return item

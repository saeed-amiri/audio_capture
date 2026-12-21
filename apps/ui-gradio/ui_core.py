"""Gradio-independent logic for the web UI: worker commands, JSON file access, streaming runs."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

WORKER_SCRIPTS = {
    "discovery": "apps/worker-discovery/main.py",
    "download": "apps/worker-download/main.py",
    "trimmer": "apps/worker-trimmer/main.py",
    "convert": "apps/worker-convert/main.py",
    "transcript": "apps/worker-transcript/main.py",
    "metadata": "apps/worker-metadata/main.py",
}

DEFAULT_MANIFESTS = {
    "discovery": "discovery_manifest.json",
    "conversion": "conversion_manifest.json",
    "transcript": "transcript_manifest.json",
    "metadata": "metadata_manifest.json",
}

MAX_EDITABLE_BYTES = 5 * 1024 * 1024
MAX_LOG_CHARS = 200_000


def parse_trim_time(value: str) -> float:
    fields = value.strip().split(":")
    if not 1 <= len(fields) <= 3 or any(not field for field in fields):
        raise ValueError(f"Invalid trim time '{value}'")
    try:
        parts = [float(field) for field in fields]
    except ValueError as exc:
        raise ValueError(f"Invalid trim time '{value}'") from exc
    if len(parts) == 1:
        return parts[0]
    if any(field < 0 or field >= 60 for field in parts[1:]):
        raise ValueError(f"Invalid trim time '{value}'")
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def validate_trim_ranges(ranges: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    if not ranges:
        raise ValueError("Add at least one trim range")
    validated = []
    for index, values in enumerate(ranges, start=1):
        if len(values) not in {2, 4}:
            raise ValueError(f"Range {index}: expected times with optional output name and cover path")
        start, end = values[:2]
        start_value = parse_trim_time(start)
        end_value = parse_trim_time(end)
        if end_value <= start_value:
            raise ValueError(f"Range {index}: end must be later than start")
        validated.append(tuple(str(value).strip() for value in values))
    return validated


def get_jobs_root() -> Path:
    return Path(os.environ.get("JOBS_ROOT") or ROOT / "data" / "jobs").resolve()


def resolve_json_path(jobs_root: Path, name: str) -> Path:
    """Map a name relative to the jobs root to a .json file, refusing anything outside it."""
    root = jobs_root.resolve()
    if not name or not str(name).strip():
        raise ValueError("No file selected")
    candidate = (root / str(name).strip()).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("File must be inside the jobs directory")
    if candidate.suffix.lower() != ".json":
        raise ValueError("Only .json files can be opened")
    return candidate


def list_json_files(jobs_root: Path) -> list[str]:
    """All JSON files below the jobs root, top-level manifests first."""
    root = jobs_root.resolve()
    if not root.is_dir():
        return []
    found = [p for p in root.rglob("*.json") if p.is_file() and not any(part.startswith(".") for part in p.parts)]
    relative = [p.relative_to(root).as_posix() for p in found]
    return sorted(relative, key=lambda name: ("/" in name, name.lower()))


def list_manifests(jobs_root: Path) -> list[str]:
    """Top-level *.json files, used as inputs for the workers."""
    return [name for name in list_json_files(jobs_root) if "/" not in name]


def list_audio_files(jobs_root: Path, manifest: str | None = None) -> list[str]:
    """Audio files for the selected discovery manifest, downloaded formats first."""
    root = jobs_root.resolve()
    extensions = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm"}
    candidates: set[Path] = set()
    folders: list[str] | None = None
    if manifest:
        try:
            payload = json.loads(read_json_file(root, manifest))
            if isinstance(payload, list):
                items = payload
            elif isinstance(payload, dict):
                items = payload.get("items")
            else:
                items = None
            if isinstance(items, list):
                folders = [str(item.get("folder_name")) for item in items if item.get("folder_name")]
        except (ValueError, json.JSONDecodeError):
            folders = None
    if folders:
        for folder in folders:
            candidates.update(path for path in (root / folder).glob("*") if path.is_file())
    else:
        candidates.update(path for path in root.glob("*/*") if path.is_file())
    selected = [path.relative_to(root).as_posix() for path in candidates if path.suffix.lower() in extensions]
    return sorted(selected, key=lambda name: (Path(name).suffix.lower() == ".mp3", name.lower()))


def read_json_file(jobs_root: Path, name: str) -> str:
    path = resolve_json_path(jobs_root, name)
    if not path.is_file():
        raise ValueError(f"{name} does not exist yet. Run the previous step first.")
    if path.stat().st_size > MAX_EDITABLE_BYTES:
        raise ValueError(f"{name} is larger than {MAX_EDITABLE_BYTES // (1024 * 1024)} MB and cannot be edited here")
    return path.read_text(encoding="utf-8")


def save_json_file(jobs_root: Path, name: str, text: str) -> str:
    """Validate and write JSON text, keeping the user's formatting. Returns a short status message."""
    path = resolve_json_path(jobs_root, name)
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Not saved: invalid JSON at line {exc.lineno}, column {exc.colno} ({exc.msg})") from exc
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Not saved: {exc.strerror or exc} (check the folder permissions)") from exc
    return f"Saved {name}"


def file_info(jobs_root: Path, name: str) -> str:
    path = resolve_json_path(jobs_root, name)
    if not path.is_file():
        return ""
    stat = path.stat()
    size_kb = stat.st_size / 1024
    modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime))
    return f"{size_kb:,.1f} KB · modified {modified}"


def build_command(
    service: str,
    jobs_root: Path,
    *,
    url: str | None = None,
    manifest: str | None = None,
    stage: str | None = None,
    input_file: str | None = None,
    start: str | None = None,
    end: str | None = None,
    ranges: list[tuple[str, ...]] | None = None,
    delete_source: bool = True,
) -> list[str]:
    """Build the argv for one worker. Never uses a shell; user input is validated first."""
    if service not in WORKER_SCRIPTS:
        raise ValueError(f"Unknown service '{service}'")
    command = [sys.executable, "-u", WORKER_SCRIPTS[service]]

    if service == "discovery":
        cleaned = (url or "").strip()
        if not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError("Enter a full URL starting with http:// or https://")
        return [*command, cleaned, "--output", str(jobs_root / DEFAULT_MANIFESTS["discovery"])]

    if service == "metadata" and stage == "apply":
        return [*command, "--stage", "apply", "--output-dir", str(jobs_root)]

    manifest_path = resolve_json_path(jobs_root, manifest or "")
    if not manifest_path.is_file():
        raise ValueError(f"{manifest} does not exist yet. Run the previous step first.")
    command = [*command, str(manifest_path), "--output-dir", str(jobs_root)]
    if service == "trimmer":
        requested_ranges = ranges or ([(start or "", end or "")] if start or end else [])
        if not input_file or not requested_ranges:
            raise ValueError("Choose an audio file and add at least one complete trim range")
        requested_ranges = validate_trim_ranges(requested_ranges)
        selected = (jobs_root / input_file).resolve()
        if not selected.is_relative_to(jobs_root.resolve()) or not selected.is_file():
            raise ValueError("Selected audio file is not inside the jobs directory or does not exist")
        command += ["--input-file", str(selected)]
        for values in requested_ranges:
            flag = "--piece" if len(values) == 4 else "--range"
            command += [flag, *values]
        if not delete_source:
            command += ["--keep-source"]
    elif service == "metadata":
        command += ["--stage", "prepare"]
    return command


def run_streaming(
    command: list[str],
    cwd: Path = ROOT,
    *,
    min_interval: float = 0.2,
) -> Iterator[tuple[str, int | None]]:
    """Run a command and yield (log_so_far, exit_code); exit_code is None while it is still running."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    log = f"$ {shlex.join(command)}\n"
    yield log, None
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    last_yield = 0.0
    try:
        assert process.stdout is not None
        for line in process.stdout:
            log += line
            if len(log) > MAX_LOG_CHARS:
                log = "[earlier output truncated]\n" + log[-MAX_LOG_CHARS:]
            now = time.monotonic()
            if now - last_yield >= min_interval:
                last_yield = now
                yield log, None
        code = process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
    yield log + f"\n[exit code {code}]\n", code

import argparse
import json
from pathlib import Path

from trimmer import choose_audio_file, trim_audio_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Trim a downloaded audio file in place and update its manifest")
    parser.add_argument("manifest", help="Path to the discovery/trim input manifest")
    parser.add_argument("--input-file", required=True, help="Audio file to trim, absolute or relative to output-dir")
    parser.add_argument("--start", required=True, help="Trim start as seconds or HH:MM:SS.mmm")
    parser.add_argument("--end", required=True, help="Trim end as seconds or HH:MM:SS.mmm")
    parser.add_argument("--output-dir", default="data/jobs", help="Jobs root")
    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    selected = Path(args.input_file)
    if not selected.is_absolute():
        selected = output_dir / selected
    audio_path = choose_audio_file(selected.parent, selected)
    result = trim_audio_file(Path(args.manifest), audio_path, output_dir, args.start, args.end)
    print(json.dumps({"status": "trimmed", "item": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

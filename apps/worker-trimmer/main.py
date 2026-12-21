import argparse
import json
from pathlib import Path

from trimmer import choose_audio_file, trim_audio_pieces


def main() -> None:
    parser = argparse.ArgumentParser(description="Trim a downloaded audio file in place and update its manifest")
    parser.add_argument("manifest", help="Path to the discovery/trim input manifest")
    parser.add_argument("--input-file", required=True, help="Audio file to trim, absolute or relative to output-dir")
    parser.add_argument("--start", help="Legacy single trim start as seconds or HH:MM:SS.mmm")
    parser.add_argument("--end", help="Legacy single trim end as seconds or HH:MM:SS.mmm")
    parser.add_argument(
        "--range",
        dest="ranges",
        action="append",
        nargs=2,
        metavar=("START", "END"),
        help="Trim range; repeat for contiguous pieces",
    )
    parser.add_argument(
        "--piece",
        dest="pieces",
        action="append",
        nargs=4,
        metavar=("START", "END", "OUTPUT_NAME", "COVER_PATH"),
        help="Piece with metadata; repeat for contiguous pieces",
    )
    parser.add_argument("--keep-source", action="store_true", help="Keep the original after all pieces succeed")
    parser.add_argument("--output-dir", default="data/jobs", help="Jobs root")
    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    selected = Path(args.input_file)
    if not selected.is_absolute():
        selected = output_dir / selected
    audio_path = choose_audio_file(selected.parent, selected)
    if bool(args.start) != bool(args.end):
        parser.error("--start and --end must be provided together")
    ranges = args.pieces or args.ranges or ([] if not args.start and not args.end else [(args.start, args.end)])
    if not ranges or ((args.pieces or args.ranges) and (args.start or args.end)):
        parser.error("provide either --start/--end, --range START END, or --piece START END NAME COVER")
    if args.pieces and args.ranges:
        parser.error("do not mix --piece and --range")
    result = trim_audio_pieces(
        Path(args.manifest),
        audio_path,
        output_dir,
        ranges,
        delete_source=not args.keep_source,
    )
    print(json.dumps({"status": "trimmed", "item": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

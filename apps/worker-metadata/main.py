import argparse
import json
from pathlib import Path

from metadata import apply_metadata_manifests, metadata_from_conversion_manifest, prepare_metadata_manifests


def main() -> None:
    parser = argparse.ArgumentParser(description="Build ffmpeg metadata manifests for converted audio files")
    parser.add_argument(
        "manifest",
        nargs="?",
        help="Path to the conversion manifest JSON file (not needed with --stage apply)",
    )
    parser.add_argument(
        "--output-dir",
        default="data/jobs",
        help="Directory that contains the converted item folders",
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="Skip the interactive review/edit prompt before embedding metadata into the MP3s.",
    )
    parser.add_argument(
        "--stage",
        choices=["all", "prepare", "apply"],
        default="all",
        help="prepare: write metadata_manifest.json only; apply: tag files from the existing manifest; all: both",
    )
    args = parser.parse_args()
    if args.stage != "apply" and not args.manifest:
        parser.error("the conversion manifest is required unless --stage apply is used")

    output_dir = Path(args.output_dir)
    if args.stage == "prepare":
        _, result = prepare_metadata_manifests(Path(args.manifest), output_dir)
    elif args.stage == "apply":
        result = apply_metadata_manifests(output_dir)
    else:
        result = metadata_from_conversion_manifest(
            Path(args.manifest),
            output_dir=output_dir,
            interactive=not args.no_prompt,
        )
    summary = {
        "manifest_path": args.manifest,
        "output_dir": str(output_dir),
        "stage": args.stage,
        "items": [
            {
                "index": item.get("item_index"),
                "folder_name": item.get("folder_name"),
                "audio_path": item["audio_path"],
                "cover_path": item.get("cover_path"),
                "metadata_count": len(item["metadata"]),
            }
            for item in result
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

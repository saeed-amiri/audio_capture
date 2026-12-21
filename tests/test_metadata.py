import json
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METADATA_DIR = ROOT / "apps" / "worker-metadata"
sys.path.insert(0, str(METADATA_DIR))

import metadata


class MetadataWorkerTests(unittest.TestCase):
    def test_build_metadata_map_includes_common_ffmpeg_fields(self):
        result = metadata.build_metadata_map(
            audio_path=Path("/tmp/book.mp3"),
            source_url="https://www.youtube.com/watch?v=abc123",
            title="Winterwende",
            artist="Elisabeth Langgasser",
            cover_path=Path("/tmp/book.webp"),
            language="de",
            narrator="Elisabeth Langgasser",
        )
        self.assertIn("title", result)
        self.assertIn("artist", result)
        self.assertIn("source", result)
        self.assertIn("cover_path", result)
        self.assertEqual(result["language"], "de")
        self.assertEqual(result["source"], "https://www.youtube.com/watch?v=abc123")

    def test_metadata_manifest_includes_required_fields(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            audio_path = output_dir / "audio.mp3"
            audio_path.write_bytes(b"fake mp3")
            cover_path = output_dir / "cover.webp"
            cover_path.write_bytes(b"fake webp")
            manifest = metadata.create_metadata_manifest(
                item={
                    "index": 1,
                    "folder_name": "0001__Demo_Book",
                    "title": "Demo Book",
                    "url": "https://example.com/book",
                    "output_path": str(audio_path),
                    "video_id": "abc123",
                },
                output_dir=output_dir,
                source_url="https://example.com/book",
                cover_path=cover_path,
                metadata_override={"title": "Demo Book", "artist": "Jane Doe", "language": "de"},
            )
            self.assertIn("metadata", manifest)
            self.assertIn("title", manifest["metadata"])
            self.assertEqual(manifest["metadata"]["artist"], "Jane Doe")
            self.assertEqual(manifest["cover_path"], str(cover_path))

    def _write_conversion(self, output_dir, folders):
        items = []
        for index, name in enumerate(folders, start=1):
            item_dir = output_dir / name
            item_dir.mkdir()
            audio = item_dir / "demo.mp3"
            audio.write_bytes(b"fake mp3")
            items.append(
                {
                    "index": index,
                    "folder_name": name,
                    "title": name,
                    "url": "https://example.com/" + name,
                    "output_path": str(audio),
                }
            )
        conversion = output_dir / "conversion_manifest.json"
        conversion.write_text(json.dumps({"items": items}), encoding="utf-8")
        return conversion

    def test_each_run_rewrites_root_manifest_instead_of_appending(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            root = output_dir / "metadata_manifest.json"
            root.write_text(json.dumps({"items": [{"folder_name": "stale"}]}), encoding="utf-8")
            conversion = self._write_conversion(output_dir, ["a", "b"])

            with unittest.mock.patch.object(metadata, "apply_metadata_to_file"):
                for _ in range(2):
                    metadata.metadata_from_conversion_manifest(
                        conversion, output_dir=output_dir, config={}, interactive=False
                    )

            folders = [i["folder_name"] for i in json.loads(root.read_text(encoding="utf-8"))["items"]]
            self.assertEqual(folders, ["a", "b"])

    def test_edits_to_root_manifest_during_review_are_applied(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            conversion = self._write_conversion(output_dir, ["a"])

            def fake_review(manifest_path, **kwargs):
                self.assertEqual(Path(manifest_path), output_dir / "metadata_manifest.json")
                data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
                data["items"][0]["metadata"]["artist"] = "Edited Artist"
                Path(manifest_path).write_text(json.dumps(data), encoding="utf-8")
                return True

            applied = []
            with unittest.mock.patch.object(metadata, "review_metadata_manifest", fake_review), \
                    unittest.mock.patch.object(metadata, "apply_metadata_to_file", applied.append):
                metadata.metadata_from_conversion_manifest(
                    conversion, output_dir=output_dir, config={}, interactive=True
                )

            self.assertEqual(applied[0]["metadata"]["artist"], "Edited Artist")

    def test_invalid_edited_manifest_raises_without_applying(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            conversion = self._write_conversion(output_dir, ["a"])

            def fake_review(manifest_path, **kwargs):
                Path(manifest_path).write_text("{ not json", encoding="utf-8")
                return True

            applied = []
            with unittest.mock.patch.object(metadata, "review_metadata_manifest", fake_review), \
                    unittest.mock.patch.object(metadata, "apply_metadata_to_file", applied.append):
                with self.assertRaises(ValueError):
                    metadata.metadata_from_conversion_manifest(
                        conversion, output_dir=output_dir, config={}, interactive=True
                    )
            self.assertEqual(applied, [])

    def test_build_ffmpeg_metadata_args_keeps_cover_and_common_keys(self):
        args = metadata.build_ffmpeg_metadata_args(
            {
                "title": "Winterwende",
                "artist": "Elisabeth Langgasser",
                "source": "https://example.com/book",
                "language": "de",
                "narrator": "Elisabeth Langgasser",
                "cover_path": "/tmp/book.webp",
            }
        )
        self.assertIn("-metadata", args)
        self.assertIn("title=Winterwende", args)
        self.assertIn("language=de", args)
        self.assertIn("source=https://example.com/book", args)

    def test_prepare_cover_for_metadata_converts_webp_to_jpeg(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir) / "cover.webp"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=red:s=200x200:d=1",
                    "-frames:v",
                    "1",
                    str(source),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            converted = metadata.prepare_cover_for_metadata(source)
            self.assertIsNotNone(converted)
            self.assertEqual(converted.suffix.lower(), ".jpg")
            self.assertTrue(converted.exists())

    def test_reviewed_manifest_is_copied_into_each_target_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            conversion = self._write_conversion(output_dir, ["a", "b"])

            def fake_review(manifest_path, **kwargs):
                data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
                data["items"][0]["metadata"]["artist"] = "Edited Artist"
                Path(manifest_path).write_text(json.dumps(data), encoding="utf-8")
                return True

            with unittest.mock.patch.object(metadata, "review_metadata_manifest", fake_review), \
                    unittest.mock.patch.object(metadata, "apply_metadata_to_file", lambda m: m):
                metadata.metadata_from_conversion_manifest(
                    conversion, output_dir=output_dir, config={}, interactive=True
                )

            copy_a = json.loads((output_dir / "a" / "metadata_manifest.json").read_text(encoding="utf-8"))
            copy_b = json.loads((output_dir / "b" / "metadata_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(copy_a["metadata"]["artist"], "Edited Artist")
            self.assertEqual(copy_a["folder_name"], "a")
            self.assertEqual(copy_b["folder_name"], "b")

    def test_prepare_creates_one_metadata_entry_per_converted_piece(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            item_dir = output_dir / "a"
            item_dir.mkdir()
            shared_cover = item_dir / "cover.webp"
            shared_cover.write_bytes(b"cover")
            pieces = [item_dir / "Title__part_01.mp3", item_dir / "Title__part_02.mp3"]
            covers = [item_dir / "Title__part_01.webp", item_dir / "Title__part_02.webp"]
            for cover in covers:
                cover.write_bytes(b"piece cover")
            for piece in pieces:
                piece.write_bytes(b"audio")
            conversion = output_dir / "conversion_manifest.json"
            conversion.write_text(json.dumps({"items": [
                {
                    "index": 1,
                    "piece_index": 1,
                    "folder_name": "a",
                    "title": "Title - Part 01",
                    "url": "https://example.com",
                    "output_path": str(pieces[0]),
                    "output_name": "My_First_Piece.mp3",
                    "cover_path": str(covers[0]),
                },
                {
                    "index": 1,
                    "piece_index": 2,
                    "folder_name": "a",
                    "title": "Title - Part 02",
                    "url": "https://example.com",
                    "output_path": str(pieces[1]),
                    "output_name": "My_Second_Piece.mp3",
                    "cover_path": str(covers[1]),
                },
            ]}), encoding="utf-8")

            _, manifests = metadata.prepare_metadata_manifests(conversion, output_dir)

            self.assertEqual(len(manifests), 2)
            self.assertEqual([item["piece_index"] for item in manifests], [1, 2])
            self.assertEqual([item["output_name"] for item in manifests], [
                "My_First_Piece.mp3",
                "My_Second_Piece.mp3",
            ])
            self.assertEqual([item["cover_path"] for item in manifests], [str(path) for path in covers])

    def test_each_piece_gets_its_own_manifest_copy_in_shared_folder(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            folder = output_dir / "a"
            folder.mkdir()
            manifests = [
                {
                    "item_index": 1,
                    "piece_index": 1,
                    "folder_name": "a",
                    "audio_path": str(folder / "part1.mp3"),
                    "output_name": "part1-final.mp3",
                    "metadata": {"title": "One"},
                },
                {
                    "item_index": 1,
                    "piece_index": 2,
                    "folder_name": "a",
                    "audio_path": str(folder / "part2.mp3"),
                    "output_name": "part2-final.mp3",
                    "metadata": {"title": "Two"},
                },
            ]

            copied = [metadata.copy_manifest_to_target_dir(manifest) for manifest in manifests]

            self.assertEqual(len(set(copied)), 2)
            self.assertTrue(all(path.exists() for path in copied))
            self.assertEqual(json.loads(copied[0].read_text(encoding="utf-8"))["piece_index"], 1)
            self.assertEqual(json.loads(copied[1].read_text(encoding="utf-8"))["piece_index"], 2)

    def test_url_cover_falls_back_to_local_manifest_cover(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            audio = folder / "source.mp3"
            local_cover = folder / "source.webp"
            audio.write_bytes(b"audio")
            local_cover.write_bytes(b"cover")
            manifest = {
                "audio_path": str(audio),
                "cover_path": str(local_cover),
                "metadata": {"cover_path": "https://www.youtube.com/watch?v=abc"},
            }

            with unittest.mock.patch.object(metadata, "prepare_cover_for_metadata", return_value=folder / "source.jpg"):
                prepared = metadata.resolve_cover_for_manifest(manifest)

            self.assertEqual(prepared, folder / "source.webp")
            self.assertEqual(manifest["metadata"]["cover_path"], str(local_cover))

    def test_prepare_stage_writes_manifest_without_tagging(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            conversion = self._write_conversion(output_dir, ["a"])
            with unittest.mock.patch.object(metadata, "apply_metadata_to_file") as apply:
                root, manifests = metadata.prepare_metadata_manifests(conversion, output_dir)
            apply.assert_not_called()
            self.assertEqual(root, output_dir / "metadata_manifest.json")
            self.assertEqual(json.loads(root.read_text(encoding="utf-8"))["items"][0]["folder_name"], "a")
            self.assertEqual(len(manifests), 1)

    def test_apply_stage_uses_saved_edits_and_follows_default_output_name(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            conversion = self._write_conversion(output_dir, ["a", "b"])
            root, _ = metadata.prepare_metadata_manifests(conversion, output_dir)
            data = json.loads(root.read_text(encoding="utf-8"))
            data["items"][0]["metadata"].update({"title": "Demo", "artist": "Jane"})
            data["items"][1]["output_name"] = "Mine.mp3"
            root.write_text(json.dumps(data), encoding="utf-8")

            applied = []

            def apply_and_record(manifest):
                manifest["output_path"] = str(Path(manifest["audio_path"]).parent / manifest["output_name"])
                manifest["removed_original"] = True
                applied.append(manifest)

            with unittest.mock.patch.object(metadata, "apply_metadata_to_file", apply_and_record):
                metadata.apply_metadata_manifests(output_dir)

            self.assertEqual([m["output_name"] for m in applied], ["Demo-Jane.mp3", "Mine.mp3"])
            self.assertTrue((output_dir / "a" / "metadata_manifest.json").exists())
            saved = json.loads(root.read_text(encoding="utf-8"))
            self.assertTrue(saved["items"][0]["removed_original"])
            self.assertTrue(saved["items"][0]["output_path"].endswith("Demo-Jane.mp3"))

    def test_default_output_name_is_title_dash_artist_with_underscores(self):
        name = metadata.default_output_name(
            {"title": "Winterwende", "artist": "Elisabeth Langgasser"}, Path("/x/source.mp3")
        )
        self.assertEqual(name, "Winterwende-Elisabeth_Langgasser.mp3")
        self.assertEqual(metadata.default_output_name({"title": "A/B: C"}, Path("/x/s.mp3")), "AB_C.mp3")

    def test_output_name_follows_edited_artist_unless_user_changed_it(self):
        for custom, expected in ((None, "Demo-Jane.mp3"), ("My_Name.mp3", "My_Name.mp3")):
            with tempfile.TemporaryDirectory() as tmpdir:
                output_dir = Path(tmpdir)
                conversion = self._write_conversion(output_dir, ["a"])

                def fake_review(manifest_path, **kwargs):
                    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
                    data["items"][0]["metadata"]["title"] = "Demo"
                    data["items"][0]["metadata"]["artist"] = "Jane"
                    if custom:
                        data["items"][0]["output_name"] = custom
                    Path(manifest_path).write_text(json.dumps(data), encoding="utf-8")
                    return True

                applied = []
                with unittest.mock.patch.object(metadata, "review_metadata_manifest", fake_review), \
                        unittest.mock.patch.object(metadata, "apply_metadata_to_file", applied.append):
                    metadata.metadata_from_conversion_manifest(
                        conversion, output_dir=output_dir, config={}, interactive=True
                    )
                self.assertEqual(applied[0]["output_name"], expected)

    def test_apply_writes_tagged_file_under_output_name_and_removes_source(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            source = folder / "source.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=duration=1", str(source)],
                check=True, capture_output=True,
            )
            result_manifest = metadata.apply_metadata_to_file(
                {
                    "audio_path": str(source),
                    "output_name": "../Custom_Name",
                    "metadata": {"title": "T", "artist": "A"},
                }
            )
            tagged = folder / "Custom_Name.mp3"
            self.assertTrue(tagged.exists())
            self.assertFalse(source.exists())
            self.assertTrue(result_manifest["removed_original"])
            self.assertEqual(result_manifest["output_path"], str(tagged))
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format_tags=artist", "-of", "csv=p=0", str(tagged)],
                check=True, capture_output=True, text=True,
            )
            self.assertEqual(probe.stdout.strip(), "A")

    def test_review_metadata_manifest_accepts_default_yes(self):
        with unittest.mock.patch("metadata.input", return_value=""):
            self.assertTrue(metadata.review_metadata_manifest(Path("/tmp/demo.json"), interactive=True))

    def test_review_metadata_manifest_declines_on_no(self):
        with unittest.mock.patch("metadata.input", return_value="n"):
            self.assertFalse(metadata.review_metadata_manifest(Path("/tmp/demo.json"), interactive=True))


if __name__ == "__main__":
    unittest.main()

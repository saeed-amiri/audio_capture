import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIMMER_DIR = ROOT / "apps" / "worker-trimmer"
sys.path.insert(0, str(TRIMMER_DIR))

import trimmer  # noqa: E402


class TrimmerTests(unittest.TestCase):
    def test_parse_time_accepts_seconds_and_clock_values(self):
        self.assertEqual(trimmer.parse_time("4"), 4)
        self.assertEqual(trimmer.parse_time("01:02:03.5"), 3723.5)
        with self.assertRaises(ValueError):
            trimmer.parse_time("1:99")
        with self.assertRaises(ValueError):
            trimmer.normalize_times("00:30", "00:04")

    def test_choose_audio_file_prefers_non_mp3_download(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            (folder / "audio.mp3").write_bytes(b"x")
            (folder / "audio.webm").write_bytes(b"x")
            self.assertEqual(trimmer.choose_audio_file(folder).name, "audio.webm")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg is not installed")
    def test_trim_replaces_original_and_updates_manifests(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jobs = Path(tmpdir)
            item_dir = jobs / "0001__Demo"
            item_dir.mkdir()
            source = item_dir / "Demo.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=10", "-q:a", "4", str(source)],
                check=True,
                capture_output=True,
            )
            manifest = jobs / "discovery_manifest.json"
            item = {
                "index": 1,
                "video_id": "abc",
                "title": "Demo",
                "url": "https://example.com/demo",
                "folder_name": "0001__Demo",
            }
            manifest.write_text(json.dumps([item]), encoding="utf-8")

            result = trimmer.trim_audio_file(manifest, source, jobs, "2", "5")

            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertAlmostEqual(float(probe.stdout.strip()), 3, delta=0.25)
            self.assertTrue(source.exists())
            self.assertEqual(result["trim"]["start_seconds"], 2)
            updated = json.loads(manifest.read_text(encoding="utf-8"))[0]
            self.assertEqual(updated["trim"]["end"], "5")
            self.assertEqual(
                len(json.loads((jobs / "trim_manifest.json").read_text(encoding="utf-8"))["items"]),
                1,
            )
            item_manifest = json.loads((item_dir / "trim_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(item_manifest["trim"]["start"], "2")
            copied_main = json.loads((item_dir / "discovery_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(copied_main[0]["trim"]["end"], "5")

    def test_keep_source_creates_numbered_piece_without_removing_original(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jobs = Path(tmpdir)
            item_dir = jobs / "a"
            item_dir.mkdir()
            source = item_dir / "audio.mp3"
            (item_dir / "audio.webp").write_bytes(b"cover")
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=duration=4", str(source)],
                check=True,
                capture_output=True,
            )
            manifest = jobs / "discovery_manifest.json"
            manifest.write_text(json.dumps([{"folder_name": "a", "title": "A"}]), encoding="utf-8")

            result = trimmer.trim_audio_pieces(
                manifest, source, jobs, [("1", "3")], delete_source=False
            )

            output = item_dir / "audio__part_01.mp3"
            self.assertTrue(source.exists())
            self.assertTrue(output.exists())
            self.assertFalse(result["trim"]["original_removed"])
            self.assertEqual(result["trim"]["outputs"], [str(output)])
            self.assertEqual(result["trim"]["ranges"][0]["output_name"], "audio.mp3")
            self.assertEqual(result["trim"]["ranges"][0]["cover_path"], str(item_dir / "audio__part_01.webp"))

    def test_multiple_pieces_must_be_contiguous_and_keep_original_name_pattern(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jobs = Path(tmpdir)
            item_dir = jobs / "a"
            item_dir.mkdir()
            source = item_dir / "chapter.webm"
            (item_dir / "chapter.webp").write_bytes(b"cover")
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=duration=6", "-c:a", "libopus", str(source)],
                check=True,
                capture_output=True,
            )
            manifest = jobs / "discovery_manifest.json"
            manifest.write_text(json.dumps([{"folder_name": "a", "title": "A"}]), encoding="utf-8")

            custom_cover = item_dir / "custom-cover.jpg"
            custom_cover.write_bytes(b"custom cover")
            result = trimmer.trim_audio_pieces(
                manifest,
                source,
                jobs,
                [("0", "2", "Chapter_One", str(custom_cover)), ("1", "5", "Chapter_Two", "")],
                delete_source=True,
            )

            outputs = [item_dir / "chapter__part_01.webm", item_dir / "chapter__part_02.webm"]
            self.assertFalse(source.exists())
            self.assertTrue(all(path.exists() for path in outputs))
            self.assertTrue((item_dir / "chapter__part_01.jpg").exists())
            self.assertTrue((item_dir / "chapter__part_02.webp").exists())
            self.assertTrue(result["trim"]["original_removed"])
            self.assertEqual(result["trim"]["outputs"], [str(path) for path in outputs])
            self.assertEqual(result["trim"]["ranges"][0]["output_name"], "Chapter_One.mp3")
            self.assertEqual(
                result["trim"]["ranges"][0]["cover_path"],
                str(item_dir / "chapter__part_01.jpg"),
            )
            copied = json.loads((item_dir / "discovery_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(copied[0]["trim"]["ranges"]), 2)

    def test_conversion_manifest_object_shape_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jobs = Path(tmpdir)
            item_dir = jobs / "a"
            item_dir.mkdir()
            source = item_dir / "audio.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=duration=2", str(source)],
                check=True,
                capture_output=True,
            )
            manifest = jobs / "conversion_manifest.json"
            document = {
                "manifest_path": "source.json",
                "output_dir": str(jobs),
                "items": [{"index": 1, "folder_name": "a", "title": "A"}],
            }
            manifest.write_text(json.dumps(document), encoding="utf-8")

            trimmer.trim_audio_file(manifest, source, jobs, "0", "1")

            updated = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertIsInstance(updated, dict)
            self.assertEqual(updated["manifest_path"], "source.json")
            self.assertEqual(updated["items"][0]["trim"]["end"], "1")
            copied = json.loads((item_dir / "conversion_manifest.json").read_text(encoding="utf-8"))
            self.assertIsInstance(copied, dict)

    def test_failed_ffmpeg_does_not_replace_source_or_manifest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            jobs = Path(tmpdir)
            item_dir = jobs / "a"
            item_dir.mkdir()
            source = item_dir / "bad.mp3"
            source.write_bytes(b"not audio")
            manifest = jobs / "discovery_manifest.json"
            manifest.write_text(json.dumps([{"folder_name": "a", "title": "bad"}]), encoding="utf-8")
            original_manifest = manifest.read_text(encoding="utf-8")

            with self.assertRaises(RuntimeError):
                trimmer.trim_audio_file(manifest, source, jobs, "0", "1")

            self.assertEqual(source.read_bytes(), b"not audio")
            self.assertEqual(manifest.read_text(encoding="utf-8"), original_manifest)
            self.assertFalse((item_dir / ".bad.trim.mp3").exists())


if __name__ == "__main__":
    unittest.main()

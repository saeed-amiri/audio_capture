import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "apps" / "ui-gradio"
sys.path.insert(0, str(UI_DIR))

import ui_core  # noqa: E402


class JsonFileAccessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.jobs = Path(self._tmp.name).resolve()

    def test_lists_json_files_with_top_level_manifests_first(self):
        (self.jobs / "b_manifest.json").write_text("{}", encoding="utf-8")
        (self.jobs / "a_item").mkdir()
        (self.jobs / "a_item" / "metadata_manifest.json").write_text("{}", encoding="utf-8")
        (self.jobs / "a_item" / "notes.txt").write_text("x", encoding="utf-8")
        (self.jobs / "a_manifest.json").write_text("{}", encoding="utf-8")

        self.assertEqual(
            ui_core.list_json_files(self.jobs),
            ["a_manifest.json", "b_manifest.json", "a_item/metadata_manifest.json"],
        )
        self.assertEqual(ui_core.list_manifests(self.jobs), ["a_manifest.json", "b_manifest.json"])

    def test_missing_jobs_dir_lists_nothing(self):
        self.assertEqual(ui_core.list_json_files(self.jobs / "nope"), [])

    def test_paths_outside_jobs_dir_or_non_json_are_rejected(self):
        for bad in ("../secret.json", "/etc/passwd.json", "a/../../x.json", "notes.txt", "", "   "):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ui_core.resolve_json_path(self.jobs, bad)

    def test_symlink_escaping_jobs_dir_is_rejected(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in outside.iterdir()] and outside.rmdir())
        (outside / "secret.json").write_text("{}", encoding="utf-8")
        (self.jobs / "link").symlink_to(outside)
        with self.assertRaises(ValueError):
            ui_core.read_json_file(self.jobs, "link/secret.json")

    def test_save_keeps_formatting_and_round_trips(self):
        text = '{\n  "items": [1, 2]\n}\n'
        ui_core.save_json_file(self.jobs, "m.json", text)
        self.assertEqual(ui_core.read_json_file(self.jobs, "m.json"), text)

    def test_invalid_json_is_not_saved_and_reports_position(self):
        target = self.jobs / "m.json"
        target.write_text('{"keep": true}', encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            ui_core.save_json_file(self.jobs, "m.json", '{"a": }')
        self.assertIn("line 1", str(ctx.exception))
        self.assertEqual(target.read_text(encoding="utf-8"), '{"keep": true}')

    def test_reading_a_missing_file_explains_what_to_do(self):
        with self.assertRaises(ValueError) as ctx:
            ui_core.read_json_file(self.jobs, "metadata_manifest.json")
        self.assertIn("does not exist yet", str(ctx.exception))

    def test_unicode_survives_round_trip(self):
        text = json.dumps({"title": "Gänsemagd - Märchen"}, ensure_ascii=False)
        ui_core.save_json_file(self.jobs, "u.json", text)
        self.assertEqual(ui_core.read_json_file(self.jobs, "u.json"), text)

    def test_file_info_reports_size_and_mtime(self):
        (self.jobs / "m.json").write_text("{}", encoding="utf-8")
        self.assertRegex(ui_core.file_info(self.jobs, "m.json"), r"KB · modified \d{4}-\d{2}-\d{2}")


class BuildCommandTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.jobs = Path(self._tmp.name).resolve()
        (self.jobs / "discovery_manifest.json").write_text("{}", encoding="utf-8")
        (self.jobs / "conversion_manifest.json").write_text("{}", encoding="utf-8")

    def test_audio_files_are_limited_to_manifest_folders_and_prefer_non_mp3(self):
        folder = self.jobs / "a"
        folder.mkdir()
        (folder / "voice.webm").write_bytes(b"x")
        (folder / "converted.mp3").write_bytes(b"x")
        (folder / "thumb.jpg").write_bytes(b"x")
        other = self.jobs / "b"
        other.mkdir()
        (other / "other.mp3").write_bytes(b"x")
        (self.jobs / "discovery_manifest.json").write_text(
            json.dumps([{"folder_name": "a"}]), encoding="utf-8"
        )

        self.assertEqual(
            ui_core.list_audio_files(self.jobs, "discovery_manifest.json"),
            ["a/voice.webm", "a/converted.mp3"],
        )

    def test_discovery_uses_url_and_default_output(self):
        command = ui_core.build_command("discovery", self.jobs, url="  https://youtu.be/x  ")
        self.assertEqual(command[2], "apps/worker-discovery/main.py")
        self.assertEqual(command[3], "https://youtu.be/x")
        self.assertEqual(command[command.index("--output") + 1], str(self.jobs / "discovery_manifest.json"))

    def test_discovery_rejects_non_http_input_including_option_lookalikes(self):
        for bad in ("", "  ", "youtube.com/watch", "--output=/etc/x", "file:///etc/passwd"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ui_core.build_command("discovery", self.jobs, url=bad)

    def test_workers_get_manifest_and_output_dir(self):
        for service in ("download", "convert", "transcript"):
            command = ui_core.build_command(service, self.jobs, manifest="discovery_manifest.json")
            self.assertEqual(command[2], ui_core.WORKER_SCRIPTS[service])
            self.assertEqual(command[3], str(self.jobs / "discovery_manifest.json"))
            self.assertEqual(command[command.index("--output-dir") + 1], str(self.jobs))

    def test_validate_trim_ranges_allows_independent_start_times(self):
        ranges = [("0", "2"), ("3", "00:00:05"), ("4", "6")]
        self.assertEqual(ui_core.validate_trim_ranges(ranges), ranges)
        for invalid in ([], [("2", "1")], [("bad", "2")]):
            with self.subTest(ranges=invalid), self.assertRaises(ValueError):
                ui_core.validate_trim_ranges(invalid)

    def test_trimmer_command_has_file_and_times(self):
        folder = self.jobs / "a"
        folder.mkdir()
        audio = folder / "voice.webm"
        audio.write_bytes(b"x")
        (self.jobs / "discovery_manifest.json").write_text(
            json.dumps([{"folder_name": "a"}]), encoding="utf-8"
        )

        command = ui_core.build_command(
            "trimmer",
            self.jobs,
            manifest="discovery_manifest.json",
            input_file="a/voice.webm",
            start="00:00:04",
            end="00:00:31",
        )
        self.assertIn("--input-file", command)
        range_index = command.index("--range")
        self.assertEqual(command[range_index + 1 : range_index + 3], ["00:00:04", "00:00:31"])
        self.assertNotIn("--keep-source", command)
        with self.assertRaises(ValueError):
            ui_core.build_command("trimmer", self.jobs, manifest="discovery_manifest.json")

        multi = ui_core.build_command(
            "trimmer",
            self.jobs,
            manifest="discovery_manifest.json",
            input_file="a/voice.webm",
            ranges=[
                ("0", "2", "First.mp3", str(self.jobs / "a" / "first.jpg")),
                ("2", "5", "Second.mp3", str(self.jobs / "a" / "second.jpg")),
            ],
            delete_source=False,
        )
        self.assertEqual(multi.count("--piece"), 2)
        self.assertIn("--keep-source", multi)

    def test_metadata_prepare_and_apply_stages(self):
        prepare = ui_core.build_command("metadata", self.jobs, manifest="conversion_manifest.json", stage="prepare")
        self.assertEqual(prepare[prepare.index("--stage") + 1], "prepare")
        self.assertIn(str(self.jobs / "conversion_manifest.json"), prepare)

        apply = ui_core.build_command("metadata", self.jobs, stage="apply")
        self.assertEqual(apply[apply.index("--stage") + 1], "apply")
        self.assertNotIn("conversion_manifest.json", " ".join(apply))

    def test_missing_manifest_asks_to_run_previous_step(self):
        with self.assertRaises(ValueError) as ctx:
            ui_core.build_command("convert", self.jobs, manifest="nope.json")
        self.assertIn("Run the previous step", str(ctx.exception))

    def test_unknown_service_and_escaping_manifest_are_rejected(self):
        with self.assertRaises(ValueError):
            ui_core.build_command("rm", self.jobs)
        with self.assertRaises(ValueError):
            ui_core.build_command("download", self.jobs, manifest="../x.json")


class RunStreamingTests(unittest.TestCase):
    def test_streams_output_and_reports_exit_code(self):
        script = "import sys; print('one'); print('two'); sys.exit(3)"
        updates = list(ui_core.run_streaming([sys.executable, "-c", script], min_interval=0))
        log, code = updates[-1]
        self.assertEqual(code, 3)
        self.assertIn("one\ntwo", log)
        self.assertIn("[exit code 3]", log)
        self.assertTrue(all(c is None for _, c in updates[:-1]))

    def test_stderr_is_merged_into_the_log(self):
        script = "import sys; print('boom', file=sys.stderr)"
        log, code = list(ui_core.run_streaming([sys.executable, "-c", script], min_interval=0))[-1]
        self.assertEqual(code, 0)
        self.assertIn("boom", log)

    def test_closing_the_generator_terminates_the_process(self):
        script = "import time; print('started', flush=True); time.sleep(60)"
        stream = ui_core.run_streaming([sys.executable, "-c", script], min_interval=0)
        started = time.monotonic()
        for log, _ in stream:
            if "started" in log:
                break
        stream.close()
        self.assertLess(time.monotonic() - started, 20)


class AppBuildTests(unittest.TestCase):
    def test_app_builds(self):
        try:
            import gradio  # noqa: F401
        except ImportError:
            self.skipTest("gradio is not installed (uv sync --group ui)")
        import app

        self.assertIsNotNone(app.build_app())

    def test_app_launches_with_theme_and_css(self):
        try:
            import gradio  # noqa: F401
        except ImportError:
            self.skipTest("gradio is not installed (uv sync --group ui)")
        import app

        demo = app.build_app()
        demo.launch(theme=app.THEME, css=app.CSS, prevent_thread_lock=True, quiet=True, server_name="127.0.0.1")
        self.addCleanup(demo.close)


if __name__ == "__main__":
    unittest.main()

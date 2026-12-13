"""Gradio web UI that drives every worker and lets you edit the JSON manifests."""

from __future__ import annotations

import html

import gradio as gr
from ui_core import (
    DEFAULT_MANIFESTS,
    build_command,
    file_info,
    get_jobs_root,
    list_audio_files,
    list_json_files,
    list_manifests,
    read_json_file,
    run_streaming,
    save_json_file,
)

JOBS = get_jobs_root()

THEME = gr.themes.Base(
    primary_hue="indigo",
    neutral_hue="slate",
    radius_size=gr.themes.sizes.radius_lg,
    font=[gr.themes.Font(name) for name in ("Inter", "ui-sans-serif", "system-ui", "sans-serif")],
    font_mono=[gr.themes.Font(name) for name in ("JetBrains Mono", "ui-monospace", "SFMono-Regular", "monospace")],
)

CSS = """
.gradio-container { width: 100% !important; max-width: 1080px !important; margin: 0 auto !important; }
#hero { padding: 1.2rem 0 .4rem; }
#hero h1 { font-size: 1.65rem; font-weight: 650; letter-spacing: -.02em; margin: 0; }
#hero p { margin: .3rem 0 0; color: var(--body-text-color-subdued); }
.note { color: var(--body-text-color-subdued); font-size: .93rem; margin: 0 0 .4rem; }
.pill { display: inline-flex; align-items: center; gap: .5rem; padding: .22rem .75rem; border-radius: 999px;
        font-size: .82rem; font-weight: 500; border: 1px solid var(--border-color-primary); }
.pill::before { content: ""; width: .5rem; height: .5rem; border-radius: 50%; background: currentColor; }
.pill.idle { color: var(--body-text-color-subdued); }
.pill.running { color: #6366f1; }
.pill.running::before { animation: pulse 1.1s ease-in-out infinite; }
.pill.ok { color: #16a34a; }
.pill.error { color: #dc2626; }
@keyframes pulse { 50% { opacity: .25; transform: scale(.8); } }
.log textarea { font-family: var(--font-mono); font-size: .82rem; line-height: 1.5; }
.editor { border-radius: var(--radius-lg); }
.editor .cm-editor { font-size: .85rem; }
/* The editor measures its height while its tab is hidden, which inflates it; pin the height instead. */
.editor .cm-scroller { min-height: 520px !important; max-height: 72vh !important; }
footer { display: none !important; }
"""


def pill(kind: str, message: str) -> str:
    return f'<span class="pill {kind}">{html.escape(message)}</span>'


IDLE = pill("idle", "Ready")


def pick(choices: list[str], current: str | None, default: str | None = None) -> str | None:
    for candidate in (current, default):
        if candidate in choices:
            return candidate
    return choices[0] if choices else None


def manifest_dropdown(label: str, default: str) -> gr.Dropdown:
    choices = list_manifests(JOBS)
    # Paths are validated server-side; allowing custom values avoids rejecting files created after startup.
    return gr.Dropdown(
        label=label,
        choices=choices,
        value=pick(choices, None, default),
        interactive=True,
        allow_custom_value=True,
    )


def manifest_update(current: str | None, default: str):
    choices = list_manifests(JOBS)
    return gr.update(choices=choices, value=pick(choices, current, default))


def files_update(current: str | None):
    choices = list_json_files(JOBS)
    return gr.update(choices=choices, value=pick(choices, current))


def audio_update(current: str | None, manifest: str | None):
    choices = list_audio_files(JOBS, manifest)
    return gr.update(choices=choices, value=pick(choices, current))


def stream_worker(service: str, **kwargs):
    """Yield (log, status) while a worker runs; shared by every run button."""
    try:
        command = build_command(service, JOBS, **kwargs)
    except ValueError as exc:
        yield "", pill("error", str(exc))
        return
    yield "", pill("running", "Running")
    for log, code in run_streaming(command):
        if code is None:
            yield log, pill("running", "Running")
        elif code == 0:
            yield log, pill("ok", "Finished")
        else:
            yield log, pill("error", f"Failed (exit code {code})")


def run_panel():
    with gr.Row(equal_height=True):
        run = gr.Button("Run", variant="primary", scale=3)
        stop = gr.Button("Stop", variant="secondary", scale=1)
    status = gr.HTML(IDLE)
    log = gr.Textbox(
        label="Output",
        lines=12,
        max_lines=12,
        interactive=False,
        autoscroll=True,
        elem_classes="log",
        buttons=["copy"],
    )
    return run, stop, status, log


def wire_run(run, stop, handler, inputs, status, log):
    event = run.click(
        handler,
        inputs,
        [log, status],
        concurrency_id="worker",
        concurrency_limit=1,
        show_progress="hidden",
    )
    stop.click(lambda: pill("idle", "Stopped"), None, status, cancels=[event])
    return event


def editor(label: str, lines: int, max_lines: int):
    return gr.Code(
        label=label,
        language="json",
        lines=lines,
        max_lines=max_lines,
        interactive=True,
        elem_classes="editor",
        wrap_lines=True,
    )


def load_editor(name: str | None, *, missing_ok: bool = False):
    if not name:
        return "", pill("idle", "Select a file")
    try:
        text = read_json_file(JOBS, name)
    except ValueError as exc:
        return "", pill("idle" if missing_ok else "error", str(exc))
    return text, pill("idle", f"{name} · {file_info(JOBS, name)}")


def save_editor(name: str | None, text: str):
    if not name:
        return pill("error", "Select a file first")
    try:
        message = save_json_file(JOBS, name, text)
    except ValueError as exc:
        return pill("error", str(exc))
    return pill("ok", message)


def build_app() -> gr.Blocks:
    with gr.Blocks(title="Audio Capture", fill_width=True) as demo:
        gr.HTML(
            '<div id="hero"><h1>Audio Capture</h1>'
            "<p>Discover, download, convert, transcribe and tag audio. One step at a time.</p></div>"
        )

        with gr.Tabs():
            with gr.Tab("1 · Discover"):
                gr.HTML('<p class="note">Paste a video, playlist or channel URL. Writes discovery_manifest.json.</p>')
                url = gr.Textbox(
                    label="YouTube URL",
                    placeholder="https://www.youtube.com/watch?v=…",
                    lines=1,
                    max_lines=1,
                )
                run_d, stop_d, status_d, log_d = run_panel()

            with gr.Tab("2 · Download"):
                gr.HTML('<p class="note">Downloads audio for every item in a discovery manifest.</p>')
                manifest_dl = manifest_dropdown("Manifest", DEFAULT_MANIFESTS["discovery"])
                run_dl, stop_dl, status_dl, log_dl = run_panel()

            with gr.Tab("3 · Trim"):
                gr.HTML(
                    '<p class="note">Trim one downloaded audio file in place. The original name is kept and '
                    "the selected file, not a generated copy, is replaced.</p>"
                )
                with gr.Row(equal_height=True):
                    manifest_tm = manifest_dropdown("Manifest", DEFAULT_MANIFESTS["discovery"])
                    audio_tm = gr.Dropdown(
                        label="Audio file",
                        choices=list_audio_files(JOBS, DEFAULT_MANIFESTS["discovery"]),
                        value=pick(list_audio_files(JOBS, DEFAULT_MANIFESTS["discovery"]), None),
                        interactive=True,
                        allow_custom_value=True,
                        scale=2,
                    )
                    refresh_tm = gr.Button("Refresh", variant="secondary", scale=1)
                with gr.Row(equal_height=True):
                    start_tm = gr.Textbox(label="Start time", placeholder="00:00:04", lines=1, max_lines=1)
                    end_tm = gr.Textbox(label="End time", placeholder="00:00:31", lines=1, max_lines=1)
                run_tm, stop_tm, status_tm, log_tm = run_panel()

            with gr.Tab("4 · Convert"):
                gr.HTML('<p class="note">Converts trimmed audio. Writes conversion_manifest.json.</p>')
                manifest_cv = manifest_dropdown("Manifest", DEFAULT_MANIFESTS["discovery"])
                run_cv, stop_cv, status_cv, log_cv = run_panel()

            with gr.Tab("5 · Transcript"):
                gr.HTML('<p class="note">Collects subtitles or captions. Writes transcript_manifest.json.</p>')
                manifest_tr = manifest_dropdown("Manifest", DEFAULT_MANIFESTS["conversion"])
                run_tr, stop_tr, status_tr, log_tr = run_panel()

            with gr.Tab("6 · Metadata"):
                gr.HTML(
                    '<p class="note"><b>1.</b> Prepare the manifest &nbsp; <b>2.</b> Edit and save it below &nbsp; '
                    "<b>3.</b> Apply to the audio files.</p>"
                )
                manifest_md = manifest_dropdown("Conversion manifest", DEFAULT_MANIFESTS["conversion"])
                with gr.Row(equal_height=True):
                    prepare_md = gr.Button("1 · Prepare manifest", variant="secondary", scale=1)
                    stop_md = gr.Button("Stop", variant="secondary", scale=1)
                md_editor = editor("metadata_manifest.json", lines=26, max_lines=44)
                with gr.Row(equal_height=True):
                    save_md = gr.Button("2 · Save", variant="secondary", scale=1)
                    reload_md = gr.Button("Reload", variant="secondary", scale=1)
                    apply_md = gr.Button("3 · Apply to audio files", variant="primary", scale=2)
                status_md = gr.HTML(IDLE)
                log_md = gr.Textbox(
                    label="Output",
                    lines=8,
                    max_lines=8,
                    interactive=False,
                    autoscroll=True,
                    elem_classes="log",
                    buttons=["copy"],
                )

            with gr.Tab("JSON files"):
                gr.HTML('<p class="note">Every JSON file under the jobs folder. Open, edit and save.</p>')
                with gr.Row(equal_height=True):
                    files_dd = gr.Dropdown(
                        label="File",
                        choices=list_json_files(JOBS),
                        value=pick(list_json_files(JOBS), None),
                        interactive=True,
                        allow_custom_value=True,
                        scale=5,
                    )
                    refresh_files = gr.Button("Refresh", variant="secondary", scale=1)
                files_editor = editor("Content", lines=30, max_lines=46)
                with gr.Row(equal_height=True):
                    save_files = gr.Button("Save", variant="primary", scale=2)
                    reload_files = gr.Button("Reload", variant="secondary", scale=1)
                status_files = gr.HTML(IDLE)

        dropdowns = [manifest_dl, manifest_cv, manifest_tr, manifest_md, files_dd]
        defaults = [
            DEFAULT_MANIFESTS["discovery"],
            DEFAULT_MANIFESTS["discovery"],
            DEFAULT_MANIFESTS["conversion"],
            DEFAULT_MANIFESTS["conversion"],
        ]

        def refresh_all(dl, cv, tr, md, current_file):
            return [
                manifest_update(dl, defaults[0]),
                manifest_update(cv, defaults[1]),
                manifest_update(tr, defaults[2]),
                manifest_update(md, defaults[3]),
                files_update(current_file),
            ]

        def after_run(*values):
            return refresh_all(*values)

        def refresh_and_load_metadata(*values):
            text, status = load_editor(DEFAULT_MANIFESTS["metadata"], missing_ok=True)
            return [*refresh_all(*values), text, status]

        # Discover
        def run_discover(link):
            yield from stream_worker("discovery", url=link)

        wire_run(run_d, stop_d, run_discover, [url], status_d, log_d).then(after_run, dropdowns, dropdowns)

        # Download / Convert / Transcript
        def make_handler(service):
            def handler(name):
                yield from stream_worker(service, manifest=name)

            return handler

        for service, dropdown, run, stop, status, log in (
            ("download", manifest_dl, run_dl, stop_dl, status_dl, log_dl),
            ("convert", manifest_cv, run_cv, stop_cv, status_cv, log_cv),
            ("transcript", manifest_tr, run_tr, stop_tr, status_tr, log_tr),
        ):
            wire_run(run, stop, make_handler(service), [dropdown], status, log).then(after_run, dropdowns, dropdowns)

        def run_trim(name, audio_file, start, end):
            yield from stream_worker(
                "trimmer",
                manifest=name,
                input_file=audio_file,
                start=start,
                end=end,
            )

        trim_event = wire_run(
            run_tm,
            stop_tm,
            run_trim,
            [manifest_tm, audio_tm, start_tm, end_tm],
            status_tm,
            log_tm,
        )
        trim_event.then(audio_update, [audio_tm, manifest_tm], audio_tm)
        manifest_tm.change(audio_update, [audio_tm, manifest_tm], audio_tm)
        refresh_tm.click(audio_update, [audio_tm, manifest_tm], audio_tm)

        # Metadata: prepare -> edit -> save -> apply
        def editor_text_after_clean_run(last_status: str):
            if 'class="pill ok"' in last_status:
                return load_editor(DEFAULT_MANIFESTS["metadata"], missing_ok=True)[0]
            return gr.update()

        def prepare(name):
            log, last_status = "", IDLE
            for log, last_status in stream_worker("metadata", manifest=name, stage="prepare"):
                yield log, last_status, gr.update()
            yield log, last_status, editor_text_after_clean_run(last_status)

        def apply_edits(text):
            saved = save_editor(DEFAULT_MANIFESTS["metadata"], text)
            if 'class="pill error"' in saved:
                yield "", saved, gr.update()
                return
            log, last_status = "", saved
            for log, last_status in stream_worker("metadata", stage="apply"):
                yield log, last_status, gr.update()
            # The worker rewrites the manifest (for example the final output_name); show it after a clean run.
            yield log, last_status, editor_text_after_clean_run(last_status)

        md_outputs = [log_md, status_md, md_editor]
        run_options = {"concurrency_id": "worker", "concurrency_limit": 1, "show_progress": "hidden"}
        prepare_event = prepare_md.click(prepare, [manifest_md], md_outputs, **run_options)
        prepare_event.then(after_run, dropdowns, dropdowns)
        apply_event = apply_md.click(apply_edits, [md_editor], md_outputs, **run_options)
        apply_event.then(after_run, dropdowns, dropdowns)
        stop_md.click(lambda: pill("idle", "Stopped"), None, status_md, cancels=[prepare_event, apply_event])

        save_md.click(lambda text: save_editor(DEFAULT_MANIFESTS["metadata"], text), [md_editor], status_md)
        reload_md.click(
            lambda: load_editor(DEFAULT_MANIFESTS["metadata"], missing_ok=True),
            None,
            [md_editor, status_md],
        )

        # JSON files
        files_dd.change(load_editor, [files_dd], [files_editor, status_files])
        reload_files.click(load_editor, [files_dd], [files_editor, status_files])
        save_files.click(save_editor, [files_dd, files_editor], status_files)
        refresh_files.click(lambda current: files_update(current), [files_dd], files_dd)

        demo.load(
            refresh_and_load_metadata,
            dropdowns,
            [*dropdowns, md_editor, status_md],
        ).then(load_editor, [files_dd], [files_editor, status_files])

    return demo


def main() -> None:
    build_app().launch(theme=THEME, css=CSS)


if __name__ == "__main__":
    main()

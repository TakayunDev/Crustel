# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import os
from queue import Empty, Queue
import re
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from crustel.core.config_manager import DEFAULT_TAG_MODEL, IMAGE_EXTS, LauncherSettings, cpu_slots, model_repository
from crustel.core.i18n_manager import t

_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_PROCESS_GROUP_FLAGS = (
    subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
)
_ACTIVE_PROCESSES: set[subprocess.Popen] = set()
_PROCESS_LOCK = threading.Lock()
_SHUTTING_DOWN = False


def _register_process(proc: subprocess.Popen) -> None:
    """Track a child process, stopping it immediately if shutdown has started."""
    with _PROCESS_LOCK:
        should_stop = _SHUTTING_DOWN
        if not should_stop:
            _ACTIVE_PROCESSES.add(proc)
    if should_stop:
        _terminate_process_tree(proc)


def _unregister_process(proc: subprocess.Popen) -> None:
    """Remove a completed child process from the active process set."""
    with _PROCESS_LOCK:
        _ACTIVE_PROCESSES.discard(proc)


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Stop a child process and any subprocesses it started."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=_CREATE_NO_WINDOW,
                check=False,
            )
            if proc.poll() is None:
                proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        try:
            proc.kill()
        except OSError:
            pass


def stop_child_processes() -> None:
    """Stop all active child process trees during application shutdown."""
    global _SHUTTING_DOWN
    with _PROCESS_LOCK:
        _SHUTTING_DOWN = True
        processes = list(_ACTIVE_PROCESSES)
    for proc in processes:
        _terminate_process_tree(proc)


def _get_worker_command(worker_module: str, *args: str) -> list[str]:
    """Build a command for the bundled executable or source-tree worker."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker", worker_module, *args]
    launcher = Path(__file__).resolve().parents[2] / "crustel_launcher_gui.py"
    return [sys.executable, str(launcher), "--worker", worker_module, *args]


def scan_images_and_groups(
    root_dir: Path | tuple[Path, ...],
) -> tuple[list[Path], dict[Path, str], list[tuple[str, list[Path]]]]:
    """Describe the purpose of this function."""
    if isinstance(root_dir, tuple):
        if len(root_dir) == 1:
            return scan_images_and_groups(root_dir[0])
        labels = {}
        combined = []
        for index, root in enumerate(root_dir, 1):
            _, _, groups = scan_images_and_groups(root)
            for folder, paths in groups:
                unique = [path for path in paths if path not in labels]
                if unique:
                    title = f"{index}. {root.name or root.anchor}"
                    if folder != ".":
                        title += "/" + folder
                    labels.update(dict.fromkeys(unique, title))
                    combined.append((title, unique))
        return sorted(labels), labels, combined

    files: list[Path] = []
    for directory, _, names in os.walk(root_dir):
        base = Path(directory)
        files.extend(
            base / name
            for name in names
            if os.path.splitext(name)[1].lower() in IMAGE_EXTS
        )
    files.sort()
    rel_folders: dict[Path, str] = {}
    grouped: dict[str, list[Path]] = {}
    for p in files:
        try:
            rel_str = p.relative_to(root_dir).as_posix()
        except ValueError:
            rel_str = p.name
        folder_label = rel_str.rpartition("/")[0] or "."
        rel_folders[p] = folder_label
        grouped.setdefault(folder_label, []).append(p)

    sorted_dirs = sorted(grouped.keys(), key=lambda s: s.lower())
    groups = [(d, grouped[d]) for d in sorted_dirs]
    return files, rel_folders, groups


def remaining_seconds_from_line(line: str) -> int | None:
    """Read tqdm and similarity progress. Zero clears an unknown or finished ETA."""
    match = re.search(r"%\s*\|.*\[\d+(?::\d{2}){1,2}<([^,\]]+)", line)
    if not match:
        match = re.search(r"%\s*\([\d,]+/[\d,]+\)\s*\|[^|]+\|.*?([\d:?-]+)\s*$", line)
    if not match:
        return None
    duration = match[1].strip()
    if not re.fullmatch(r"(?:\d+:)?\d{2}:[0-5]\d", duration):
        return 0
    seconds = 0
    for part in duration.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def estimate_progress_from_line(
    line: str, step_count: int, current_progress: float
) -> float:
    """Describe the purpose of this function."""
    pct_match = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", line)
    if pct_match:
        return min(99.0, max(0.0, float(pct_match.group(1))))

    frac_match = re.search(r"\b(\d+)\s*/\s*(\d+)\b", line)
    if frac_match:
        cur = int(frac_match.group(1))
        total = int(frac_match.group(2))
        if total > 0:
            return min(99.0, max(0.0, (cur / total) * 100.0))

    low = line.lower()
    if any(k in low for k in ("loading", "load", "モデル", "タグ", "download", "hub")):
        return max(current_progress, 5.0)
    if any(k in low for k in ("done", "complete", "finished", "完了")):
        return 100.0

    # 進捗表記がない行では無理に jump させず、現在値を維持する
    return current_progress 


def _build_child_env(settings: LauncherSettings | None = None, live=None) -> dict[str, str]:
    """Apply limits only to the analysis subprocess, before torch is imported."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if live is not None:
        env["CRUSTEL_LIVE_TAGS"] = str(live.folder)
    if settings is not None:
        limits = settings.normalized()
        env["CRUSTEL_LANG"] = limits.lang
        env["CRUSTEL_TAG_MODEL"] = limits.tag_model
        env["CRUSTEL_FACE_MODEL"] = limits.face_encoder
        env["CRUSTEL_FACE_DETECTOR"] = limits.face_detector
        slots = cpu_slots(limits.cpu_percent) if limits.cpu_percent < 100 else 0
        env["CRUSTEL_CPU_LIMIT"] = str(slots)
        env["CRUSTEL_GPU_LIMIT"] = str(limits.gpu_limit)
        if slots:
            for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
                env[key] = str(slots)
        if not limits.gpu_limit:
            env["CUDA_VISIBLE_DEVICES"] = "-1"
    return env


def _drain_stream_lines(
    stream,
    on_line_callback: Callable[[str], None],
    collected: list[str],
) -> None:
    """Describe the purpose of this function."""
    if stream is None:
        return
    try:
        for raw_line in stream:
            s = raw_line.replace("\r", "").strip()
            if not s:
                continue
            collected.append(s)
            on_line_callback(s)
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _wait_for_worker(proc: subprocess.Popen, cancel_event: threading.Event | None) -> int | None:
    while cancel_event is not None and proc.poll() is None:
        if cancel_event.wait(0.1) and proc.poll() is None:
            _terminate_process_tree(proc)
            proc.wait(timeout=5)
            return None
    return proc.wait()


class SimilaritySession:
    """One serialized stream of searches for a picker, with an idle worker between requests."""

    def __init__(self, *, worker_module="find_similar_images"):
        self.worker_module = worker_module
        self.proc = None
        self.key = None
        self.lock = threading.Lock()

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                _terminate_process_tree(proc)
            proc.wait(timeout=5)
        finally:
            _unregister_process(proc)
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass

    @staticmethod
    def _read(stream, lines):
        try:
            with stream:
                for line in stream:
                    if line.strip():
                        lines.put(line.strip())
        finally:
            lines.put(None)

    def _start(self, db, env):
        cmd = _get_worker_command(self.worker_module, "--serve", "--db", str(db))
        if self.worker_module == "find_similar_images":
            cmd.extend(["--vis-db", str(db.with_name("visual_features.npz"))])
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
            creationflags=_CREATE_NO_WINDOW | _PROCESS_GROUP_FLAGS,
            start_new_session=sys.platform != "win32",
        )
        _register_process(self.proc)
        self.lines = Queue()
        threading.Thread(target=self._read, args=(self.proc.stdout, self.lines), daemon=True).start()

    def request(self, db, env, args, report, cancel):
        runtime = None
        if getattr(sys, "frozen", False):
            from crustel.core.runtime import MANIFEST, Runtimes
            if MANIFEST.exists():
                runtime = Runtimes().selected()
        key = (db, runtime, tuple((k, v) for k, v in env.items() if k.startswith("CRUSTEL_")))
        with self.lock:
            if self.proc is None or self.proc.poll() is not None or key != self.key:
                self._close()
                self._start(db, env)
                self.key = key
            try:
                self.proc.stdin.write(json.dumps(args) + "\n")
                self.proc.stdin.flush()
                while True:
                    if cancel is not None and cancel.is_set():
                        self._close()
                        return False
                    try:
                        line = self.lines.get(timeout=0.05)
                    except Empty:
                        continue
                    if line is None:
                        raise RuntimeError(f"Search worker exited ({self.proc.wait()})")
                    if line == "CRUSTEL_SEARCH_DONE":
                        return True
                    report(line)
            except Exception:
                self._close()
                raise


def run_tutorial_samples(settings, kind, paths, cancel):
    worker = SimilaritySession(worker_module="tutorial")
    result = {}

    def receive(line):
        if line.startswith("CRUSTEL_PREVIEW "):
            result.update((Path(path), value) for path, value in json.loads(line.split(" ", 1)[1]).items())

    try:
        env = _build_child_env(settings)
        env.pop("CRUSTEL_LIVE_TAGS", None)
        if not cancel.is_set():
            worker.request(Path(settings.db_path()), env, {"kind": kind, "paths": list(map(str, paths))},
                           receive, cancel)
        return result
    finally:
        worker.close()


def run_face_groups(settings, report, cancel, *, rebuild=False):
    worker = SimilaritySession(worker_module="face_groups")
    try:
        return worker.request(Path(settings.db_path()), _build_child_env(settings),
                              {"faces": list(map(str, settings.image_roots)), "rebuild": rebuild}, report, cancel)
    finally:
        worker.close()


def run_similar_search_process(
    query: str,
    db_path: str,
    alpha: str,
    top: str,
    root_img_dir: Path,
    on_line: Callable[[str, int, int], None],
    *,
    settings: LauncherSettings | None = None,
    live=None,
    session: SimilaritySession | None = None,
    preset: str = "balanced",
    cancel_event: threading.Event | None = None,
) -> tuple[list[tuple[str, Path]], int, str] | None:
    """Return ranked matches and diagnostics, or None if cancelled."""
    if cancel_event is not None and cancel_event.is_set():
        return None
    name_index: dict[str, Path] | None = None

    def resolve_candidate(raw_path: str) -> Path:
        """Describe the purpose of this function."""
        nonlocal name_index
        cleaned = raw_path.strip().strip('"').strip("'").strip()
        p = Path(cleaned)
        if p.exists() or (p.is_absolute() and settings and settings.extra_img_dirs):
            return p
        alt = root_img_dir / cleaned
        if alt.exists():
            return alt
        if name_index is None and root_img_dir.exists():
            name_index = {
                fp.name.lower(): fp
                for fp in root_img_dir.rglob("*")
                if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS
            }
        if name_index:
            matched = name_index.get(p.name.lower())
            if matched is not None:
                return matched
        return p

    parsed: list[tuple[str, Path]] = []
    step = 0

    def report(line):
        nonlocal step
        step += 1
        match = re.match(r"^\d+\.\s+\[[^\]]+\]:?\s+(.+)$", line)
        if match and Path(match[1]).suffix.lower() in IMAGE_EXTS:
            parsed.append((line, resolve_candidate(match[1])))
        on_line(line, step, len(parsed))

    worker = session or SimilaritySession()
    try:
        if not worker.request(Path(db_path), _build_child_env(settings, live),
                              [query, float(alpha), int(top), preset], report, cancel_event):
            return None
        return parsed, 0, ""
    finally:
        if session is None:
            worker.close()


def redownload_tag_model(repo_id: str, cache_dir: Path) -> None:
    """Refresh the files used by timm and the WD tag reader."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import RemoteEntryNotFoundError
    repo_id = model_repository(repo_id)

    def download(filename):
        hf_hub_download(repo_id=repo_id, filename=filename,
                        cache_dir=cache_dir, force_download=True)

    download("config.json")
    download("selected_tags.csv")
    try:
        download("model.safetensors")
    except RemoteEntryNotFoundError:
        download("pytorch_model.bin")


def run_classify_process(
    img_dir: Path,
    db_path: str,
    dry_run: bool,
    on_line: Callable[[str, int], None],
    tag_model: str = DEFAULT_TAG_MODEL,
    *,
    no_cache: bool = False,
    cancel_event: threading.Event | None = None,
    settings: LauncherSettings | None = None,
    live=None,
) -> tuple[int, str, str] | None:
    """Return None when this classification was cancelled."""
    if cancel_event is not None and cancel_event.is_set():
        return None
    cmd = _get_worker_command(
        "cluster_2tier",
        "--input",
        str(img_dir),
        "--db",
        db_path,
        "--tag-model",
        tag_model,
    )
    if settings:
        for folder in settings.extra_img_dirs:
            cmd.extend(["--extra-input", folder])
    if dry_run:
        cmd.append("--dry-run")
    if no_cache:
        cmd.append("--no-cache")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=_build_child_env(settings, live),
        creationflags=_CREATE_NO_WINDOW | _PROCESS_GROUP_FLAGS,
        start_new_session=sys.platform != "win32",
    )
    _register_process(proc)

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    step_count = 0
    stage_rank = 0
    lock = threading.Lock()

    stages = (
        (t("worker.device"), t("worker.load"), t("worker.changes")),
        (t("worker.model"), "download"),
        (t("worker.extract"),),
        (t("worker.classify"),),
        (t("worker.save"), t("worker.saved")),
    )

    def get_classify_stage(line: str) -> int | None:
        low = line.lower()
        return next((i for i, markers in enumerate(stages, 1)
                     if any(marker.lower() in low for marker in markers)), None)

    def emit_line(s: str) -> None:
        """Describe the purpose of this function."""
        nonlocal step_count, stage_rank
        with lock:
            detected_stage = get_classify_stage(s)
            if detected_stage is not None and detected_stage > stage_rank:
                stage_rank = detected_stage
                step_count = stage_rank
            cur_step = step_count
        on_line(s, cur_step)

    t_out = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stdout, emit_line, stdout_lines),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stderr, emit_line, stderr_lines),
        daemon=True,
    )
    t_out.start()
    t_err.start()

    try:
        returncode = _wait_for_worker(proc, cancel_event)
        if returncode is None:
            return None
    finally:
        _unregister_process(proc)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    return returncode, "\n".join(stdout_lines), "\n".join(stderr_lines)

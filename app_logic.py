from __future__ import annotations

import os
import re
import signal
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from config_manager import CLASSIFY_SCRIPT, IMAGE_EXTS, SIMILAR_SCRIPT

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


def _get_python_executable() -> str:
    """Describe the purpose of this function."""
    if not getattr(sys, "frozen", False):
        return sys.executable

    exe_path = Path(sys.executable).resolve()
    candidates: list[Path] = []

    pyenv_root = os.environ.get("PYENV_ROOT") or os.environ.get("PYENV")
    if pyenv_root:
        versions_dir = Path(pyenv_root) / "pyenv-win" / "versions"
        if not versions_dir.exists():
            versions_dir = Path(pyenv_root) / "versions"
        if versions_dir.exists():
            for v_dir in sorted(versions_dir.iterdir(), reverse=True):
                p_exe = v_dir / "python.exe"
                if p_exe.exists():
                    candidates.append(p_exe)

    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        default_pyenv = Path(user_profile) / ".pyenv" / "pyenv-win" / "versions"
        if default_pyenv.exists():
            for v_dir in sorted(default_pyenv.iterdir(), reverse=True):
                p_exe = v_dir / "python.exe"
                if p_exe.exists():
                    candidates.append(p_exe)

    for cmd_name in ("python.exe", "python3.exe", "python"):
        found = shutil.which(cmd_name)
        if found:
            fp = Path(found).resolve()
            if fp != exe_path:
                candidates.append(fp)

    for cand in candidates:
        if cand.exists() and cand.resolve() != exe_path:
            return str(cand)

    return sys.executable


def get_tile_colors(theme_mode: str) -> dict[str, object]:
    """Describe the purpose of this function."""
    if theme_mode == "light":
        return {
            "pad_rgb": (226, 232, 240),
            "tile_bg": "#ffffff",
            "tile_sel_bg": "#e0ecff",
            "tile_border": "#cbd5e1",
            "tile_sel_border": "#2563eb",
            "folder_sel_bg": "#fef3c7",
            "folder_sel_border": "#d97706",
            "text_main": "#1e293b",
            "text_sel": "#0f172a",
            "text_sub": "#475569",
            "text_hint": "#64748b",
            "badge_fg": "#b45309",
        }
    return {
        "pad_rgb": (36, 36, 36),
        "tile_bg": "#1e1e1e",
        "tile_sel_bg": "#252525",
        "tile_border": "#2c2c2c",
        "tile_sel_border": "#4ea8ff",
        "folder_sel_bg": "#2b261b",
        "folder_sel_border": "#f59f00",
        "text_main": "#dddddd",
        "text_sel": "#ffffff",
        "text_sub": "#9aa5b1",
        "text_hint": "#777777",
        "badge_fg": "#ffe066",
    }


def make_thumbnail_pil(path: Path, size: int, pad_rgb: tuple[int, int, int]) -> Image.Image:
    """Describe the purpose of this function."""
    try:
        with Image.open(path) as img:
            if img.format == "JPEG":
                img.draft("RGB", (size * 2, size * 2))
            img.thumbnail(
                (size, size),
                Image.Resampling.BILINEAR,
                reducing_gap=3.0,
            )
            rgb = img.convert("RGB")

            tile = Image.new("RGB", (size, size), pad_rgb)
            ox = (size - rgb.width) // 2
            oy = (size - rgb.height) // 2
            tile.paste(rgb, (ox, oy))
            return tile
    except Exception as e:
        err_img = Image.new("RGB", (size, size), (60, 25, 25))
        draw = ImageDraw.Draw(err_img)
        reason = "Missing" if isinstance(e, FileNotFoundError) else "Load Error"
        draw.text((12, size // 2 - 12), reason, fill=(245, 190, 190))
        draw.text((8, size // 2 + 4), str(e)[:20], fill=(210, 160, 160))
        return err_img


def scan_images_and_groups(
    root_dir: Path,
) -> tuple[list[Path], dict[Path, str], list[tuple[str, list[Path]]]]:
    """Describe the purpose of this function."""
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
        folder_label = "(ルート直下)" if "/" not in rel_str else rel_str.rsplit("/", 1)[0]
        rel_folders[p] = folder_label
        grouped.setdefault(folder_label, []).append(p)

    sorted_dirs = sorted(grouped.keys(), key=lambda s: s.lower())
    groups = [(d, grouped[d]) for d in sorted_dirs]
    return files, rel_folders, groups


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


def _build_child_env() -> dict[str, str]:
    """Describe the purpose of this function."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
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


def run_similar_search_process(
    query: str,
    db_path: str,
    alpha: str,
    top: str,
    root_img_dir: Path,
    on_line: Callable[[str, int, int], None],
) -> tuple[list[tuple[str, Path]], int, str]:
    """Describe the purpose of this function."""
    cmd = [
        _get_python_executable(),
        str(SIMILAR_SCRIPT),
        query,
        "--db",
        db_path,
        "--alpha",
        alpha,
        "--top",
        top,
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=_build_child_env(),
        creationflags=_CREATE_NO_WINDOW | _PROCESS_GROUP_FLAGS,
        start_new_session=sys.platform != "win32",
    )
    _register_process(proc)

    name_index: dict[str, Path] | None = None

    def resolve_candidate(raw_path: str) -> Path:
        """Describe the purpose of this function."""
        nonlocal name_index
        cleaned = raw_path.strip().strip('"').strip("'").strip()
        p = Path(cleaned)
        if p.exists():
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
    stderr_lines: list[str] = []
    step_count = 0
    lock = threading.Lock()

    def handle_stdout_line(s: str) -> None:
        """Describe the purpose of this function."""
        nonlocal step_count
        with lock:
            step_count += 1
            cur_step = step_count
            cur_parsed_count = len(parsed)

        lower = s.lower()
        if any(ext in lower for ext in (".png", ".jpg", ".jpeg", ".webp")):
            raw_path = s.split("]: ", 1)[1].strip() if "]: " in s else s
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                pos = raw_path.lower().find(ext)
                if pos != -1:
                    candidate = raw_path[: pos + len(ext)]
                    resolved = resolve_candidate(candidate)
                    with lock:
                        parsed.append((s, resolved))
                        cur_parsed_count = len(parsed)
                    break

        on_line(s, cur_step, cur_parsed_count)

    def handle_stderr_line(s: str) -> None:
        """Describe the purpose of this function."""
        nonlocal step_count
        with lock:
            step_count += 1
            cur_step = step_count
            cur_parsed_count = len(parsed)
        on_line(s, cur_step, cur_parsed_count)

    t_out = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stdout, handle_stdout_line, []),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stderr, handle_stderr_line, stderr_lines),
        daemon=True,
    )
    t_out.start()
    t_err.start()

    try:
        returncode = proc.wait()
    finally:
        _unregister_process(proc)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    return parsed, returncode, "\n".join(stderr_lines)


def run_classify_process(
    img_dir: Path,
    db_path: str,
    dry_run: bool,
    on_line: Callable[[str, int], None],
) -> tuple[int, str, str]:
    """Describe the purpose of this function."""
    cmd = [
        _get_python_executable(),
        str(CLASSIFY_SCRIPT),
        "--input",
        str(img_dir),
        "--db",
        db_path,
    ]
    if dry_run:
        cmd.append("--dry-run")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=_build_child_env(),
        creationflags=_CREATE_NO_WINDOW | _PROCESS_GROUP_FLAGS,
        start_new_session=sys.platform != "win32",
    )
    _register_process(proc)

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    step_count = 0
    stage_rank = 0
    lock = threading.Lock()

    def get_classify_stage(line: str) -> int | None:
        """Map classifier output to its major processing stage."""
        low = line.lower()
        if any(
            marker in low
            for marker in ("使用デバイス", "dbから読み込み中", "差分検知")
        ):
            return 1
        if any(
            marker in low
            for marker in ("モデルとタグ一覧をロード中", "loading model", "download")
        ):
            return 2
        if any(
            marker in low
            for marker in ("タグ特徴抽出", "feature extraction")
        ):
            return 3
        if any(
            marker in low
            for marker in ("階層振り分け", "categorizing")
        ):
            return 4
        if any(
            marker in low
            for marker in (
                "特徴量dbを保存中",
                "dbへ階層分類結果を保存",
                "saving feature database",
            )
        ):
            return 5
        return None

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
        returncode = proc.wait()
    finally:
        _unregister_process(proc)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    return returncode, "\n".join(stdout_lines), "\n".join(stderr_lines)


def collect_two_tier_tree(
    out_dir: Path,
) -> list[tuple[Path, int, list[tuple[Path, int]]]]:
    """Describe the purpose of this function."""
    if not out_dir.exists():
        return []
    result: list[tuple[Path, int, list[tuple[Path, int]]]] = []
    top_dirs = sorted(
        [p for p in out_dir.iterdir() if p.is_dir()],
        key=lambda p: p.name.lower(),
    )
    for top in top_dirs:
        sub_dirs = sorted(
            [p for p in top.iterdir() if p.is_dir()],
            key=lambda p: p.name.lower(),
        )
        top_count = sum(
            1
            for fp in top.rglob("*")
            if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS
        )
        sub_items: list[tuple[Path, int]] = []
        for sub in sub_dirs:
            sub_count = sum(
                1
                for fp in sub.rglob("*")
                if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS
            )
            sub_items.append((sub, sub_count))
        result.append((top, top_count, sub_items))
    return result

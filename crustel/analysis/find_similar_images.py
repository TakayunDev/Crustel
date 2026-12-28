# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from queue import Queue
from tempfile import NamedTemporaryFile
import shutil
import threading
import time
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image
from crustel.analysis import resource_limits as limits
from crustel.core.config_manager import DEFAULT_DB_PATH
from crustel.core.live_tags import snapshot
from crustel.core.library_cache import is_local_file
from crustel.core.i18n_manager import t

if TYPE_CHECKING:
    import torch

VISUAL_CACHE_FILE = DEFAULT_DB_PATH.with_name("visual_features.npz")
IO_WORKERS = min(32, (os.cpu_count() or 4) * 2)
VISUAL_DIM = 536  # 24 (color) + 256 (layout) + 256 (edge)


def l2_normalize_np(mat: np.ndarray) -> np.ndarray:
    """Describe the purpose of this function."""
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return mat / norms


def format_seconds(sec: float) -> str:
    """Describe the purpose of this function."""
    sec_int = max(0, int(sec))
    m, s = divmod(sec_int, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def print_progress(done: int, total: int, start_time: float, bar_width: int = 24) -> None:
    """Describe the purpose of this function."""
    if total <= 0:
        return
    ratio = min(1.0, done / total)
    filled = int(bar_width * ratio)
    if filled >= bar_width:
        bar = "=" * bar_width
    else:
        bar = "=" * filled + ">" + "-" * (bar_width - filled - 1)

    elapsed = time.perf_counter() - start_time
    eta_str = "--:--"
    if 0 < done < total:
        eta_str = format_seconds(elapsed * (total - done) / done)
    elif done >= total:
        eta_str = "00:00"

    msg = (
        f"\r{t('worker.features')}: [{bar}] {ratio * 100:5.1f}% "
        f"({done:,}/{total:,}) | {t('worker.elapsed')} {format_seconds(elapsed)} | {t('worker.remaining')} {eta_str}"
    )
    print(msg, end="", flush=True)
    if done >= total:
        print()


def load_tag_db(cache_path: Path) -> tuple[list[Path], np.ndarray]:
    """Describe the purpose of this function."""
    live = os.environ.get("CRUSTEL_LIVE_TAGS")
    if live:
        partial = snapshot(cache_path, live)
        if partial:
            files, rows = partial
            return files, l2_normalize_np(rows.astype(np.float32))
    if not cache_path.exists():
        raise FileNotFoundError(t("picker.db_missing", path=cache_path))

    with np.load(cache_path, allow_pickle=False) as data:
        files = [Path(s) for s in data["files"].tolist()]
        feats = data["X"].astype(np.float32)
    return files, l2_normalize_np(feats)


def _read_resized_rgb(args: tuple[int, str]) -> tuple[int, np.ndarray | None]:
    """Describe the purpose of this function."""
    idx, path_str = args
    try:
        with Image.open(path_str) as img:
            if img.format == "JPEG":
                img.draft("RGB", (128, 128))
            small_rgb = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
            return idx, np.asarray(small_rgb, dtype=np.uint8)
    except Exception:
        return idx, None


def _extract_batch_gpu(
    batch_imgs: list[np.ndarray], device: torch.device
) -> torch.Tensor:
    """Describe the purpose of this function."""
    import torch

    x = torch.from_numpy(np.stack(batch_imgs, axis=0)).to(
        device=device, dtype=torch.float32
    )  # (B, 64, 64, 3)
    b = x.shape[0]

    # 1. 色ヒストグラム（各チャンネル8ビン -> (B, 24)）
    bins = torch.linspace(0.0, 256.0, steps=9, device=device)
    hist_list = []
    for c in range(3):
        ch = x[:, :, :, c].reshape(b, -1)
        low = bins[:-1].view(1, 1, 8)
        high = bins[1:].view(1, 1, 8)
        val = ch.unsqueeze(-1)
        mask = (val >= low) & (val < high) if c < 2 else (val >= low) & (val <= high)
        h = mask.sum(dim=1).to(torch.float32)
        h = h / (torch.linalg.norm(h, dim=1, keepdim=True) + 1e-8)
        hist_list.append(h)
    color_vec = torch.cat(hist_list, dim=1)  # (B, 24)

    # 2. 構図・明暗（64x64 -> 16x16 グレースケール -> (B, 256)）
    gray = 0.299 * x[:, :, :, 0] + 0.587 * x[:, :, :, 1] + 0.114 * x[:, :, :, 2]
    gray_16 = (
        torch.nn.functional.avg_pool2d(gray.unsqueeze(1), kernel_size=4, stride=4)
        .squeeze(1)
        .reshape(b, -1)
        / 255.0
    )
    layout_vec = gray_16 / (torch.linalg.norm(gray_16, dim=1, keepdim=True) + 1e-8)

    # 3. 輪郭・エッジ勾配（64x64 グレースケール -> 16x16 プーリング -> (B, 256)）
    gx = torch.abs(gray[:, :, 1:] - gray[:, :, :-1])
    gx = torch.nn.functional.pad(gx, (0, 1, 0, 0))
    gy = torch.abs(gray[:, 1:, :] - gray[:, :-1, :])
    gy = torch.nn.functional.pad(gy, (0, 0, 0, 1))
    edge_mag = torch.hypot(gx, gy)
    edge_16 = (
        torch.nn.functional.avg_pool2d(edge_mag.unsqueeze(1), kernel_size=4, stride=4)
        .squeeze(1)
        .reshape(b, -1)
    )
    edge_vec = edge_16 / (torch.linalg.norm(edge_16, dim=1, keepdim=True) + 1e-8)

    return torch.cat(
        [color_vec * 0.45, layout_vec * 0.30, edge_vec * 0.25], dim=1
    )  # (B, 536)


def load_or_build_visual_db(
    files: list[Path],
    visual_cache_path: Path,
    device: torch.device | None,
    batch_size: int = 512,
    rebuild: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Describe the purpose of this function."""
    n = len(files)
    cached_map: dict[str, np.ndarray] = {}

    if visual_cache_path.exists():
        try:
            with np.load(visual_cache_path, allow_pickle=False) as vdata:
                c_files = vdata["files"].tolist()
                c_feats = vdata["V"].astype(np.float32)
            if not rebuild and c_feats.shape == (n, VISUAL_DIM) and c_files == list(map(str, files)):
                norms = np.linalg.norm(c_feats, axis=1, keepdims=True)
                if np.all(norms > 0):
                    c_feats /= norms
                    return c_feats, np.ones(n, dtype=bool)
            for s, vec in zip(c_files, c_feats):
                cached_map[str(s)] = vec
        except Exception:
            cached_map = {}

    vis_matrix = np.zeros((n, VISUAL_DIM), dtype=np.float32)
    valid_mask = np.zeros(n, dtype=bool)
    missing_tasks: list[tuple[int, str]] = []

    for i, p in enumerate(files):
        vec = cached_map.get(str(p))
        valid = vec is not None and vec.shape[0] == VISUAL_DIM and np.linalg.norm(vec) > 0
        if (rebuild or not valid) and is_local_file(p):
            missing_tasks.append((i, str(p)))
        elif valid:
            vis_matrix[i] = vec
            valid_mask[i] = True

    if missing_tasks:
        import torch

        if device is None:
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            batch_size = limits.batch_size(batch_size, device)
        print(f"{t('worker.device')}: {device}")
        total_missing = len(missing_tasks)
        start_time = time.perf_counter()
        print_progress(0, total_missing, start_time)

        prefetch_queue: Queue[tuple[list[int], list[np.ndarray], int] | None] = Queue(
            maxsize=4
        )

        def producer() -> None:
            """Describe the purpose of this function."""
            batch_indices: list[int] = []
            batch_imgs: list[np.ndarray] = []
            read_in_batch = 0

            with ThreadPoolExecutor(max_workers=limits.worker_count(IO_WORKERS)) as ex:
                for idx, arr in ex.map(_read_resized_rgb, missing_tasks, buffersize=IO_WORKERS):
                    read_in_batch += 1
                    if arr is not None:
                        batch_indices.append(idx)
                        batch_imgs.append(arr)

                    if len(batch_imgs) >= batch_size:
                        prefetch_queue.put(
                            (batch_indices.copy(), batch_imgs.copy(), read_in_batch)
                        )
                        batch_indices.clear()
                        batch_imgs.clear()
                        read_in_batch = 0

            if batch_imgs or read_in_batch > 0:
                prefetch_queue.put((batch_indices, batch_imgs, read_in_batch))
            prefetch_queue.put(None)

        prod_thread = threading.Thread(target=producer, daemon=True)
        prod_thread.start()

        done_count = 0
        while True:
            item = prefetch_queue.get()
            if item is None:
                break
            b_indices, b_imgs, consumed_count = item
            if b_imgs:
                with torch.inference_mode(), limits.gpu_budget(device):
                    feats_gpu = _extract_batch_gpu(b_imgs, device).cpu().numpy()
                for b_i, f_vec in zip(b_indices, feats_gpu):
                    vis_matrix[b_i] = f_vec
                    valid_mask[b_i] = True

            done_count += consumed_count
            print_progress(min(done_count, total_missing), total_missing, start_time)

        prod_thread.join()

        visual_cache_path.parent.mkdir(parents=True, exist_ok=True)
        # A cancelled search must not leave a partially overwritten archive.
        tmp = NamedTemporaryFile(dir=visual_cache_path.parent, delete=False)
        try:
            with tmp:
                np.savez(tmp, files=np.array([str(p) for p in files]), V=vis_matrix.astype(np.float16))
            Path(tmp.name).replace(visual_cache_path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        print(f"{t('worker.saved')}: {visual_cache_path}")

    norm_vis = l2_normalize_np(vis_matrix)
    return norm_vis, valid_mask


def find_query_indices(query: str, files: list[Path]) -> list[int]:
    """Describe the purpose of this function."""
    q = query.strip()
    if not q:
        return []

    q_path = Path(q)
    q_lower = q.lower()
    q_name_lower = q_path.name.lower()

    exact_full = [i for i, p in enumerate(files) if str(p).lower() == q_lower]
    if exact_full:
        return exact_full

    exact_name = [i for i, p in enumerate(files) if p.name.lower() == q_name_lower]
    if exact_name:
        return exact_name

    q_stem_lower = q_path.stem.lower()
    exact_stem = [i for i, p in enumerate(files) if p.stem.lower() == q_stem_lower]
    if exact_stem:
        return exact_stem

    return [
        i
        for i, p in enumerate(files)
        if q_lower in str(p).lower() or q_lower in p.name.lower()
    ]


FOCUS_TAGS = {
    "avatar": set("hair eyes ears horns glasses bangs hairclip twintails ponytail".split()),
    "outfit": set("dress uniform shirt skirt jacket coat swimsuit bikini kimono yukata hoodie "
                  "pants shorts gloves boots shoes socks hat ribbon tie armor stockings outfit "
                  "costume sweater bow apron sleeves pantsu thighhighs bodysuit".split()),
    "mood": set("sky night sunset sunrise dawn dusk light lighting sunlight moon dark shadow "
                "clouds rain snow fog fireworks beach ocean water forest flowers winter summer "
                "spring autumn indoors outdoors neon gradient monochrome stars city".split()),
}


def focused_scores(matrix, query, base, columns):
    """Boost selected dimensions in both unit vectors without copying the entire index."""
    subset = matrix[:, columns]
    focus = subset[query]
    if not focus.any():
        return base
    norms = np.sqrt(1 + 12 * np.einsum("ij,ij->i", subset, subset))
    return (base + 12 * (subset @ focus)) / (norms * norms[query])


def search_hybrid(
    query_idx: int,
    norm_tag_feats: np.ndarray,
    norm_vis_feats: np.ndarray | None,
    vis_valid_mask: np.ndarray | None,
    files: list[Path],
    alpha: float = 0.65,
    top_k: int = 20,
    min_sim: float = 0.0,
    check_files: bool = False,
    preset="balanced",
    tag_columns=(),
) -> list[tuple[float, float, float, Path]]:
    """Describe the purpose of this function."""
    # The normalized matrices already reside in host memory. A single query
    # only needs matrix-vector products, not a model or a GPU transfer.
    tag_sims = norm_tag_feats @ norm_tag_feats[query_idx]
    if tag_columns:
        tag_sims = focused_scores(norm_tag_feats, query_idx, tag_sims, tag_columns)
    if (norm_vis_feats is not None and vis_valid_mask is not None
            and vis_valid_mask[query_idx] and alpha < 1.0):
        if preset == "avatar":
            vis_sims = norm_vis_feats.similarities(query_idx)
        else:
            vis_sims = norm_vis_feats @ norm_vis_feats[query_idx]
        if preset in ("color", "composition"):
            # The visual archive stores RGB histograms, luminance layout, then edges.
            columns = slice(0, 24) if preset == "color" else slice(24, VISUAL_DIM)
            vis_sims = focused_scores(norm_vis_feats, query_idx, vis_sims, columns)
        combined = np.where(vis_valid_mask, alpha * tag_sims + (1.0 - alpha) * vis_sims, tag_sims)
        if preset == "avatar":
            combined[~vis_valid_mask] = -1.0
    else:
        vis_sims = np.zeros_like(tag_sims)
        combined = tag_sims

    combined[query_idx] = -1.0
    order = np.argsort(-combined)
    results: list[tuple[float, float, float, Path]] = []
    for idx in order:
        total_s = float(combined[idx])
        if total_s < min_sim:
            break
        if check_files and not files[idx].is_file():
            continue
        results.append(
            (total_s, float(tag_sims[idx]), float(vis_sims[idx]), files[idx])
        )
        if len(results) >= top_k:
            break
    return results


def export_results(
    results: list[tuple[float, float, float, Path]], out_dir: Path, query_path: Path
) -> None:
    """Describe the purpose of this function."""
    target_dir = out_dir / f"similar_to_{query_path.stem}"
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    for rank, (total_s, _, _, src) in enumerate(results, start=1):
        dst = target_dir / f"{rank:02d}_{total_s:.4f}_{src.name}"
        if not src.exists():
            continue
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
    print(f"{t('worker.saved')}: {target_dir}")


def run_once(
    query: str,
    files: list[Path],
    norm_tag_feats: np.ndarray,
    norm_vis_feats: np.ndarray | None,
    vis_valid_mask: np.ndarray | None,
    alpha: float,
    top_k: int,
    min_sim: float,
    out_dir: Path | None,
    check_files: bool = False,
    preset="balanced",
    tag_columns=(),
    matched=None,
) -> None:
    """Use pre-resolved matches when the worker has already checked the query."""
    if matched is None:
        matched = find_query_indices(query, files)
    if check_files:
        matched = [i for i in matched if files[i].is_file()]
    if not matched:
        print(f"{t('common.no_result')} {query}")
        return

    if len(matched) > 1:
        print(f"{t('worker.first')} ({len(matched)}): {query}")
        for idx in matched[:5]:
            print(f"  - {files[idx]}")

    q_idx = matched[0]
    q_path = files[q_idx]
    if preset == "avatar" and alpha < 1 and not vis_valid_mask[q_idx]:
        print(t("worker.avatar_fallback"))
    print(f"\n{t('picker.query_label')} {q_path}")
    print(f"{t('worker.weights')}: {t('viewer.tags')} {alpha:.2f} / {t('worker.visual')} {1.0 - alpha:.2f} | {t('picker.top_label')} {top_k}")

    results = search_hybrid(
        q_idx,
        norm_tag_feats,
        norm_vis_feats,
        vis_valid_mask,
        files,
        alpha=alpha,
        top_k=top_k,
        min_sim=min_sim,
        check_files=check_files,
        preset=preset,
        tag_columns=tag_columns,
    )
    if not results:
        print(t("common.no_result"))
        return

    for rank, (total_s, t_s, v_s, path) in enumerate(results, start=1):
        print(
            f"  {rank:2d}. [{total_s:.4f} | {t('viewer.tags')} {t_s:.4f} | {t('worker.visual')} {v_s:.4f}] {path}"
        )

    if out_dir is not None:
        export_results(results, out_dir, q_path)


def _stamp(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


class SearchIndex:
    """Keep normalized features for one database and invalidate changed inputs."""

    def __init__(self, db, visual_db):
        self.db = db
        self.visual_db = visual_db
        self.version = None
        self.visual_version = None
        self.tags = self.visual = self.mask = None

    def search(self, query, alpha, top, preset="balanced"):
        live = os.environ.get("CRUSTEL_LIVE_TAGS")
        batches = tuple(sorted(Path(live).glob("*.npz"))) if live else ()
        version = (_stamp(self.db), batches)
        if version != self.version:
            self.tags = self.visual = self.mask = None
            self.files, self.tags = load_tag_db(self.db)
            self.focus = {}
            self.avatar = self.avatar_mask = None
            self.version = version
            print(f"{t('worker.cached')}: {len(self.files)} ({self.db})")
        # Avoid computing the whole library's visual features for an unindexed query.
        source = Path(query)
        if source.is_absolute() and source.is_file():
            # Never substitute a namesake from another folder for a new photo.
            matched = [i for i, path in enumerate(self.files) if path == source]
        else:
            matched = [i for i in find_query_indices(query, self.files) if self.files[i].is_file()]
        if not matched:
            print(f"{t('common.no_result')} {query}")
            return
        if preset == "avatar" and alpha < 1:
            from crustel.analysis.avatar_features import load_avatars
            from crustel.core.config_manager import DEFAULT_TAG_MODEL, TAG_MODELS

            model = os.environ.get("CRUSTEL_FACE_MODEL") or os.environ.get("CRUSTEL_TAG_MODEL", DEFAULT_TAG_MODEL)
            cache = self.db.with_name("avatar_features.sqlite3")
            if self.avatar is None or self.avatar_version != _stamp(cache):
                self.avatar, self.avatar_mask = load_avatars(
                    self.files, cache.parent, model if model in TAG_MODELS else DEFAULT_TAG_MODEL)
                self.avatar_version = _stamp(cache)
        elif alpha < 1 and (self.visual is None or self.visual_version != _stamp(self.visual_db)):
            self.visual = self.mask = None
            self.visual, self.mask = load_or_build_visual_db(self.files, self.visual_db, device=None)
            self.visual_version = _stamp(self.visual_db)
        if preset in FOCUS_TAGS and preset not in self.focus:
            with np.load(batches[0] if batches else self.db, allow_pickle=False) as data:
                names = data["tag_names"].tolist() if "tag_names" in data else []
            self.focus[preset] = [i for i, name in enumerate(names)
                                  if not FOCUS_TAGS[preset].isdisjoint(name.split("_"))]
        visual, mask = (self.avatar, self.avatar_mask) if preset == "avatar" else (self.visual, self.mask)
        run_once(query, self.files, self.tags, visual, mask, alpha, top, 0.0, None,
                 check_files=True, preset=preset, tag_columns=self.focus.get(preset, ()), matched=matched)


def serve(db, visual_db):
    index = SearchIndex(db, visual_db)
    for request in sys.stdin:
        args = json.loads(request)
        if isinstance(args, dict) and "faces" in args:
            # A launcher already running from source may still use the old command.
            from crustel.analysis.face_groups import classify_request
            classify_request(db.parent, args)
        else:
            index.search(*args)
        print("CRUSTEL_SEARCH_DONE", flush=True)


def main() -> None:
    """Describe the purpose of this function."""
    parser = argparse.ArgumentParser(
        description="既存タグ特徴DB＋GPU視覚特徴（色・構図・エッジ）で類似画像を検索します。"
    )
    parser.add_argument(
        "query",
        nargs="?",
        default=None,
        help="検索したいファイル名またはパスの一部（省略時は対話モード）",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"タグ特徴量 .npz ファイルのパス（既定: {DEFAULT_DB_PATH}）",
    )
    parser.add_argument(
        "--vis-db",
        type=Path,
        default=VISUAL_CACHE_FILE,
        help=f"視覚特徴量 .npz キャッシュのパス（既定: {VISUAL_CACHE_FILE}）",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=512,
        help="GPUへ送るバッチサイズ（既定: 512）",
    )
    parser.add_argument(
        "--alpha",
        type=float,
        default=0.65,
        help="タグ類似度の重み 0.0〜1.0（既定: 0.65 / 残りは見た目類似度）",
    )
    parser.add_argument(
        "--no-visual",
        action="store_true",
        help="見た目特徴を使わずタグ類似度のみで検索する",
    )
    parser.add_argument(
        "--rebuild-visual",
        action="store_true",
        help="視覚特徴キャッシュを再作成する",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=20,
        help="表示する類似画像数（既定: 20）",
    )
    parser.add_argument(
        "--min-sim",
        type=float,
        default=0.0,
        help="表示する最小総合類似度（既定: 0.0）",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="類似画像を書き出すフォルダパス（指定時のみハードリンク/コピー）",
    )
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve:
        serve(args.db, args.vis_db)
        return

    alpha = max(0.0, min(1.0, args.alpha))

    files, norm_tag_feats = load_tag_db(args.db)
    print(f"{t('worker.cached')}: {len(files)} ({args.db})")

    if args.no_visual or (alpha == 1.0 and not args.rebuild_visual):
        norm_vis_feats, vis_valid_mask = None, None
        alpha = 1.0
    else:
        norm_vis_feats, vis_valid_mask = load_or_build_visual_db(
            files,
            args.vis_db,
            device=None,
            batch_size=max(1, args.batch_size),
            rebuild=args.rebuild_visual,
        )

    # Offline rows stay cached but must not take a place in the top results.
    available = [i for i, path in enumerate(files) if path.is_file()]
    if not available:
        print(t("worker.empty"), flush=True)
        return
    if len(available) != len(files):
        files = [files[i] for i in available]
        norm_tag_feats = norm_tag_feats[available]
        if norm_vis_feats is not None:
            norm_vis_feats = norm_vis_feats[available]
            vis_valid_mask = vis_valid_mask[available]

    if args.query:
        run_once(
            args.query,
            files,
            norm_tag_feats,
            norm_vis_feats,
            vis_valid_mask,
            alpha=alpha,
            top_k=args.top,
            min_sim=args.min_sim,
            out_dir=args.out,
        )
        return

    print("ファイル名またはパスの一部を入力してください（終了するには Enter のみ、または q）:")
    while True:
        try:
            user_input = input("\n検索ファイル名> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n終了します。")
            break

        if not user_input or user_input.lower() in {"q", "quit", "exit"}:
            print("終了します。")
            break

        run_once(
            user_input,
            files,
            norm_tag_feats,
            norm_vis_feats,
            vis_valid_mask,
            alpha=alpha,
            top_k=args.top,
            min_sim=args.min_sim,
            out_dir=args.out,
        )


if __name__ == "__main__":
    main()

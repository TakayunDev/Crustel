# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from queue import Queue
import shutil
import threading
import time
import numpy as np
from PIL import Image
import torch
from crustel.analysis import resource_limits as limits
from crustel.core.live_tags import snapshot
from crustel.core.i18n_manager import t

CACHE_FILE = Path(r"D:\Pictures\vrchat_wd_vit_v3_features.npz")
VISUAL_CACHE_FILE = Path(r"D:\Pictures\vrchat_visual_features.npz")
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


@torch.inference_mode()
def _extract_batch_gpu(
    batch_imgs: list[np.ndarray], device: torch.device
) -> torch.Tensor:
    """Describe the purpose of this function."""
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
    device: torch.device,
    batch_size: int = 512,
    rebuild: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Describe the purpose of this function."""
    n = len(files)
    cached_map: dict[str, np.ndarray] = {}

    if not rebuild and visual_cache_path.exists():
        try:
            with np.load(visual_cache_path, allow_pickle=False) as vdata:
                c_files = vdata["files"].tolist()
                c_feats = vdata["V"].astype(np.float32)
            for s, vec in zip(c_files, c_feats):
                cached_map[str(s)] = vec
        except Exception:
            cached_map = {}

    vis_matrix = np.zeros((n, VISUAL_DIM), dtype=np.float32)
    valid_mask = np.zeros(n, dtype=bool)
    missing_tasks: list[tuple[int, str]] = []

    for i, p in enumerate(files):
        vec = cached_map.get(str(p))
        if vec is not None and vec.shape[0] == VISUAL_DIM and np.linalg.norm(vec) > 0:
            vis_matrix[i] = vec
            valid_mask[i] = True
        elif p.is_file():
            missing_tasks.append((i, str(p)))

    if missing_tasks:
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
                with limits.gpu_budget(device):
                    feats_gpu = _extract_batch_gpu(b_imgs, device).cpu().numpy()
                for b_i, f_vec in zip(b_indices, feats_gpu):
                    vis_matrix[b_i] = f_vec
                    valid_mask[b_i] = True

            done_count += consumed_count
            print_progress(min(done_count, total_missing), total_missing, start_time)

        prod_thread.join()

        visual_cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(
            visual_cache_path,
            files=np.array([str(p) for p in files]),
            V=vis_matrix.astype(np.float16),
        )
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


def _similarities(features, query_idx, device):
    if not limits.limited_gpu(device):
        matrix = torch.from_numpy(features).to(device=device, dtype=torch.float32)
        return matrix @ matrix[query_idx]
    scores = torch.empty(len(features), dtype=torch.float32)
    step = limits.batch_size(4096, device)
    query = torch.from_numpy(features[query_idx]).to(device=device, dtype=torch.float32)
    for start in range(0, len(features), step):
        with limits.gpu_budget(device):
            chunk = torch.from_numpy(features[start:start + step]).to(device=device, dtype=torch.float32)
            scores[start:start + step] = (chunk @ query).cpu()
    return scores


@torch.inference_mode()
def search_hybrid(
    query_idx: int,
    norm_tag_feats: np.ndarray,
    norm_vis_feats: np.ndarray | None,
    vis_valid_mask: np.ndarray | None,
    files: list[Path],
    device: torch.device,
    alpha: float = 0.65,
    top_k: int = 20,
    min_sim: float = 0.0,
) -> list[tuple[float, float, float, Path]]:
    """Describe the purpose of this function."""
    tag_sims_t = _similarities(norm_tag_feats, query_idx, device)

    use_vis = (
        norm_vis_feats is not None
        and vis_valid_mask is not None
        and vis_valid_mask[query_idx]
        and alpha < 1.0
    )

    if use_vis:
        vis_sims_t = _similarities(norm_vis_feats, query_idx, device)
        valid_t = torch.from_numpy(vis_valid_mask).to(device=tag_sims_t.device)
        combined_t = torch.where(
            valid_t,
            alpha * tag_sims_t + (1.0 - alpha) * vis_sims_t,
            tag_sims_t,
        )
    else:
        vis_sims_t = torch.zeros_like(tag_sims_t)
        combined_t = tag_sims_t

    combined_t[query_idx] = -1.0

    tag_sims = tag_sims_t.cpu().numpy()
    vis_sims = vis_sims_t.cpu().numpy()
    combined = combined_t.cpu().numpy()

    order = np.argsort(-combined)
    results: list[tuple[float, float, float, Path]] = []
    for idx in order:
        total_s = float(combined[idx])
        if total_s < min_sim:
            break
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
    device: torch.device,
    alpha: float,
    top_k: int,
    min_sim: float,
    out_dir: Path | None,
) -> None:
    """Describe the purpose of this function."""
    matched = find_query_indices(query, files)
    if not matched:
        print(f"{t('common.no_result')} {query}")
        return

    if len(matched) > 1:
        print(f"{t('worker.first')} ({len(matched)}): {query}")
        for idx in matched[:5]:
            print(f"  - {files[idx]}")

    q_idx = matched[0]
    q_path = files[q_idx]
    print(f"\n{t('picker.query_label')} {q_path}")
    print(f"{t('worker.weights')}: {t('viewer.tags')} {alpha:.2f} / {t('worker.visual')} {1.0 - alpha:.2f} | {t('picker.top_label')} {top_k}")

    results = search_hybrid(
        q_idx,
        norm_tag_feats,
        norm_vis_feats,
        vis_valid_mask,
        files,
        device=device,
        alpha=alpha,
        top_k=top_k,
        min_sim=min_sim,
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
        default=CACHE_FILE,
        help=f"タグ特徴量 .npz ファイルのパス（既定: {CACHE_FILE}）",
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
    args = parser.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"{t('worker.device')}: {device}")

    alpha = max(0.0, min(1.0, args.alpha))
    batch_size = limits.batch_size(max(1, args.batch_size), device)

    files, norm_tag_feats = load_tag_db(args.db)
    print(f"{t('worker.cached')}: {len(files)} ({args.db})")

    if args.no_visual:
        norm_vis_feats, vis_valid_mask = None, None
        alpha = 1.0
    else:
        norm_vis_feats, vis_valid_mask = load_or_build_visual_db(
            files,
            args.vis_db,
            device=device,
            batch_size=batch_size,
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
            device=device,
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
            device=device,
            alpha=alpha,
            top_k=args.top,
            min_sim=args.min_sim,
            out_dir=args.out,
        )


if __name__ == "__main__":
    main()

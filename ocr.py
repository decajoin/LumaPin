"""Local OCR engine backed by RapidOCR (PP-OCRv6 ONNX) with Tesseract fallback."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
DEPS = ROOT / ".deps"
if DEPS.exists() and str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))

_CJK_GAP_RE = re.compile(
    r"(?<=[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef])"
    r"[ \t]+"
    r"(?=[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef])"
)
_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]")
_CJK_PUNCT = set("，。；：、！？（）【】《》“”‘’…·")
_BULLET_GLYPH_RE = re.compile(r"^[•●◦▪▫‣⁃◆◇▸▹►▻]\s*(.+)$")
_BULLET_ASCII_RE = re.compile(r"^[\-–—\*]\s+(.+)$")
_ORDERED_LIST_RE = re.compile(r"^(\d{1,3})[\.、\)]\s*(.+)$")

_ENGINE_LOCK = threading.Lock()
_ENGINES: dict[str, object] = {}


def model_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "lumapin" / "ocr"


def has_rapidocr() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import rapidocr  # noqa: F401

        return True
    except ImportError:
        return False


def has_accurate_models() -> bool:
    cache = model_cache_dir()
    return (
        (cache / "PP-OCRv6_det_medium.onnx").exists()
        and (cache / "PP-OCRv6_rec_medium.onnx").exists()
    )


def _cpu_threads() -> int:
    cpus = os.cpu_count() or 4
    return min(8, max(2, cpus // 2 if cpus >= 4 else cpus))


def _get_rapidocr(profile: str):
    with _ENGINE_LOCK:
        engine = _ENGINES.get(profile)
        if engine is not None:
            return engine
        from rapidocr import EngineType, ModelType, OCRVersion, RapidOCR

        params = {
            "Global.log_level": "error",
            "Global.use_cls": False,
            "EngineConfig.onnxruntime.intra_op_num_threads": _cpu_threads(),
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "EngineConfig.onnxruntime.enable_cpu_mem_arena": False,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV6,
            "Rec.ocr_version": OCRVersion.PPOCRV6,
        }
        if profile == "accurate":
            cache = model_cache_dir()
            cache.mkdir(parents=True, exist_ok=True)
            params["Global.model_root_dir"] = str(cache)
            params["Det.model_type"] = ModelType.MEDIUM
            params["Rec.model_type"] = ModelType.MEDIUM
        else:
            # Use the bundled PP-OCRv6 small models in rapidocr/models (fully offline).
            params["Det.model_type"] = ModelType.SMALL
            params["Rec.model_type"] = ModelType.SMALL
        try:
            engine = RapidOCR(params=params)
        except Exception as exc:
            if profile == "accurate" and not has_accurate_models():
                raise RuntimeError(
                    "高精度模型首次使用需联网下载，请检查网络或切换为标准识别"
                ) from exc
            raise RuntimeError(f"初始化本机 OCR 引擎失败：{exc}") from exc
        _ENGINES[profile] = engine
        return engine


def _prepare_rapidocr_image(im: Image.Image, enlarge: bool) -> Image.Image:
    import numpy as np

    rgb = im.convert("RGB")
    w, h = rgb.size
    scale = 1.0
    if enlarge and max(w, h) < 3600:
        scale = min(2.0, 3600 / max(w, h))
    elif min(w, h) < 44 and max(w, h) < 1800:
        # Tiny tight crops (e.g. a single UI label) benefit greatly from upscaling.
        scale = 2.0
    if scale > 1.05:
        rgb = rgb.resize(
            (max(1, round(w * scale)), max(1, round(h * scale))),
            Image.Resampling.LANCZOS,
        )
    # Replicate border pixels so characters touching the crop edge aren't clipped.
    pad = 20
    arr = np.asarray(rgb)
    padded = np.pad(arr, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    return Image.fromarray(padded)


def _join_pair(left: str, right: str, gap: float, ref_h: float) -> str:
    if not left:
        return right
    if not right:
        return left
    if gap >= ref_h * 1.8:
        return left + "  " + right
    left_ch, right_ch = left[-1], right[0]
    both_cjk = bool(_CJK_CHAR_RE.match(left_ch) and _CJK_CHAR_RE.match(right_ch))
    if gap >= ref_h * 0.45:
        return left + (" " if not both_cjk or gap >= ref_h * 0.85 else "") + right
    if gap >= ref_h * 0.15 and not both_cjk:
        return left + " " + right
    if _ASCII_WORD_RE.match(left_ch) and _ASCII_WORD_RE.match(right_ch):
        return left + " " + right
    return left + right


def _group_rows(boxes, txts, scores=None) -> list[dict]:
    """Parse OCR polygons into visual rows sorted top-to-bottom, left-to-right."""
    if boxes is None or not txts:
        return []
    items = []
    for idx, (box, text) in enumerate(zip(boxes, txts)):
        cleaned = str(text).strip()
        if not cleaned:
            continue
        score = float(scores[idx]) if scores is not None and idx < len(scores) else 1.0
        if score < 0.45:
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
        h = max(1.0, y2 - y1)
        items.append(
            {
                "x1": x1,
                "x2": x2,
                "y1": y1,
                "y2": y2,
                "h": h,
                "cx": (x1 + x2) * 0.5,
                "cy": (y1 + y2) * 0.5,
                "text": cleaned,
            }
        )
    if not items:
        return []

    items.sort(key=lambda it: (it["y1"], it["x1"]))
    groups: list[list[dict]] = []
    for item in items:
        best_row = None
        best_overlap = 0.0
        for row in groups:
            ry1 = min(it["y1"] for it in row)
            ry2 = max(it["y2"] for it in row)
            rh = max(1.0, sum(it["h"] for it in row) / len(row))
            overlap = min(item["y2"], ry2) - max(item["y1"], ry1)
            min_h = min(item["h"], rh)
            if overlap >= min_h * 0.45 and overlap > best_overlap:
                best_overlap = overlap
                best_row = row
        if best_row is not None:
            best_row.append(item)
        else:
            groups.append([item])

    groups.sort(key=lambda r: sum(it["cy"] for it in r) / len(r))

    rows = []
    for row in groups:
        row.sort(key=lambda it: it["x1"])
        rows.append(
            {
                "items": row,
                "x1": min(it["x1"] for it in row),
                "x2": max(it["x2"] for it in row),
                "y1": min(it["y1"] for it in row),
                "y2": max(it["y2"] for it in row),
                "h": sum(it["h"] for it in row) / len(row),
                "cy": sum(it["cy"] for it in row) / len(row),
            }
        )
    return rows


def _render_row_text(items: list[dict]) -> str:
    line = items[0]["text"]
    prev = items[0]
    for curr in items[1:]:
        gap = curr["x1"] - prev["x2"]
        ref_h = min(prev["h"], curr["h"])
        line = _join_pair(line, curr["text"], gap, ref_h)
        prev = curr
    return line


def _row_to_cells(row: dict) -> list[dict]:
    """Merge horizontally close items within a visual row into table cells."""
    items = row["items"]
    cells = [dict(items[0])]
    for curr in items[1:]:
        prev = cells[-1]
        gap = curr["x1"] - prev["x2"]
        ref_h = min(prev["h"], curr["h"])
        if gap < ref_h * 1.35:
            prev["text"] = _join_pair(prev["text"], curr["text"], gap, ref_h)
            prev["x2"] = max(prev["x2"], curr["x2"])
            prev["y1"] = min(prev["y1"], curr["y1"])
            prev["y2"] = max(prev["y2"], curr["y2"])
            prev["h"] = (prev["h"] + curr["h"]) * 0.5
            prev["cx"] = (prev["x1"] + prev["x2"]) * 0.5
        else:
            cells.append(dict(curr))
    return cells


def _try_extract_table(rows: list[dict], start: int) -> tuple[int, str] | None:
    """Detect a contiguous table starting at rows[start] and render as Markdown."""
    first_cells = _row_to_cells(rows[start])
    if len(first_cells) < 2:
        return None

    base_h = rows[start]["h"]
    tol = max(12.0, base_h * 0.45)
    cols: list[list[float]] = [[c["x1"], c["x2"]] for c in first_cells]
    # Each entry: (row_idx, {col_idx: text}, is_multi_cell)
    collected: list[tuple[int, dict[int, str], bool]] = [
        (start, {idx: c["text"] for idx, c in enumerate(first_cells)}, True)
    ]
    row_gaps: list[float] = []

    def match_cols(cell, current_cols):
        hits = []
        for idx, (cx1, cx2) in enumerate(current_cols):
            if cell["x2"] >= cx1 - tol and cell["x1"] <= cx2 + tol:
                hits.append(idx)
        return hits

    end = start + 1
    while end < len(rows):
        row = rows[end]
        prev_row = rows[end - 1]
        vgap = row["y1"] - prev_row["y2"]
        if vgap > max(prev_row["h"], row["h"]) * 2.8:
            break
        if row["h"] < base_h * 0.58 or row["h"] > base_h * 1.65:
            break

        cells = _row_to_cells(row)
        new_cols = [list(c) for c in cols]
        mapping: dict[int, str] = {}
        ok = True
        for cell in cells:
            hits = match_cols(cell, new_cols)
            if len(hits) > 1:
                ok = False
                break
            if len(hits) == 1:
                col_idx = hits[0]
                if col_idx in mapping:
                    ok = False
                    break
                mapping[col_idx] = cell["text"]
                new_cols[col_idx][0] = min(new_cols[col_idx][0], cell["x1"])
                new_cols[col_idx][1] = max(new_cols[col_idx][1], cell["x2"])
            else:
                if len(cells) < 2:
                    ok = False
                    break
                # Insert a new column track for a column that was empty in earlier rows.
                insert_at = 0
                while insert_at < len(new_cols) and new_cols[insert_at][0] < cell["x1"]:
                    insert_at += 1
                new_cols.insert(insert_at, [cell["x1"], cell["x2"]])
                shifted_mapping = {}
                for k, v in mapping.items():
                    shifted_mapping[k + (1 if k >= insert_at else 0)] = v
                mapping = shifted_mapping
                mapping[insert_at] = cell["text"]
                for idx_c, (r_idx, r_map, r_multi) in enumerate(collected):
                    collected[idx_c] = (
                        r_idx,
                        {k + (1 if k >= insert_at else 0): v for k, v in r_map.items()},
                        r_multi,
                    )

        if not ok:
            break
        # Ensure columns remain strictly disjoint after expansion.
        if any(
            new_cols[k][1] >= new_cols[k + 1][0] for k in range(len(new_cols) - 1)
        ):
            break

        # Detect wrapped continuation line inside a single cell.
        typical_gap = (
            sorted(row_gaps)[len(row_gaps) // 2] if row_gaps else base_h * 0.9
        )
        if (
            len(cells) == 1
            and vgap <= max(base_h * 0.55, typical_gap * 0.55)
            and len(collected) >= 2
        ):
            col_idx, extra = next(iter(mapping.items()))
            prev_r_idx, prev_map, prev_multi = collected[-1]
            prev_text = prev_map.get(col_idx, "")
            if prev_text:
                joined = _join_pair(prev_text, extra, base_h * 0.3, base_h)
            else:
                joined = extra
            prev_map[col_idx] = joined
            collected[-1] = (prev_r_idx, prev_map, prev_multi)
            cols = new_cols
            end += 1
            continue

        row_gaps.append(max(0.0, vgap))
        cols = new_cols
        collected.append((end, mapping, len(cells) >= 2))
        end += 1

    # Strip trailing single-cell rows (e.g. a paragraph right below the table).
    while collected and not collected[-1][2]:
        end = collected[-1][0]
        collected.pop()

    num_cols = len(cols)
    multi_rows = sum(1 for _, _, is_multi in collected if is_multi)
    if num_cols < 2 or len(collected) < 2 or multi_rows < 2:
        return None
    filled = sum(len(m) for _, m, _ in collected)
    if filled / (len(collected) * num_cols) < 0.55:
        return None

    def esc(value: str) -> str:
        return value.replace("|", "\\|").strip()

    lines = []
    for row_num, (_, r_map, _) in enumerate(collected):
        cells_txt = [esc(r_map.get(c, "")) for c in range(num_cols)]
        lines.append("| " + " | ".join(cells_txt) + " |")
        if row_num == 0:
            lines.append("| " + " | ".join("---" for _ in range(num_cols)) + " |")
    return end, "\n".join(lines)


def _format_non_table_line(
    row: dict, body_h: float, has_body_contrast: bool, list_base_x: float | None
) -> tuple[str, str, float | None]:
    """Return (kind, markdown_line, updated_list_base_x)."""
    text = _render_row_text(row["items"]).strip()
    m_glyph = _BULLET_GLYPH_RE.match(text)
    if m_glyph:
        base = row["x1"] if list_base_x is None else min(list_base_x, row["x1"])
        indent = "  " if row["x1"] - base >= body_h * 0.9 else ""
        return "list", f"{indent}- {m_glyph.group(1).strip()}", base
    m_ascii = _BULLET_ASCII_RE.match(text)
    if m_ascii:
        base = row["x1"] if list_base_x is None else min(list_base_x, row["x1"])
        indent = "  " if row["x1"] - base >= body_h * 0.9 else ""
        return "list", f"{indent}- {m_ascii.group(1).strip()}", base
    m_ord = _ORDERED_LIST_RE.match(text)
    if m_ord:
        base = row["x1"] if list_base_x is None else min(list_base_x, row["x1"])
        indent = "  " if row["x1"] - base >= body_h * 0.9 else ""
        return "list", f"{indent}{m_ord.group(1)}. {m_ord.group(2).strip()}", base

    if (
        has_body_contrast
        and len(row["items"]) <= 2
        and len(text) <= 64
        and row["h"] >= body_h * 1.45
    ):
        prefix = "# " if row["h"] >= body_h * 1.85 else "## "
        return "heading", prefix + text, None
    return "text", text, None


def _drop_icon_noise(rows: list[dict]) -> list[dict]:
    """Drop isolated tiny single-char UI icon fragments (e.g. corner arrows)."""
    if len(rows) < 3:
        return rows
    heights = sorted(r["h"] for r in rows)
    body_h = heights[len(heights) // 2]
    if body_h < 24:
        return rows
    kept = []
    for row in rows:
        if len(row["items"]) == 1:
            it = row["items"][0]
            w = it["x2"] - it["x1"]
            if (
                len(it["text"]) == 1
                and it["h"] < body_h * 0.48
                and w < body_h * 0.55
                and not _CJK_CHAR_RE.match(it["text"])
            ):
                continue
        kept.append(row)
    return kept or rows


def format_blocks(boxes, txts, scores=None) -> str:
    """Reconstruct natural reading order, lines, and spacing from OCR polygons."""
    rows = _drop_icon_noise(_group_rows(boxes, txts, scores))
    if not rows:
        return ""
    heights = sorted(r["h"] for r in rows)
    median_h = heights[len(heights) // 2]

    rendered = [(r["y1"], r["y2"], r["h"], _render_row_text(r["items"])) for r in rows]
    out = [rendered[0][3]]
    for prev_line, curr_line in zip(rendered, rendered[1:]):
        vgap = curr_line[0] - prev_line[1]
        ref_h = min(prev_line[2], curr_line[2], median_h * 1.4)
        sep = "\n\n" if vgap > ref_h * 1.65 else "\n"
        out.append(sep + curr_line[3])
    return "".join(out).strip()


def format_markdown(boxes, txts, scores=None) -> str:
    """Reconstruct Markdown structure (tables, headings, lists, paragraphs)."""
    rows = _drop_icon_noise(_group_rows(boxes, txts, scores))
    if not rows:
        return ""

    heights = sorted(r["h"] for r in rows)
    body_h = heights[len(heights) // 2]
    min_h = heights[0]
    has_body_contrast = len(rows) >= 2 and heights[-1] >= body_h * 1.45 and min_h <= body_h * 1.1

    blocks: list[tuple[str, float, float, float, str]] = []
    i = 0
    list_base_x: float | None = None
    while i < len(rows):
        table = _try_extract_table(rows, i)
        if table is not None:
            next_i, md_table = table
            blocks.append(
                (
                    "table",
                    rows[i]["y1"],
                    rows[next_i - 1]["y2"],
                    body_h,
                    md_table,
                )
            )
            list_base_x = None
            i = next_i
            continue
        kind, line, list_base_x = _format_non_table_line(
            rows[i], body_h, has_body_contrast, list_base_x
        )
        blocks.append((kind, rows[i]["y1"], rows[i]["y2"], rows[i]["h"], line))
        i += 1

    out = [blocks[0][4]]
    for prev_blk, curr_blk in zip(blocks, blocks[1:]):
        p_kind, _, p_y2, p_h, _ = prev_blk
        c_kind, c_y1, _, c_h, c_txt = curr_blk
        vgap = c_y1 - p_y2
        ref_h = min(p_h, c_h, body_h * 1.4)
        if p_kind in ("table", "heading") or c_kind in ("table", "heading"):
            sep = "\n\n"
        elif p_kind == "list" and c_kind == "list":
            sep = "\n"
        elif p_kind != c_kind:
            sep = "\n\n"
        else:
            sep = "\n\n" if vgap > ref_h * 1.55 else "\n"
        out.append(sep + c_txt)
    return "".join(out).strip()


def _join_wrapped(prev: str, curr: str) -> str:
    """Join wrapped visual lines inside the same table cell naturally."""
    if not prev:
        return curr
    if not curr:
        return prev
    a, b = prev[-1], curr[0]
    if a in ("-", "‐", "‑") and not b.isspace():
        return prev + curr
    a_cjk = bool(_CJK_CHAR_RE.match(a)) or a in _CJK_PUNCT
    b_cjk = bool(_CJK_CHAR_RE.match(b)) or b in _CJK_PUNCT
    if a_cjk and b_cjk:
        return prev + curr
    if a in ("(", "（", "[", "【", "「", "『") or b in (
        ")",
        "）",
        "]",
        "】",
        "，",
        "。",
        "；",
        "：",
        "、",
        ",",
        ".",
        ";",
        ":",
    ):
        return prev + curr
    return prev + " " + curr


def _detect_grid_table(im: Image.Image):
    """Detect full-height column gutters & row bands (zebra stripes or grid lines)."""
    import numpy as np

    arr = np.asarray(im.convert("RGB"))
    h, w, _ = arr.shape
    if w < 140 or h < 60:
        return None
    bg_row = np.median(arr, axis=1, keepdims=True)
    ink = np.max(np.abs(arr.astype(np.int16) - bg_row.astype(np.int16)), axis=2) > 26
    non_line = ink.mean(axis=1) < 0.65
    if non_line.mean() < 0.5:
        return None
    col_ink = ink[non_line].mean(axis=0)

    # A vertical column separator is pure background, optionally containing a
    # thin (1-4px) vertical border line. Thick solid blocks are never borders.
    is_blank = col_ink < 0.008
    is_sep = is_blank.copy()
    x = 0
    while x < w:
        if col_ink[x] > 0.72:
            end = x
            while end < w and col_ink[end] > 0.72:
                end += 1
            if end - x <= 4:
                left_ok = x > 0 and is_blank[max(0, x - 3) : x].any()
                right_ok = end < w and is_blank[end : min(w, end + 3)].any()
                if left_ok and right_ok:
                    is_sep[x:end] = True
            x = end
        else:
            x += 1

    gutters = []
    in_g = False
    start = 0
    for x in range(w):
        if is_sep[x]:
            if not in_g:
                in_g = True
                start = x
        else:
            if in_g:
                if x - start >= 10:
                    gutters.append((start, x))
                in_g = False
    if in_g and w - start >= 10:
        gutters.append((start, w))

    interior = [g for g in gutters if g[0] > 4 and g[1] < w - 4]
    if not interior:
        return None

    gutter_cols = [
        x
        for a, b in interior
        for x in range(a + 2, b - 2)
        if is_blank[x]
    ]
    if not gutter_cols:
        return None

    g_profile = np.median(arr[:, np.asarray(gutter_cols), :], axis=1)
    diff1 = np.linalg.norm(np.diff(g_profile, axis=0), axis=1)
    h_line_rows = np.where(~non_line)[0]
    raw_ys = np.unique(np.concatenate([np.where(diff1 > 2.2)[0], h_line_rows]))

    row_cuts = []
    for y in raw_ys:
        if y < 12 or y > h - 12:
            continue
        if not row_cuts or y - row_cuts[-1][-1] > 10:
            row_cuts.append([int(y)])
        else:
            row_cuts[-1].append(int(y))
    ys = [0] + [(c[0] + c[-1]) // 2 for c in row_cuts] + [h]
    row_ranges = [
        (a, b)
        for a, b in zip(ys, ys[1:])
        if b - a >= 18 and ink[a:b].sum() > 15
    ]
    if len(row_ranges) < 2:
        return None

    splits = [0] + [(g[0] + g[1]) // 2 for g in interior] + [w]
    min_active = max(2, (len(row_ranges) + 1) // 2)
    raw_cols = [
        (a, b, sum(1 for y1, y2 in row_ranges if ink[y1:y2, a:b].sum() > 25))
        for a, b in zip(splits, splits[1:])
    ]
    # Trim inactive outer edge columns (e.g. corner icons), never drop interior ones.
    while raw_cols and raw_cols[0][2] < min_active:
        raw_cols.pop(0)
    while raw_cols and raw_cols[-1][2] < min_active:
        raw_cols.pop()
    if len(raw_cols) < 2 or any(cnt < min_active for _, _, cnt in raw_cols):
        return None
    col_ranges = [(a, b) for a, b, _ in raw_cols]
    return row_ranges, col_ranges


def _ocr_grid_table(
    im: Image.Image,
    row_ranges: list[tuple[int, int]],
    col_ranges: list[tuple[int, int]],
    profile: str,
    enlarge: bool,
) -> list[list[str]] | None:
    """Run single-pass RapidOCR on a gutter-widened table image and build cells."""
    import numpy as np

    arr = np.asarray(im.convert("RGB"))
    spacer = 72
    pieces = []
    col_spans = []
    cur_x = 0
    for ci, (x1, x2) in enumerate(col_ranges):
        if ci > 0:
            edge = arr[:, x1 : x1 + 1, :]
            pieces.append(np.repeat(edge, spacer, axis=1))
            cur_x += spacer
        strip = arr[:, x1:x2, :]
        pieces.append(strip)
        col_spans.append((cur_x, cur_x + strip.shape[1]))
        cur_x += strip.shape[1]

    stitched = Image.fromarray(np.concatenate(pieces, axis=1))
    prepared = _prepare_rapidocr_image(stitched, enlarge)
    pad = 20
    sx = (prepared.width - 2 * pad) / stitched.width
    sy = (prepared.height - 2 * pad) / stitched.height
    result = _get_rapidocr("accurate" if profile == "accurate" else "fast")(prepared)
    if not result or not getattr(result, "txts", None):
        return None

    raw_grid = [[[] for _ in col_ranges] for _ in row_ranges]
    for box, txt, sc in zip(result.boxes, result.txts, result.scores):
        cleaned = str(txt).strip()
        if not cleaned or float(sc) < 0.45:
            continue
        xs = [(float(p[0]) - pad) / sx for p in box]
        ys = [(float(p[1]) - pad) / sy for p in box]
        cx = sum(xs) * 0.25
        cy = sum(ys) * 0.25
        ci = next(
            (i for i, (a, b) in enumerate(col_spans) if a - 12 <= cx <= b + 12),
            None,
        )
        ri = next((i for i, (a, b) in enumerate(row_ranges) if a <= cy < b), None)
        if ci is not None and ri is not None:
            raw_grid[ri][ci].append((min(ys), max(ys), min(xs), max(xs), cleaned))

    table: list[list[str]] = []
    for row in raw_grid:
        cells = []
        for items in row:
            if not items:
                cells.append("")
                continue
            items.sort(key=lambda it: (it[0], it[2]))
            vlines: list[list[tuple]] = []
            for it in items:
                y1, y2 = it[0], it[1]
                h_it = max(1.0, y2 - y1)
                placed = False
                for vl in vlines:
                    vy1 = min(x[0] for x in vl)
                    vy2 = max(x[1] for x in vl)
                    vh = max(1.0, sum(x[1] - x[0] for x in vl) / len(vl))
                    if min(y2, vy2) - max(y1, vy1) >= min(h_it, vh) * 0.45:
                        vl.append(it)
                        placed = True
                        break
                if not placed:
                    vlines.append([it])
            vlines.sort(key=lambda vl: sum((x[0] + x[1]) * 0.5 for x in vl) / len(vl))
            text_lines = []
            for vl in vlines:
                vl.sort(key=lambda x: x[2])
                line = vl[0][4]
                prev = vl[0]
                for cur in vl[1:]:
                    gap = cur[2] - prev[3]
                    ref_h = min(prev[1] - prev[0], cur[1] - cur[0])
                    line = _join_pair(line, cur[4], gap, ref_h)
                    prev = cur
                text_lines.append(line)
            merged = text_lines[0]
            for nxt in text_lines[1:]:
                merged = _join_wrapped(merged, nxt)
            cells.append(merged)
        table.append(cells)

    # Trim empty rows and tiny single-row outer edge icon columns only.
    total_chars = sum(len(c) for row in table for c in row)
    if total_chars == 0:
        return None
    table = [row for row in table if any(row)]
    if len(table) < 2:
        return None

    def _is_edge_icon_col(col_idx: int) -> bool:
        vals = [row[col_idx] for row in table if row[col_idx]]
        if len(vals) > 1:
            return False
        if not vals:
            return True
        txt = vals[0].replace(" ", "")
        return len(txt) <= 4 and not _CJK_CHAR_RE.search(txt)

    left = 0
    right = len(table[0]) - 1
    while left <= right and _is_edge_icon_col(left):
        left += 1
    while right >= left and _is_edge_icon_col(right):
        right -= 1
    if right - left + 1 < 2:
        return None
    table = [row[left : right + 1] for row in table]
    table = [row for row in table if any(row)]
    num_cols = len(table[0])
    if len(table) < 2:
        return None
    multi_rows = sum(1 for row in table if sum(1 for c in row if c) >= 2)
    filled = sum(1 for row in table for c in row if c)
    if multi_rows < 2 or filled / (len(table) * num_cols) < 0.55:
        return None
    return table


def format_grid(table: list[list[str]], markdown: bool = True) -> str:
    """Render a 2D cell grid as either a Markdown table or plain text."""
    if not table:
        return ""
    if not markdown:
        return "\n".join("  ".join(c for c in row if c) for row in table).strip()
    lines = []
    for idx, row in enumerate(table):
        escaped = [c.replace("|", "\\|").strip() for c in row]
        lines.append("| " + " | ".join(escaped) + " |")
        if idx == 0:
            lines.append("| " + " | ".join("---" for _ in escaped) + " |")
    return "\n".join(lines)


def _find_embedded_table_band(im: Image.Image) -> tuple[int, int] | None:
    """Locate a contiguous zebra/ruled table sub-region inside a mixed screenshot."""
    import numpy as np

    arr = np.asarray(im.convert("RGB"))
    h, w, _ = arr.shape
    if w < 260 or h < 200:
        return None
    bg_row = np.median(arr, axis=1)
    ink = np.max(np.abs(arr.astype(np.int16) - bg_row[:, None, :].astype(np.int16)), axis=2) > 26
    h_lines = ink.mean(axis=1) >= 0.65
    # Look for abrupt background-color steps (zebra stripes) or thin horizontal dividers.
    bg_diff = np.linalg.norm(np.diff(bg_row, axis=0), axis=1)
    raw_cuts = []
    # Thin horizontal divider lines (1-4px thick).
    y = 0
    while y < h:
        if h_lines[y]:
            end = y
            while end < h and h_lines[end]:
                end += 1
            if end - y <= 4:
                raw_cuts.append((y + end) // 2)
            y = end
        else:
            y += 1
    # Zebra background steps where left & right margins both shift similarly.
    margin = max(8, min(28, w // 25))
    left_bg = np.median(arr[:, :margin, :], axis=1)
    right_bg = np.median(arr[:, w - margin :, :], axis=1)
    l_diff = np.linalg.norm(np.diff(left_bg, axis=0), axis=1)
    r_diff = np.linalg.norm(np.diff(right_bg, axis=0), axis=1)
    zebra_ys = np.where((bg_diff > 2.8) & (l_diff > 2.2) & (r_diff > 2.2))[0]
    for zy in zebra_ys:
        raw_cuts.append(int(zy))
    if len(raw_cuts) < 2:
        return None
    raw_cuts.sort()
    cuts = []
    for cy in raw_cuts:
        if not cuts or cy - cuts[-1] > 12:
            cuts.append(cy)
    if len(cuts) < 2:
        return None

    # Group consecutive cuts that are spaced like table rows (18..260px apart).
    best_band = None
    best_score = 0
    i = 0
    while i < len(cuts) - 1:
        j = i
        while j + 1 < len(cuts) and 18 <= cuts[j + 1] - cuts[j] <= 260:
            j += 1
        if j - i >= 1:
            gaps = [cuts[k + 1] - cuts[k] for k in range(i, j)]
            row_h = sorted(gaps)[len(gaps) // 2]
            # Candidate 1: exact cut bracket (when header top & table bottom have bg steps).
            # Candidate 2: expanded by one row above/below (when cuts are interior dividers only).
            exp_top = max(0, cuts[i] - min(row_h, 90))
            if exp_top > 12:
                while exp_top < cuts[i] - 18 and ink[exp_top].sum() == 0:
                    exp_top += 1
                exp_top = max(0, exp_top - 6)
            exp_bot = min(h, cuts[j] + min(row_h + 24, 180))
            if exp_bot < h - 12:
                blank_run = 0
                for scan_y in range(cuts[j] + 18, exp_bot):
                    if ink[scan_y].sum() <= 2:
                        blank_run += 1
                        if blank_run >= 18:
                            exp_bot = scan_y - blank_run + 6
                            break
                    else:
                        blank_run = 0

            candidates = []
            if j - i >= 2:
                candidates.append((cuts[i], min(h, cuts[j] + 1)))
            candidates.append((exp_top, exp_bot))

            for top, bot in candidates:
                span = bot - top
                if span < 80 or span >= h * 0.92:
                    continue
                sub = im.crop((0, top, w, bot))
                spec = _detect_grid_table(sub)
                if spec is not None:
                    n_rows, n_cols = len(spec[0]), len(spec[1])
                    score = n_rows * n_cols * span
                    if score > best_score:
                        best_score = score
                        best_band = (top, bot)
        i = j + 1
    return best_band


def _grid_has_single_cell_edges(im: Image.Image, row_ranges, col_ranges) -> bool:
    """Return True if the first or last row only occupies a single column."""
    import numpy as np

    arr = np.asarray(im.convert("RGB"))
    bg_row = np.median(arr, axis=1, keepdims=True)
    ink = np.max(np.abs(arr.astype(np.int16) - bg_row.astype(np.int16)), axis=2) > 26
    for y1, y2 in (row_ranges[0], row_ranges[-1]):
        active = sum(1 for x1, x2 in col_ranges if ink[y1:y2, x1:x2].sum() > 25)
        if active < 2:
            return True
    return False


def recognize_structured(
    im: Image.Image,
    profile: str = "fast",
    enlarge: bool = False,
):
    """Run RapidOCR, using grid-aware single-pass OCR when a table grid is found."""
    grid_spec = _detect_grid_table(im)
    prefer_embedded = grid_spec is None or _grid_has_single_cell_edges(
        im, grid_spec[0], grid_spec[1]
    )
    if prefer_embedded:
        band = _find_embedded_table_band(im)
        if band is not None:
            top, bot = band
            w, h = im.size
            sub = im.crop((0, top, w, bot))
            sub_spec = _detect_grid_table(sub)
            if sub_spec is not None and (
                grid_spec is None or len(sub_spec[1]) >= len(grid_spec[1])
            ):
                table = _ocr_grid_table(sub, sub_spec[0], sub_spec[1], profile, enlarge)
                if table is not None and sum(1 for c in table[0] if c) >= 2:
                    sections = []
                    if top >= 20:
                        boxes, txts, scores = recognize_blocks(
                            im.crop((0, 0, w, top)), profile, enlarge
                        )
                        if txts:
                            sections.append(
                                {
                                    "kind": "blocks",
                                    "boxes": boxes,
                                    "txts": txts,
                                    "scores": scores,
                                }
                            )
                    sections.append({"kind": "grid", "table": table})
                    if h - bot >= 20:
                        boxes, txts, scores = recognize_blocks(
                            im.crop((0, bot, w, h)), profile, enlarge
                        )
                        if txts:
                            sections.append(
                                {
                                    "kind": "blocks",
                                    "boxes": boxes,
                                    "txts": txts,
                                    "scores": scores,
                                }
                            )
                    return {"kind": "sections", "sections": sections}

    if grid_spec is not None:
        table = _ocr_grid_table(im, grid_spec[0], grid_spec[1], profile, enlarge)
        if table is not None and sum(1 for c in table[0] if c) >= 2:
            return {"kind": "grid", "table": table}

    boxes, txts, scores = recognize_blocks(im, profile, enlarge)
    if not txts:
        return None
    return {"kind": "blocks", "boxes": boxes, "txts": txts, "scores": scores}


def format_structured(data, markdown: bool = False) -> str:
    if not data:
        return ""
    if data["kind"] == "sections":
        parts = [
            format_structured(sec, markdown=markdown) for sec in data["sections"]
        ]
        return "\n\n".join(p for p in parts if p).strip()
    if data["kind"] == "grid":
        return format_grid(data["table"], markdown=markdown)
    if markdown:
        return format_markdown(data["boxes"], data["txts"], data["scores"])
    return format_blocks(data["boxes"], data["txts"], data["scores"])


def recognize_blocks(
    im: Image.Image,
    profile: str = "fast",
    enlarge: bool = False,
):
    """Run RapidOCR and return raw (boxes, txts, scores) for instant reformatting."""
    engine = _get_rapidocr("accurate" if profile == "accurate" else "fast")
    prepared = _prepare_rapidocr_image(im, enlarge)
    result = engine(prepared)
    if not result or not getattr(result, "txts", None):
        return None, (), ()
    return result.boxes, result.txts, result.scores


def _recognize_rapidocr(
    im: Image.Image, profile: str, enlarge: bool, markdown: bool = False
) -> str:
    data = recognize_structured(im, profile, enlarge)
    return format_structured(data, markdown=markdown)


def _is_dark_background(gray: Image.Image) -> bool:
    w, h = gray.size
    if w < 4 or h < 4:
        return False
    px = gray.load()
    samples = []
    step_x = max(1, w // 32)
    step_y = max(1, h // 32)
    for x in range(0, w, step_x):
        samples.append(px[x, 0])
        samples.append(px[x, h - 1])
    for y in range(0, h, step_y):
        samples.append(px[0, y])
        samples.append(px[w - 1, y])
    return (sum(samples) / len(samples)) < 115


def _prepare_tesseract_image(im: Image.Image, enlarge: bool) -> Image.Image:
    gray = im.convert("L")
    if _is_dark_background(gray):
        gray = ImageOps.invert(gray)
    w, h = gray.size
    if (enlarge or min(w, h) < 120) and max(w, h) < 3600:
        scale = min(2.0, 3600 / max(w, h))
        gray = gray.resize(
            (max(1, round(w * scale)), max(1, round(h * scale))),
            Image.Resampling.LANCZOS,
        )
    gray = ImageOps.autocontrast(gray, cutoff=1)
    return ImageOps.expand(gray, border=16, fill=255)


def _clean_tesseract_text(text: str) -> str:
    lines = [_CJK_GAP_RE.sub("", line).strip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def _recognize_tesseract(
    im: Image.Image, language: str = "chi_sim+eng", enlarge: bool = False
) -> str:
    root = DEPS / "usr"
    env = dict(os.environ, OMP_THREAD_LIMIT="2")
    exe = root / "bin/tesseract"
    if exe.exists():
        env["LD_LIBRARY_PATH"] = str(root / "lib/x86_64-linux-gnu")
        env["TESSDATA_PREFIX"] = str(root / "share/tesseract-ocr/5/tessdata")
    else:
        exe = "tesseract"
    prepared = _prepare_tesseract_image(im, enlarge)
    data = io.BytesIO()
    prepared.save(data, "PNG", compress_level=1)
    payload = data.getvalue()
    lang = language or "chi_sim+eng"
    if lang in ("auto", "fast", "accurate", "tesseract"):
        lang = "chi_sim+eng"
    for psm in ("3", "6"):
        result = subprocess.run(
            [str(exe), "stdin", "stdout", "-l", lang, "--psm", psm],
            env=env,
            input=payload,
            capture_output=True,
            timeout=45,
        )
        if result.returncode:
            raise RuntimeError("请检查 Tesseract 和中英文语言包是否已安装")
        text = _clean_tesseract_text(result.stdout.decode(errors="replace"))
        if text:
            return text
    return ""


def recognize_text(
    im: Image.Image,
    profile: str = "fast",
    enlarge: bool = False,
    markdown: bool = False,
) -> str:
    """Run local OCR using RapidOCR (PP-OCRv6) when available, else Tesseract."""
    mode = (profile or "fast").strip()
    use_tesseract = mode == "tesseract" or mode in ("chi_sim", "chi_tra", "eng")
    if not use_tesseract and has_rapidocr():
        rapid_profile = "accurate" if mode == "accurate" else "fast"
        return _recognize_rapidocr(im, rapid_profile, enlarge, markdown=markdown)
    return _recognize_tesseract(im, mode, enlarge)

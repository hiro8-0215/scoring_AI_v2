"""Notebook (.ipynb) parser, cell extractor, and assignment classifier."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from typing import Any


ASSIGNMENT_MARKERS: dict[str, list[str]] = {
    "VM": [
        "自動販売機",
        "自販機",
        "飲み物",
        "お釣り",
        "おつり",
        "投入",
    ],
    "OX": [
        "○×ゲーム",
        "〇×ゲーム",
        "oxゲーム",
        "OXゲーム",
        "o×ゲーム",
        "○xゲーム",
        "マルバツ",
        "三目並べ",
    ],
    "RPS": [
        "じゃんけん",
        "ジャンケン",
        "computer_hand",
        "グー",
        "チョキ",
        "パー",
    ],
}

HEADER_PATTERNS: dict[str, re.Pattern[str]] = {
    "VM": re.compile(r"#+\s*(自動販売機|自販機)", re.IGNORECASE),
    "OX": re.compile(r"#+\s*([○〇◯⚪oOxX]\uFE0E?\uFE0F?[×✕✖✗xX]ゲーム|マルバツ|三目並べ|3[×xX]3のマス)", re.IGNORECASE),
    "RPS": re.compile(r"#+\s*(じゃんけん|ジャンケン)", re.IGNORECASE),
}

LEARNING_TASK_SIGNATURES: tuple[str, ...] = (
    "fruits_list",
    "千葉工業大学",
    "社会システム科学部",
    "2241108",
    "2241000",
    "履修する授業数",
    "数値をスペース区切りで",
    "指定した値",
    "全科目の平均点",
    "1+2+3+4+5+6+7+8+9",
)

MAGIC_OR_SHELL_RE = re.compile(r"^\s*([%!]|get_ipython\s*\()", re.MULTILINE)


@dataclass
class ExtractedCell:
    cell_index: int
    source: str
    assignment_id: str | None = None
    has_magic_or_shell: bool = False
    is_empty: bool = False
    preceding_markdown: str = ""


@dataclass
class ParsedNotebook:
    submission_id: str
    notebook_path: str
    code_cells: list[ExtractedCell] = field(default_factory=list)
    assignment_sources: dict[str, str] = field(default_factory=dict)
    assignment_cells: dict[str, list[int]] = field(default_factory=dict)
    cell_split_valid: bool = True
    format_warnings: list[str] = field(default_factory=list)
    has_magic_or_shell: dict[str, bool] = field(default_factory=dict)
    unclassified_cells: list[int] = field(default_factory=list)


def anonymize_submission_id(raw_identifier: str) -> str:
    """Create a deterministic anonymous ID so personal names/IDs are not leaked."""
    if raw_identifier.startswith("anon-"):
        return raw_identifier
    digest = hashlib.sha256(raw_identifier.encode("utf-8")).hexdigest()[:8]
    return f"anon-{digest}"


def _is_learning_task_cell(text: str) -> bool:
    """Return True if a code cell is one of the preliminary tutorial exercises (PDF p.2-16)."""
    for pattern in HEADER_PATTERNS.values():
        if pattern.search(text):
            return False
    if any(sig in text for sig in LEARNING_TASK_SIGNATURES):
        return True
    # Also check for the tutorial's exact `scores = {"国語": 85` or `nums = [2, 7, 10`
    if ("国語" in text and "数学" in text and "理科" in text) or ("2, 7, 10, 15, 18, 21, 24" in text):
        return True
    if "評価" in text and "成績" in text and any(g in text for g in ('"S"', "'S'")) and "飲み物" not in text:
        return True
    return False


def _detect_assignment_from_text(text: str, heading: str = "") -> list[str]:
    """Identify which assignment(s) appear in a single code cell."""
    combined = f"{heading}\n{text}"
    explicit_hits: list[str] = []
    for aid, pattern in HEADER_PATTERNS.items():
        if pattern.search(combined):
            explicit_hits.append(aid)
    if explicit_hits:
        return explicit_hits

    if _is_learning_task_cell(text):
        return []

    # Heuristic fallback by code content keywords
    scores: dict[str, int] = {"VM": 0, "OX": 0, "RPS": 0}
    if any(k in combined for k in ("グー", "チョキ", "パー", "computer_hand")):
        scores["RPS"] += 3
    if "random" in combined and ("choice" in combined or "randint" in combined):
        scores["RPS"] += 2
    if any(k in combined for k in ("お釣り", "おつり", "投入", "飲み物", "ジュース", "コーラ", "お茶", "水", "コーヒー", "ミルクティー")):
        scores["VM"] += 3
    if any(k in combined for k in ("○", "〇", "◯", "×", "✕", "盤面", "マス", "ターン")) or (
        re.search(r"range\s*\(\s*9\s*\)", combined)
        or re.search(r"\[\s*\[.*\]\s*,\s*\[.*\]\s*,\s*\[.*\]\s*\]", combined)
    ):
        scores["OX"] += 3

    best_score = max(scores.values())
    if best_score == 0:
        return []
    return [aid for aid, sc in scores.items() if sc == best_score and sc >= 2]


def _split_combined_cell_by_headers(source: str) -> dict[str, str]:
    """If a student put multiple assignments into one cell with `#自動販売機` / `#○×ゲーム` headers, split them."""
    positions: list[tuple[int, str]] = []
    for aid, pattern in HEADER_PATTERNS.items():
        match = pattern.search(source)
        if match:
            positions.append((match.start(), aid))
    if len(positions) <= 1:
        return {}
    positions.sort(key=lambda item: item[0])
    segments: dict[str, str] = {}
    for idx, (start_pos, aid) in enumerate(positions):
        end_pos = positions[idx + 1][0] if idx + 1 < len(positions) else len(source)
        segments[aid] = source[start_pos:end_pos].strip()
    return segments


def parse_notebook(
    notebook_path: str | Path,
    submission_id: str | None = None,
    target_assignment: str | None = None,
) -> ParsedNotebook:
    """Parse an `.ipynb` file (or `.py` script) and extract code cells per assignment.

    Follows Pipeline Details (05):
    - Reads only `cell_type == "code"`, ignoring pre-existing outputs.
    - Detects Colab `%` / `!` magic commands without silently deleting them.
    - Maps code cells to VM / OX / RPS and checks cell-splitting compliance.
    """
    path = Path(notebook_path)
    sub_id = anonymize_submission_id(submission_id or path.stem)

    if path.suffix.lower() == ".py":
        raw_code = path.read_text(encoding="utf-8")
        raw_cells = [{"cell_type": "code", "source": [raw_code]}]
    else:
        nb_data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        raw_cells = nb_data.get("cells", [])

    parsed = ParsedNotebook(submission_id=sub_id, notebook_path=str(path))
    last_markdown = ""

    non_empty_code_cells: list[ExtractedCell] = []
    for idx, cell in enumerate(raw_cells):
        ctype = cell.get("cell_type")
        src_field = cell.get("source", [])
        source = "".join(src_field) if isinstance(src_field, list) else str(src_field)

        if ctype == "markdown":
            last_markdown = source.strip()
            continue
        if ctype != "code":
            continue

        stripped = source.strip()
        # Check if cell has only comments
        code_lines = [
            line for line in stripped.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        is_empty = len(code_lines) == 0
        has_magic = bool(MAGIC_OR_SHELL_RE.search(source))

        extracted = ExtractedCell(
            cell_index=idx,
            source=source,
            has_magic_or_shell=has_magic,
            is_empty=is_empty,
            preceding_markdown=last_markdown,
        )
        parsed.code_cells.append(extracted)
        if not is_empty:
            non_empty_code_cells.append(extracted)
        else:
            # Even if empty (only header comment like `#じゃんけんゲーム\n#以下解答`), detect header
            detected = _detect_assignment_from_text(source, last_markdown)
            if len(detected) == 1:
                extracted.assignment_id = detected[0]
        last_markdown = ""

    # Classify cells
    explicitly_assigned: set[str] = set()
    in_practice_section = False

    for cell in parsed.code_cells:
        if "練習用" in cell.preceding_markdown or "学習用" in cell.preceding_markdown:
            in_practice_section = True
        if "提出用" in cell.preceding_markdown or "提出課題" in cell.preceding_markdown:
            in_practice_section = False

        if cell.is_empty:
            continue

        has_explicit_header = any(
            pat.search(f"{cell.preceding_markdown}\n{cell.source}")
            for pat in HEADER_PATTERNS.values()
        )
        if in_practice_section and not has_explicit_header:
            continue

        detected = _detect_assignment_from_text(cell.source, cell.preceding_markdown)
        if len(detected) > 1:
            # Multiple assignments combined in one cell!
            parsed.cell_split_valid = False
            parsed.format_warnings.append(
                f"コードセル #{cell.cell_index} に複数の課題 ({', '.join(detected)}) がまとめられています（提出形式違反：コードセル分割指示）。"
            )
            split_map = _split_combined_cell_by_headers(cell.source)
            if split_map:
                for aid, seg_src in split_map.items():
                    parsed.assignment_sources[aid] = seg_src
                    parsed.assignment_cells.setdefault(aid, []).append(cell.cell_index)
                    parsed.has_magic_or_shell[aid] = bool(MAGIC_OR_SHELL_RE.search(seg_src))
                    explicitly_assigned.add(aid)
            else:
                for aid in detected:
                    parsed.assignment_sources[aid] = cell.source
                    parsed.assignment_cells.setdefault(aid, []).append(cell.cell_index)
                    parsed.has_magic_or_shell[aid] = cell.has_magic_or_shell
        elif len(detected) == 1:
            aid = detected[0]
            # If this assignment was already matched by an explicit header, ignore later unheadered heuristic cells
            if aid in explicitly_assigned and not has_explicit_header:
                continue
            cell.assignment_id = aid
            if has_explicit_header:
                explicitly_assigned.add(aid)
            if aid in parsed.assignment_sources:
                if "input(" in parsed.assignment_sources[aid] and "input(" in cell.source:
                    parsed.assignment_sources[aid] = cell.source
                else:
                    parsed.assignment_sources[aid] += "\n\n" + cell.source
            else:
                parsed.assignment_sources[aid] = cell.source
            parsed.assignment_cells.setdefault(aid, []).append(cell.cell_index)
            parsed.has_magic_or_shell[aid] = (
                parsed.has_magic_or_shell.get(aid, False) or cell.has_magic_or_shell
            )
        else:
            if not _is_learning_task_cell(cell.source) and not in_practice_section:
                parsed.unclassified_cells.append(cell.cell_index)

    # Fallback: if target_assignment is explicitly specified and only 1 non-empty cell exists
    if (
        target_assignment
        and target_assignment not in parsed.assignment_sources
        and len(non_empty_code_cells) == 1
    ):
        only_cell = non_empty_code_cells[0]
        only_cell.assignment_id = target_assignment
        parsed.assignment_sources[target_assignment] = only_cell.source
        parsed.assignment_cells[target_assignment] = [only_cell.cell_index]
        parsed.has_magic_or_shell[target_assignment] = only_cell.has_magic_or_shell
        if only_cell.cell_index in parsed.unclassified_cells:
            parsed.unclassified_cells.remove(only_cell.cell_index)

    # Fallback: if there are exactly 3 non-empty cells in standard order [VM, OX, RPS] and some were unclassified
    if not parsed.assignment_sources and len(non_empty_code_cells) == 3:
        for aid, cell in zip(["VM", "OX", "RPS"], non_empty_code_cells):
            cell.assignment_id = aid
            parsed.assignment_sources[aid] = cell.source
            parsed.assignment_cells[aid] = [cell.cell_index]
            parsed.has_magic_or_shell[aid] = cell.has_magic_or_shell
        parsed.unclassified_cells.clear()
        parsed.format_warnings.append("セル見出しコメントがないため、セル順序（自販機→○×→じゃんけん）で課題を推定しました。")

    return parsed

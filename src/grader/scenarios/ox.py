"""Interactive test scenarios for Assignment B: ○×ゲーム (OX)."""
from __future__ import annotations

from typing import Any
from grader.sandbox_runner import SandboxRunner, SandboxTrace
from grader.schemas import TestEvidence
from grader.static_checks import StaticAnalysisResult


# 9-move draw sequence on 0..8 board: guaranteed no 3-in-a-row at any step
DRAW_MOVES_0_8: list[int] = [0, 1, 2, 4, 3, 6, 5, 8, 7]

ALL_INPUT_STYLES: list[str] = [
    "single_0_8",
    "single_1_9",
    "two_inputs_0_2",
    "two_inputs_1_3",
    "split_0_2",
    "split_1_3",
]

FIRST_SYMBOLS = {"○", "〇", "◯", "⚪", "O", "o"}
SECOND_SYMBOLS = {"×", "✕", "✖", "✗", "X", "x"}
ALL_OX_SYMBOLS = FIRST_SYMBOLS | SECOND_SYMBOLS


def _encode_moves(cell_indices_0_8: list[int], style: str) -> list[str]:
    """Convert 0..8 flat indices into the input strings expected by the given style."""
    inputs: list[str] = []
    for idx in cell_indices_0_8:
        r, c = divmod(idx, 3)
        if style == "single_0_8":
            inputs.append(str(idx))
        elif style == "single_1_9":
            inputs.append(str(idx + 1))
        elif style == "two_inputs_0_2":
            inputs.extend([str(r), str(c)])
        elif style == "two_inputs_1_3":
            inputs.extend([str(r + 1), str(c + 1)])
        elif style == "split_0_2":
            inputs.append(f"{r} {c}")
        elif style == "split_1_3":
            inputs.append(f"{r + 1} {c + 1}")
        else:
            inputs.append(str(idx))
    return inputs


def _encode_out_of_bounds(style: str) -> list[str]:
    if style == "single_0_8":
        return ["9"]
    if style == "single_1_9":
        return ["10"]
    if style == "two_inputs_0_2":
        return ["3", "3"]
    if style == "two_inputs_1_3":
        return ["4", "4"]
    if style == "split_0_2":
        return ["3 3"]
    if style == "split_1_3":
        return ["4 4"]
    return ["99"]


def _extract_flat_board(trace: SandboxTrace) -> list[str] | None:
    """Extract a 9-element list of cell values from runtime lists/dicts if present."""
    # Check 1D or 2D lists in runtime_lists
    for _, lst in trace.runtime_lists.items():
        if len(lst) == 9 and not any(isinstance(x, (list, dict)) for x in lst):
            return [str(x) for x in lst]
        if len(lst) == 3 and all(isinstance(row, list) and len(row) == 3 for row in lst):
            flat: list[str] = []
            for row in lst:
                flat.extend(str(x) for x in row)
            return flat
    # Check 9-key dict in runtime_dicts
    for _, dct in trace.runtime_dicts.items():
        if len(dct) == 9:
            # Sort keys naturally
            return [str(dct[k]) for k in sorted(dct.keys())]
    return None


def _count_marks_in_board(flat_board: list[str] | None, stdout_text: str) -> tuple[int, int]:
    """Return (first_player_mark_count, second_player_mark_count)."""
    if flat_board is not None:
        c1 = sum(1 for cell in flat_board if any(s in cell for s in FIRST_SYMBOLS))
        c2 = sum(1 for cell in flat_board if any(s in cell for s in SECOND_SYMBOLS))
        return c1, c2
    # Fallback to counting symbols in the last few lines of stdout
    tail = "\n".join(stdout_text.strip().splitlines()[-6:])
    c1 = sum(tail.count(s) for s in FIRST_SYMBOLS)
    c2 = sum(tail.count(s) for s in SECOND_SYMBOLS)
    return c1, c2


def _has_board_output(chunk: str) -> bool:
    """Check if an output chunk between inputs contains a printed board."""
    if not chunk.strip():
        return False
    # Remove echoed input lines or simple prompt lines if needed
    lines = [line.strip() for line in chunk.splitlines() if line.strip()]
    if not lines:
        return False
    # A board print typically either has >=2 lines or list/grid brackets or multiple cells/symbols
    joined = "\n".join(lines)
    if any(s in joined for s in ALL_OX_SYMBOLS):
        return True
    if "[" in joined and "]" in joined:
        return True
    if "|" in joined or "-" in joined or "＋" in joined or "+" in joined:
        return True
    if len(lines) >= 3:
        return True
    return False


def _select_working_style(
    source: str,
    preferred_style: str,
    runner: SandboxRunner,
) -> tuple[str, SandboxTrace]:
    """Run the 9-move draw sequence using the preferred input style, falling back to alternatives if needed."""
    candidate_Order = [preferred_style] + [s for s in ALL_INPUT_STYLES if s != preferred_style]
    best_style = preferred_style
    best_trace: SandboxTrace | None = None
    best_marks = -1

    for style in candidate_Order:
        inputs = _encode_moves(DRAW_MOVES_0_8, style)
        trace = runner.run(source, inputs=inputs)
        if trace.status == "timeout" and trace.inputs_consumed == 0:
            return style, trace
        flat = _extract_flat_board(trace)
        c1, c2 = _count_marks_in_board(flat, trace.stdout_full)
        total_marks = c1 + c2
        if trace.status == "completed" and total_marks == 9:
            return style, trace
        if trace.status in ("completed", "input_exhausted") and total_marks > best_marks:
            best_marks = total_marks
            best_style = style
            best_trace = trace
        elif best_trace is None:
            best_trace = trace

    return best_style, best_trace  # type: ignore[return-value]


def run_ox_scenarios(
    source: str,
    static_res: StaticAnalysisResult,
    runner: SandboxRunner,
) -> list[TestEvidence]:
    """Execute dynamic test scenarios for ○×ゲーム (OX-01 to OX-05)."""
    evidences: list[TestEvidence] = []

    if not static_res.syntax_valid:
        evidences.append(
            TestEvidence(
                case_id="OX-T00",
                criterion_id="OX-01",
                input_trace=[],
                expected="構文エラーなく実行可能であること",
                observed=f"SyntaxError: {static_res.syntax_error}",
                outcome="fail",
                error=static_res.syntax_error,
                root_cause_hint="syntax_error",
            )
        )
        return evidences

    style, base_trace = _select_working_style(source, static_res.ox_input_style, runner)
    base_inputs = _encode_moves(DRAW_MOVES_0_8, style)

    if base_trace.status == "timeout" and base_trace.inputs_consumed == 0:
        evidences.append(
            TestEvidence(
                case_id="OX-T01",
                criterion_id="OX-03",
                input_trace=base_inputs,
                expected="入力を受け付けてループが進行・終了すること",
                observed=f"入力受付前にタイムアウト発生 ({base_trace.exception_message})",
                outcome="fail",
                error=base_trace.exception_message,
                root_cause_hint="runtime_crash",
            )
        )
        return evidences

    flat_board = _extract_flat_board(base_trace)
    c1, c2 = _count_marks_in_board(flat_board, base_trace.stdout_full)
    inputs_per_move = 2 if style.startswith("two_inputs") else 1

    # --- OX-T01: OX-01 (3x3 board structure) ---
    board_ok = (flat_board is not None and len(flat_board) == 9) or (c1 + c2 >= 6)
    if base_trace.status == "runtime_error" and (c1 + c2 <= 1):
        evidences.append(
            TestEvidence(
                case_id="OX-T01",
                criterion_id="OX-01",
                input_trace=base_inputs,
                expected="3×3（9マス）の盤面が生成され動作すること",
                observed=f"実行時エラーにより盤面不成立 ({base_trace.exception_type}: {base_trace.exception_message})",
                outcome="fail",
                error=f"{base_trace.exception_type}: {base_trace.exception_message}",
                root_cause_hint="runtime_crash",
            )
        )
        return evidences
    elif board_ok:
        evidences.append(
            TestEvidence(
                case_id="OX-T01",
                criterion_id="OX-01",
                input_trace=base_inputs[: inputs_per_move * 3],
                expected="3×3のマスを持つ盤面が成立している（1次元・2次元・辞書いずれも可）",
                observed=f"3×3盤面成立を確認（構造: {static_res.ox_board_representation}, 入力方式: {style}）",
                outcome="pass",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="OX-T01",
                criterion_id="OX-01",
                input_trace=base_inputs,
                expected="3×3のマスを持つ盤面が成立している",
                observed=f"9マスの盤面状態を確認できず（検出マーク数: ○={c1}, ×={c2}）",
                outcome="uncertain" if base_trace.status == "input_exhausted" else "fail",
                root_cause_hint="board_structure_invalid",
            )
        )

    # --- OX-T02: OX-02 (Alternating ○ and ×) ---
    if c1 >= 2 and c2 >= 2 and abs(c1 - c2) <= 1:
        evidences.append(
            TestEvidence(
                case_id="OX-T02",
                criterion_id="OX-02",
                input_trace=base_inputs,
                expected="「○」と「×」が交互に入力される（9手完走時に5個と4個）",
                observed=f"交互入力を確認（先手マーク={c1}個, 後手マーク={c2}個）",
                outcome="pass",
            )
        )
    elif (c1 > 0 and c2 == 0) or (c2 > 0 and c1 == 0):
        only_sym = "○" if c1 > 0 else "×"
        evidences.append(
            TestEvidence(
                case_id="OX-T02",
                criterion_id="OX-02",
                input_trace=base_inputs,
                expected="「○」と「×」を交互に入力できる",
                observed=f"{only_sym}しか入力されない（先手マーク={c1}個, 後手マーク={c2}個）",
                outcome="fail",
                root_cause_hint="single_mark_only",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="OX-T02",
                criterion_id="OX-02",
                input_trace=base_inputs,
                expected="「○」と「×」を交互に入力できる",
                observed=f"交互入力が成立していない（先手マーク={c1}個, 後手マーク={c2}個, status={base_trace.status}）",
                outcome="fail" if base_trace.status != "timeout" else "uncertain",
                root_cause_hint="turn_alternation_broken",
            )
        )

    # --- OX-T03: OX-03 (Loop repeats until all 9 cells are filled, then terminates) ---
    total_filled = c1 + c2
    if base_trace.status == "completed" and total_filled == 9:
        evidences.append(
            TestEvidence(
                case_id="OX-T03",
                criterion_id="OX-03",
                input_trace=base_inputs,
                expected="全9マスが埋まるまでループし、9マス埋まった時点で正常終了する",
                observed="9手完走し全9マスが埋まってループが正常終了した",
                outcome="pass",
            )
        )
    elif base_trace.status in ("input_exhausted", "timeout") and total_filled == 9:
        evidences.append(
            TestEvidence(
                case_id="OX-T03",
                criterion_id="OX-03",
                input_trace=base_inputs,
                expected="全9マスが埋まった時点でループを終了する",
                observed="全9マスが埋まった後も10手目の入力を要求し続け、ループが終わらない",
                outcome="fail",
                sub_rule="loop_does_not_terminate",
                root_cause_hint="ox_infinite_loop",
            )
        )
    elif total_filled < 9:
        evidences.append(
            TestEvidence(
                case_id="OX-T03",
                criterion_id="OX-03",
                input_trace=base_inputs,
                expected="全9マスが埋まるまでループで入力を繰り返す",
                observed=f"全9マスを埋めることができずに終了または停止した（埋まったマス数: {total_filled}/9, status={base_trace.status}）",
                outcome="fail",
                sub_rule="cannot_fill_all_9_cells",
                root_cause_hint="ox_incomplete_9_moves",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="OX-T03",
                criterion_id="OX-03",
                input_trace=base_inputs,
                expected="全9マスが埋まるまでループで入力を繰り返す",
                observed=f"ループ終了状態異常 (status={base_trace.status}, filled={total_filled})",
                outcome="fail",
                sub_rule="loop_does_not_terminate",
                root_cause_hint="ox_loop_termination",
            )
        )

    # --- OX-T04: OX-04 (Duplicate occupied cell re-input test) ---
    # Move 1 plays at DRAW_MOVES_0_8[0] (cell 0). Then Move 2 tries cell 0 again, then plays remaining 8 moves.
    dup_moves = [DRAW_MOVES_0_8[0], DRAW_MOVES_0_8[0]] + DRAW_MOVES_0_8[1:]
    dup_inputs = _encode_moves(dup_moves, style)
    dup_trace = runner.run(source, inputs=dup_inputs, timeout=4.0)
    dup_board = _extract_flat_board(dup_trace)
    dc1, dc2 = _count_marks_in_board(dup_board, dup_trace.stdout_full)

    # Check if cell 0 was overwritten by second player
    cell0_overwritten = False
    if dup_board is not None and len(dup_board) == 9:
        if flat_board is not None and len(flat_board) == 9 and (c1 > 0 and c2 > 0):
            # Compare against the first player's mark at cell 0 from base_trace
            if dup_board[DRAW_MOVES_0_8[0]] != flat_board[DRAW_MOVES_0_8[0]]:
                cell0_overwritten = True
        elif c1 > 0 and c2 == 0:
            # When only FIRST_SYMBOLS are ever placed, check via consumed count below
            cell0_overwritten = False
        elif c1 > 0:
            cell0_val = dup_board[DRAW_MOVES_0_8[0]]
            if any(s in cell0_val for s in SECOND_SYMBOLS):
                cell0_overwritten = True

    expected_base_filled = total_filled if total_filled >= 4 else 9
    expected_dup_consumed = (
        base_trace.inputs_consumed + inputs_per_move
        if base_trace.inputs_consumed >= 4 * inputs_per_move
        else len(dup_inputs)
    )
    if (
        not cell0_overwritten
        and dup_trace.inputs_consumed == expected_dup_consumed
        and (dc1 + dc2 == expected_base_filled)
        and dup_trace.status != "runtime_error"
    ):
        evidences.append(
            TestEvidence(
                case_id="OX-T04",
                criterion_id="OX-04",
                input_trace=dup_inputs,
                expected="すでに埋まっているマスを指定した際、上書きせず再入力を求める",
                observed="使用済みマスの再指定を拒否して再入力を受け付け、上書きせず進行した",
                outcome="pass",
            )
        )
    else:
        reason_obs = (
            "すでに埋まっているマスを上書きしてしまった"
            if cell0_overwritten
            else f"すでに埋まっている場所を選択すると再入力にならず挙動がおかしくなる (consumed={dup_trace.inputs_consumed}/{expected_dup_consumed}, filled={dc1+dc2}/{expected_base_filled})"
        )
        evidences.append(
            TestEvidence(
                case_id="OX-T04",
                criterion_id="OX-04",
                input_trace=dup_inputs,
                expected="埋まっているマスの指定時に上書きせず再入力を求める",
                observed=reason_obs,
                outcome="fail",
                sub_rule="overwrite_occupied_cell",
                root_cause_hint="ox_occupied_or_bounds_check",
            )
        )

    # --- OX-T05: OX-04 (Out-of-bounds input re-input test) ---
    oob_prefix = _encode_out_of_bounds(style)
    oob_inputs = oob_prefix + base_inputs
    oob_trace = runner.run(source, inputs=oob_inputs, timeout=4.0)
    oob_board = _extract_flat_board(oob_trace)
    oc1, oc2 = _count_marks_in_board(oob_board, oob_trace.stdout_full)
    expected_oob_consumed = (
        base_trace.inputs_consumed + len(oob_prefix)
        if base_trace.inputs_consumed >= 4 * inputs_per_move
        else len(oob_inputs)
    )

    if (
        oob_trace.status != "runtime_error"
        and oob_trace.inputs_consumed == expected_oob_consumed
        and (oc1 + oc2 == expected_base_filled)
    ):
        evidences.append(
            TestEvidence(
                case_id="OX-T05",
                criterion_id="OX-04",
                input_trace=oob_inputs,
                expected="範囲外の指定時にエラー停止せず再入力を求める",
                observed="範囲外入力を拒否して再入力を受け付けた",
                outcome="pass",
            )
        )
    else:
        err_detail = (
            f"{oob_trace.exception_type}: {oob_trace.exception_message}"
            if oob_trace.status == "runtime_error"
            else f"status={oob_trace.status}, consumed={oob_trace.inputs_consumed}/{len(oob_inputs)}"
        )
        evidences.append(
            TestEvidence(
                case_id="OX-T05",
                criterion_id="OX-04",
                input_trace=oob_inputs,
                expected="範囲外の指定時にエラー停止せず再入力を求める",
                observed=f"範囲外入力時にエラーまたは再入力不備 ({err_detail})",
                outcome="fail",
                error=oob_trace.exception_message,
                sub_rule="out_of_bounds_error",
                root_cause_hint="ox_occupied_or_bounds_check",
            )
        )

    # --- OX-T06: OX-05 (Display board after every move, including the final 9th move) ---
    # step_outputs[0] is before 1st input.
    # For each move m (1..9), the output right after move m's last input is at index `m * inputs_per_move`.
    move_output_indices = [m * inputs_per_move for m in range(1, 10)]
    available_move_outputs = [
        base_trace.step_outputs[idx]
        for idx in move_output_indices
        if idx < len(base_trace.step_outputs)
    ]

    if len(available_move_outputs) >= 9:
        intermediate_has_board = [_has_board_output(chunk) for chunk in available_move_outputs[:8]]
        final_has_board = _has_board_output(available_move_outputs[8])
        initial_has_board = _has_board_output(base_trace.step_outputs[0]) if base_trace.step_outputs else False

        if all(intermediate_has_board) and final_has_board:
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="各手の入力後および最終手（9手目）入力後に盤面を表示する",
                    observed="1手目〜9手目すべての入力後に盤面が表示されている",
                    outcome="pass",
                )
            )
        elif all(intermediate_has_board) and not final_has_board and initial_has_board:
            # Classic bug: board printed at top of loop before input(), so final board after 9th move is missing!
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="最終手（9手目）の入力後にも完成した盤面を表示する",
                    observed="ループ先頭（入力前）でのみ盤面を表示しており、最後に盤面表示がない",
                    outcome="fail",
                    sub_rule="missing_final_board",
                    root_cause_hint="ox_missing_final_board",
                )
            )
        elif sum(intermediate_has_board) >= 3 and not all(intermediate_has_board):
            # e.g., displays board after X's move but not after O's move ("oの入力後に表示がない")
            missing_turns = [i + 1 for i, ok in enumerate(intermediate_has_board) if not ok]
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="すべての手番（○・×両方）の入力後に盤面を表示する",
                    observed=f"特定の手番（{missing_turns}手目）の入力後に盤面表示がない",
                    outcome="fail",
                    sub_rule="missing_turn_board",
                    root_cause_hint="ox_missing_turn_board",
                )
            )
        else:
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="入力のたびに盤面を表示する",
                    observed="入力ごとの盤面表示が確認できない",
                    outcome="fail",
                    sub_rule="no_board_displayed",
                    root_cause_hint="ox_no_board_display",
                )
            )
    else:
        executed_flags = [_has_board_output(c) for c in available_move_outputs]
        if executed_flags and all(executed_flags):
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="入力のたびに盤面を表示する",
                    observed="実行された各手番での盤面表示を確認",
                    outcome="pass",
                )
            )
        elif executed_flags and any(executed_flags):
            missing_turns = [i + 1 for i, ok in enumerate(executed_flags) if not ok]
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="すべての手番（○・×両方）の入力後に盤面を表示する",
                    observed=f"特定の手番（{missing_turns}手目）の入力後に盤面表示がない",
                    outcome="fail",
                    sub_rule="missing_turn_board",
                    root_cause_hint="ox_missing_turn_board",
                )
            )
        else:
            evidences.append(
                TestEvidence(
                    case_id="OX-T06",
                    criterion_id="OX-05",
                    input_trace=base_inputs,
                    expected="入力のたびに盤面を表示する",
                    observed="入力後の盤面表示が欠落している",
                    outcome="fail",
                    sub_rule="no_board_displayed",
                    root_cause_hint="ox_no_board_display",
                )
            )

    return evidences

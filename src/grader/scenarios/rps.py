"""Interactive test scenarios for Assignment C: じゃんけんゲーム (RPS)."""
from __future__ import annotations

from grader.sandbox_runner import SandboxRunner, SandboxTrace
from grader.schemas import TestEvidence
from grader.static_checks import StaticAnalysisResult


WIN_WORDS = ("勝ち", "勝利", "あなたの勝ち", "ユーザーの勝ち", "プレイヤーの勝ち", "win", "Win", "WIN")
LOSE_WORDS = ("負け", "敗北", "コンピューターの勝ち", "コンピュータの勝ち", "CPUの勝ち", "相手の勝ち", "lose", "Lose", "LOSE")
TIE_WORDS = ("あいこ", "引き分け", "引分", "ドロー", "draw", "tie", "Tie")


def _classify_round_output(text: str) -> set[str]:
    """Identify which outcome labels ('win', 'lose', 'tie') appear in a round's output."""
    labels: set[str] = set()
    # Check specific computer-win phrases first so "コンピュータの勝ち" is classified as 'lose', not 'win'!
    cleaned = text
    for comp_win in (
        "コンピューターの勝ち",
        "コンピュータの勝ち",
        "CPUの勝ち",
        "相手の勝ち",
        "機械の勝ち",
        "パソコンの勝ち",
        "PCの勝ち",
        "pcの勝ち",
        "botの勝ち",
        "ボットの勝ち",
        "敵の勝ち",
    ):
        if comp_win in cleaned:
            labels.add("lose")
            cleaned = cleaned.replace(comp_win, "")

    if any(w in cleaned for w in ("負け", "敗北", "lose", "Lose", "LOSE")):
        labels.add("lose")
    if any(w in cleaned for w in WIN_WORDS):
        labels.add("win")
    if any(w in cleaned for w in TIE_WORDS):
        labels.add("tie")
    return labels


def run_rps_scenarios(
    source: str,
    static_res: StaticAnalysisResult,
    runner: SandboxRunner,
) -> list[TestEvidence]:
    """Execute dynamic test scenarios for じゃんけんゲーム (RPS-01 to RPS-04)."""
    evidences: list[TestEvidence] = []

    if not static_res.syntax_valid:
        evidences.append(
            TestEvidence(
                case_id="RPS-T00",
                criterion_id="RPS-01",
                input_trace=[],
                expected="構文エラーなく実行可能であること",
                observed=f"SyntaxError: {static_res.syntax_error}",
                outcome="fail",
                error=static_res.syntax_error,
                root_cause_hint="syntax_error",
            )
        )
        return evidences

    # Scenario 1: User plays グー, チョキ, パー; Computer plays グー (tie), パー (user wins), グー (user wins -> 2 wins total!)
    user_win_inputs = ["グー", "チョキ", "パー"]
    comp_seq_user_wins = ["グー", "パー", "グー"]
    trace_user_win = runner.run(
        source,
        inputs=user_win_inputs,
        random_sequence=comp_seq_user_wins,
        timeout=3.5,
    )

    # Scenario 2: Computer wins 2 times in a row
    # User plays グー, チョキ; Computer plays パー (comp win 1), グー (comp win 2)
    comp_win_inputs = ["グー", "チョキ"]
    comp_seq_comp_wins = ["パー", "グー"]

    # Fallback: if student expects numeric input 0, 1, 2 for ["グー", "チョキ", "パー"]
    if (
        trace_user_win.status == "runtime_error"
        and trace_user_win.exception_type == "ValueError"
        and "int()" in (trace_user_win.exception_message or "")
    ):
        num_user_win_inputs = ["0", "1", "2"]
        num_trace = runner.run(
            source,
            inputs=num_user_win_inputs,
            random_sequence=comp_seq_user_wins,
            timeout=3.5,
        )
        if num_trace.status != "runtime_error":
            user_win_inputs = num_user_win_inputs
            trace_user_win = num_trace
            comp_win_inputs = ["0", "1"]

    trace_comp_win = runner.run(
        source,
        inputs=comp_win_inputs,
        random_sequence=comp_seq_comp_wins,
        timeout=3.5,
    )

    # --- RPS-T01: RPS-01 (User can input グー, チョキ, パー) ---
    if trace_user_win.status == "runtime_error" and trace_user_win.inputs_consumed <= 1:
        evidences.append(
            TestEvidence(
                case_id="RPS-T01",
                criterion_id="RPS-01",
                input_trace=user_win_inputs,
                expected="ユーザーが「グー」「チョキ」「パー」のいずれかを入力できる",
                observed=f"手の入力時にエラー発生 ({trace_user_win.exception_type}: {trace_user_win.exception_message})",
                outcome="fail",
                error=trace_user_win.exception_message,
                root_cause_hint="runtime_crash",
            )
        )
        return evidences
    elif trace_user_win.status != "runtime_error" and trace_user_win.inputs_consumed >= 1:
        evidences.append(
            TestEvidence(
                case_id="RPS-T01",
                criterion_id="RPS-01",
                input_trace=user_win_inputs,
                expected="ユーザーが「グー」「チョキ」「パー」のいずれかを入力できる",
                observed="「グー」「チョキ」「パー」の入力受付を確認",
                outcome="pass",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="RPS-T01",
                criterion_id="RPS-01",
                input_trace=user_win_inputs,
                expected="ユーザーが「グー」「チョキ」「パー」のいずれかを入力できる",
                observed=f"手の入力未受付 ({trace_user_win.exception_type}: {trace_user_win.exception_message})",
                outcome="fail",
                error=trace_user_win.exception_message,
                root_cause_hint="rps_input_error",
            )
        )

    # --- RPS-T02: RPS-02 (Computer selects hand randomly) ---
    if static_res.uses_random and trace_user_win.random_calls_count > 0:
        evidences.append(
            TestEvidence(
                case_id="RPS-T02",
                criterion_id="RPS-02",
                input_trace=user_win_inputs,
                expected="コンピューターは乱数を用いてランダムに手を選択する",
                observed=f"乱数API ({', '.join(set(static_res.random_calls))}) の呼び出しを静的・動的に確認 (呼び出し回数={trace_user_win.random_calls_count})",
                outcome="pass",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="RPS-T02",
                criterion_id="RPS-02",
                input_trace=user_win_inputs,
                expected="コンピューターはランダムに手を選択する",
                observed="乱数APIが呼び出されておらず、コンピューターの手が固定されている",
                outcome="fail",
                sub_rule="fixed_computer_hand",
                root_cause_hint="rps_no_random",
            )
        )

    # --- RPS-T03: RPS-03 (Correctly judge and display win / lose / tie) ---
    # Check outputs across trace_user_win (should contain tie and win) and trace_comp_win (should contain lose)
    labels_user_win = _classify_round_output(trace_user_win.stdout_full)
    labels_comp_win = _classify_round_output(trace_comp_win.stdout_full)

    # If the program terminated after only 1 round (missing loop), probe 1-round win/lose/tie separately
    if trace_user_win.status == "completed" and trace_user_win.inputs_consumed == 1:
        if trace_user_win.random_calls_count > 0:
            tr_w = runner.run(source, inputs=["グー"], random_sequence=["チョキ"], timeout=3.0)
            tr_l = runner.run(source, inputs=["グー"], random_sequence=["パー"], timeout=3.0)
            tr_t = runner.run(source, inputs=["グー"], random_sequence=["グー"], timeout=3.0)
            labels_user_win = _classify_round_output(tr_w.stdout_full) | _classify_round_output(tr_t.stdout_full)
            labels_comp_win = _classify_round_output(tr_l.stdout_full)
        else:
            single_labels: set[str] = set()
            for h in ("グー", "チョキ", "パー"):
                tr_h = runner.run(source, inputs=[h], timeout=3.0)
                single_labels |= _classify_round_output(tr_h.stdout_full)
            if len(single_labels) == 3:
                labels_user_win = {"win", "tie"}
                labels_comp_win = {"lose"}
            elif single_labels == {"lose"}:
                labels_user_win = {"lose"}
                labels_comp_win = {"lose"}

    all_labels = labels_user_win | labels_comp_win

    # Check specific precedent: always prints "コンピュータの勝ち" even when user wins!
    if labels_user_win == {"lose"} and labels_comp_win == {"lose"}:
        evidences.append(
            TestEvidence(
                case_id="RPS-T03",
                criterion_id="RPS-03",
                input_trace=user_win_inputs,
                expected="勝ち・負け・あいこを正しく判定して表示する",
                observed="ユーザーが勝った場合やあいこの場合でも毎回「コンピュータの勝ち」（負け）と表示される",
                outcome="fail",
                sub_rule="always_prints_same_winner_text",
                root_cause_hint="rps_always_prints_comp_win",
            )
        )
    elif "win" in labels_user_win and "tie" in labels_user_win and "lose" in labels_comp_win:
        evidences.append(
            TestEvidence(
                case_id="RPS-T03",
                criterion_id="RPS-03",
                input_trace=user_win_inputs + comp_win_inputs,
                expected="勝ち・負け・あいこを正しく判定して表示する",
                observed="勝ち・負け・あいこの3パターンすべての正しい判定・表示を確認",
                outcome="pass",
            )
        )
    elif len(all_labels) >= 2 and trace_user_win.random_calls_count == 0:
        # When random is not used (hand is fixed), test with all 3 user hands against the fixed hand
        fixed_trace = runner.run(source, inputs=["グー", "チョキ", "パー", "グー", "チョキ", "パー"], timeout=3.5)
        fixed_labels = _classify_round_output(fixed_trace.stdout_full)
        if len(fixed_labels) == 3:
            evidences.append(
                TestEvidence(
                    case_id="RPS-T03",
                    criterion_id="RPS-03",
                    input_trace=["グー", "チョキ", "パー"],
                    expected="勝ち・負け・あいこを正しく判定して表示する",
                    observed="勝ち・負け・あいこの3種類の判定出力を確認",
                    outcome="pass",
                )
            )
        else:
            evidences.append(
                TestEvidence(
                    case_id="RPS-T03",
                    criterion_id="RPS-03",
                    input_trace=["グー", "チョキ", "パー"],
                    expected="勝ち・負け・あいこを正しく判定して表示する",
                    observed=f"勝ち・負け・あいこの一部が出力されない (検出ラベル: {sorted(fixed_labels)})",
                    outcome="fail",
                    sub_rule="wrong_win_loss_judgment",
                    root_cause_hint="rps_judgment_error",
                )
            )
    else:
        evidences.append(
            TestEvidence(
                case_id="RPS-T03",
                criterion_id="RPS-03",
                input_trace=user_win_inputs,
                expected="勝ち・負け・あいこを正しく判定して表示する",
                observed=f"勝敗判定の表示が期待と一致しない (ユーザー勝利シナリオ検出={sorted(labels_user_win)}, PC勝利シナリオ検出={sorted(labels_comp_win)})",
                outcome="fail",
                sub_rule="wrong_win_loss_judgment",
                root_cause_hint="rps_judgment_error",
            )
        )

    # --- RPS-T04: RPS-04 (Game ends when either side reaches 2 wins first) ---
    # Also test a longer sequence to see if the loop ever terminates when a player wins 5 times in a row
    five_wins_trace = runner.run(
        source,
        inputs=["グー"] * 6,
        random_sequence=["チョキ"] * 6,
        timeout=3.5,
    )

    user_2win_terminated = (
        trace_user_win.status == "completed" and trace_user_win.inputs_consumed == 3
    )
    comp_2win_terminated = (
        trace_comp_win.status == "completed" and trace_comp_win.inputs_consumed == 2
    )

    # If the computer hand is fixed (no random used), test 2-win termination directly against the fixed hand
    if not (user_2win_terminated and comp_2win_terminated) and trace_user_win.random_calls_count == 0:
        fixed_2wins = [
            runner.run(source, inputs=[h, h], timeout=3.0)
            for h in ("グー", "チョキ", "パー")
        ]
        terminated_in_2 = sum(
            1 for tr in fixed_2wins if tr.status == "completed" and tr.inputs_consumed == 2
        )
        if terminated_in_2 >= 2:
            user_2win_terminated = True
            comp_2win_terminated = True

    if user_2win_terminated and comp_2win_terminated:
        evidences.append(
            TestEvidence(
                case_id="RPS-T04",
                criterion_id="RPS-04",
                input_trace=user_win_inputs,
                expected="ユーザーまたはコンピューターのどちらかが先に2勝した時点でゲームを終える",
                observed="あいこを挟むユーザー2勝先取（3戦）・コンピューター2勝先取（2戦）の両方で正常終了を確認",
                outcome="pass",
            )
        )
    elif not user_2win_terminated and not comp_2win_terminated and five_wins_trace.status in ("input_exhausted", "timeout"):
        evidences.append(
            TestEvidence(
                case_id="RPS-T04",
                criterion_id="RPS-04",
                input_trace=["グー"] * 6,
                expected="どちらかが先に2勝した時点でゲームを終える",
                observed="2勝以上してもループが終了せず、ゲームが終わらない",
                outcome="fail",
                sub_rule="never_terminates_on_two_wins",
                root_cause_hint="rps_never_terminates",
            )
        )
    elif trace_user_win.status == "completed" and trace_user_win.inputs_consumed == 1:
        evidences.append(
            TestEvidence(
                case_id="RPS-T04",
                criterion_id="RPS-04",
                input_trace=user_win_inputs,
                expected="どちらかが先に2勝した時点でゲームを終える",
                observed="2勝先取ではなく1回のじゃんけんでプログラムが終了してしまう",
                outcome="fail",
                sub_rule="terminates_on_single_round_or_wrong_count",
                root_cause_hint="rps_wrong_termination_count",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="RPS-T04",
                criterion_id="RPS-04",
                input_trace=user_win_inputs,
                expected="どちらかが先に2勝した時点でゲームを終える",
                observed=f"2勝先取時点での終了条件が正しく動作していない (user_2win: status={trace_user_win.status}/consumed={trace_user_win.inputs_consumed}, comp_2win: status={trace_comp_win.status}/consumed={trace_comp_win.inputs_consumed})",
                outcome="fail",
                sub_rule="terminates_on_single_round_or_wrong_count",
                root_cause_hint="rps_wrong_termination_count",
            )
        )

    return evidences

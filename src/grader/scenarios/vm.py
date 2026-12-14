"""Interactive test scenarios for Assignment A: 自動販売機 (VM)."""
from __future__ import annotations

from typing import Any
from grader.sandbox_runner import SandboxRunner, SandboxTrace
from grader.schemas import TestEvidence
from grader.static_checks import StaticAnalysisResult


DEFAULT_FALLBACK_DRINKS: dict[str, int] = {
    "コーラ": 120,
    "お茶": 100,
    "水": 80,
    "コーヒー": 150,
}

CANNOT_BUY_KEYWORDS = (
    "不足",
    "足りません",
    "足りない",
    "買えません",
    "購入できません",
    "購入不可",
    "できません",
    "高い",
    "エラー",
    "不可",
)


def _find_drink_dict_in_trace(trace: SandboxTrace) -> dict[str, int] | None:
    """Inspect runtime dicts captured from student globals for a 4-drink dictionary."""
    best: dict[str, int] | None = None
    for _, dct in trace.runtime_dicts.items():
        valid_items = {
            str(k): int(v)
            for k, v in dct.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and 10 <= int(v) <= 10000
        }
        if len(valid_items) == 4:
            return valid_items
        if len(valid_items) >= 2 and (best is None or len(valid_items) > len(best)):
            best = valid_items
    return best


def _build_vm_inputs(order: str, money: str, drinks: list[str]) -> list[str]:
    """Build input sequence according to whether money or drink is requested first."""
    if order == "drink_first":
        return drinks + [money]
    return [money] + drinks


def _probe_vm_order_and_drinks(
    source: str,
    static_res: StaticAnalysisResult,
    runner: SandboxRunner,
) -> tuple[str, dict[str, int], SandboxTrace]:
    """Determine the student's drink menu and input order (money_first vs drink_first)."""
    drinks_map = dict(static_res.detected_drinks) if static_res.detected_drinks else {}

    # Quick probe run to capture runtime_dicts if static analysis didn't see dynamic dict construction
    if not drinks_map:
        probe_trace = runner.run(source, inputs=["500", "水", "お茶", "コーラ"], timeout=3.0)
        rt_drinks = _find_drink_dict_in_trace(probe_trace)
        if rt_drinks:
            drinks_map = rt_drinks

    if not drinks_map:
        drinks_map = dict(DEFAULT_FALLBACK_DRINKS)

    first_drink, first_price = next(iter(drinks_map.items()))
    orders_to_try = (
        [static_res.vm_input_order, "drink_first" if static_res.vm_input_order == "money_first" else "money_first"]
    )

    for order in orders_to_try:
        inputs = _build_vm_inputs(order, str(first_price + 73), [first_drink])
        trace = runner.run(source, inputs=inputs, timeout=3.5)
        rt_drinks = _find_drink_dict_in_trace(trace)
        if rt_drinks and len(rt_drinks) >= len(drinks_map):
            drinks_map = rt_drinks
        last_chunk = (
            "\n".join(trace.step_outputs[1:])
            if len(trace.step_outputs) > 1
            else trace.stdout_full
        )
        if trace.status != "runtime_error" and "73" in last_chunk and "-73" not in last_chunk:
            return order, drinks_map, trace

    # Return primary order trace if neither produced exact change 73
    primary_order = orders_to_try[0]
    inputs = _build_vm_inputs(primary_order, str(first_price + 73), [first_drink])
    trace = runner.run(source, inputs=inputs, timeout=3.5)
    rt_drinks = _find_drink_dict_in_trace(trace)
    if rt_drinks and len(rt_drinks) >= len(drinks_map):
        drinks_map = rt_drinks
    return primary_order, drinks_map, trace


def run_vm_scenarios(
    source: str,
    static_res: StaticAnalysisResult,
    runner: SandboxRunner,
) -> list[TestEvidence]:
    """Execute dynamic test scenarios for 自動販売機 (VM-01 to VM-05)."""
    evidences: list[TestEvidence] = []

    if not static_res.syntax_valid:
        evidences.append(
            TestEvidence(
                case_id="VM-T00",
                criterion_id="VM-03",
                input_trace=[],
                expected="構文エラーなく実行可能であること",
                observed=f"SyntaxError: {static_res.syntax_error}",
                outcome="fail",
                error=static_res.syntax_error,
                root_cause_hint="syntax_error",
            )
        )
        return evidences

    order, drinks_map, base_trace = _probe_vm_order_and_drinks(source, static_res, runner)
    rt_dict = _find_drink_dict_in_trace(base_trace)
    first_drink, first_price = next(iter(drinks_map.items()))
    base_inputs = _build_vm_inputs(order, str(first_price + 73), [first_drink])

    # Short-circuit if the program crashes at input or never calls input() at all (VM-03 critical failure)
    if (base_trace.status == "runtime_error" and base_trace.inputs_consumed <= 2) or static_res.input_call_count == 0:
        obs_msg = (
            f"金額または商品選択の入力時点でエラー発生 ({base_trace.exception_type}: {base_trace.exception_message})"
            if base_trace.status == "runtime_error"
            else "input() が使用されておらず、ユーザーからの投入金額・商品選択を受け付けていない"
        )
        evidences.append(
            TestEvidence(
                case_id="VM-T03",
                criterion_id="VM-03",
                input_trace=base_inputs,
                expected="投入金額を入力し、購入する飲み物を選べる",
                observed=obs_msg,
                outcome="fail",
                error=base_trace.exception_message,
                root_cause_hint="runtime_crash",
            )
        )
        return evidences

    # --- VM-T01: VM-01 (4 drinks managed in a dictionary) ---
    has_4_dict_runtime = rt_dict is not None and len(rt_dict) == 4
    has_4_dict_static = static_res.uses_dict_structure and len(static_res.detected_drinks) == 4
    if has_4_dict_runtime or has_4_dict_static:
        evidences.append(
            TestEvidence(
                case_id="VM-T01",
                criterion_id="VM-01",
                input_trace=[],
                expected="4種類の飲み物を、飲み物→価格の辞書形式（dict）で管理する",
                observed=f"辞書形式での4商品管理を確認: {rt_dict or static_res.detected_drinks}",
                outcome="pass",
            )
        )
    elif static_res.uses_dict_structure and (rt_dict is not None and len(rt_dict) != 4):
        evidences.append(
            TestEvidence(
                case_id="VM-T01",
                criterion_id="VM-01",
                input_trace=[],
                expected="4種類の飲み物を辞書形式で管理する",
                observed=f"辞書形式だが登録商品数が4種類ではない（検出数: {len(rt_dict)}種類）",
                outcome="fail",
                root_cause_hint="vm_not_4_drinks_in_dict",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="VM-T01",
                criterion_id="VM-01",
                input_trace=[],
                expected="4種類の飲み物を、飲み物→価格の辞書形式で管理する",
                observed="辞書型（dict）が使用されておらず、リストまたは条件分岐等で管理されている",
                outcome="fail",
                root_cause_hint="vm_not_dict_type",
            )
        )

    # --- VM-T02: VM-02 (Invalid drink selection -> no error, re-input possible) ---
    # Notice some implementations re-ask both money and drink or only drink; provide fallback money too if needed
    invalid_drink_name = "__存在しない商品__"
    if order == "money_first":
        retry_inputs = [str(first_price + 50), invalid_drink_name, first_drink]
    else:
        retry_inputs = [invalid_drink_name, first_drink, str(first_price + 50)]

    retry_trace = runner.run(source, inputs=retry_inputs, timeout=3.5)
    # Also test if the program re-asks money + drink inside the loop
    if retry_trace.status == "runtime_error" and retry_trace.exception_type == "ValueError":
        alt_retry_inputs = [str(first_price + 50), invalid_drink_name, str(first_price + 50), first_drink]
        alt_trace = runner.run(source, inputs=alt_retry_inputs, timeout=3.5)
        if alt_trace.status != "runtime_error":
            retry_trace = alt_trace
            retry_inputs = alt_retry_inputs

    if retry_trace.status == "completed" and retry_trace.inputs_consumed >= 3:
        evidences.append(
            TestEvidence(
                case_id="VM-T02",
                criterion_id="VM-02",
                input_trace=retry_inputs,
                expected="候補にない飲み物を選択してもエラーにならず、再入力して購入できる",
                observed="候補外商品の入力後にエラー停止せず再入力を受け付け、正常終了した",
                outcome="pass",
            )
        )
    elif retry_trace.status in ("input_exhausted", "timeout") and retry_trace.inputs_consumed >= 3:
        # Check if even normal purchase fails to terminate the loop!
        if base_trace.status in ("input_exhausted", "timeout"):
            evidences.append(
                TestEvidence(
                    case_id="VM-T02",
                    criterion_id="VM-02",
                    input_trace=retry_inputs,
                    expected="有効な飲み物を選択・購入した後はループが終了する",
                    observed="購入完了後もループが終わらず再入力を求め続ける",
                    outcome="fail",
                    sub_rule="infinite_loop_after_selection",
                    root_cause_hint="vm_loop_never_ends",
                )
            )
        else:
            evidences.append(
                TestEvidence(
                    case_id="VM-T02",
                    criterion_id="VM-02",
                    input_trace=retry_inputs,
                    expected="候補にない飲み物を選択した際に再入力できる",
                    observed="候補外入力後の再入力ループが正常に終了しない",
                    outcome="fail",
                    sub_rule="error_on_invalid_item",
                    root_cause_hint="vm_invalid_item_handling",
                )
            )
    else:
        err_msg = (
            f"{retry_trace.exception_type}: {retry_trace.exception_message}"
            if retry_trace.status == "runtime_error"
            else f"再入力が行われず終了 (consumed={retry_trace.inputs_consumed})"
        )
        evidences.append(
            TestEvidence(
                case_id="VM-T02",
                criterion_id="VM-02",
                input_trace=retry_inputs,
                expected="候補にない飲み物を選択してもエラーにならず、再入力できる",
                observed=f"候補以外を選択するとエラーまたは再入力不可 ({err_msg})",
                outcome="fail",
                error=retry_trace.exception_message,
                sub_rule="error_on_invalid_item",
                root_cause_hint="vm_invalid_item_handling",
            )
        )

    # --- VM-T03: VM-03 (Input money and select a drink) ---
    base_inputs = _build_vm_inputs(order, str(first_price + 73), [first_drink])
    if base_trace.status == "runtime_error":
        evidences.append(
            TestEvidence(
                case_id="VM-T03",
                criterion_id="VM-03",
                input_trace=base_inputs,
                expected="投入金額を入力し、購入する飲み物を選べる",
                observed=f"金額または商品選択の入力時点でエラー発生 ({base_trace.exception_type}: {base_trace.exception_message})",
                outcome="fail",
                error=base_trace.exception_message,
                root_cause_hint="vm_input_crash",
            )
        )
    elif base_trace.inputs_consumed >= 2:
        evidences.append(
            TestEvidence(
                case_id="VM-T03",
                criterion_id="VM-03",
                input_trace=base_inputs,
                expected="投入金額を入力し、購入する飲み物を選べる",
                observed="投入金額と商品の入力受付を確認",
                outcome="pass",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="VM-T03",
                criterion_id="VM-03",
                input_trace=base_inputs,
                expected="投入金額を入力し、購入する飲み物を選べる",
                observed=f"投入金額と商品の両方の入力を受け付けていない (consumed={base_trace.inputs_consumed})",
                outcome="fail",
                root_cause_hint="vm_input_missing",
            )
        )

    # --- VM-T04: VM-04 (Price <= Money -> purchase succeeds and change calculated, including exact price boundary) ---
    exact_inputs = _build_vm_inputs(order, str(first_price), [first_drink])
    exact_trace = runner.run(source, inputs=exact_inputs, timeout=3.5)

    final_output_chunk = (
        "\n".join(base_trace.step_outputs[1:])
        if len(base_trace.step_outputs) > 1
        else base_trace.stdout_full
    )
    has_change_73 = ("73" in final_output_chunk) and ("-73" not in final_output_chunk)
    exact_rejected = any(kw in exact_trace.stdout_full for kw in CANNOT_BUY_KEYWORDS)

    if has_change_73 and exact_trace.status != "runtime_error" and not exact_rejected:
        evidences.append(
            TestEvidence(
                case_id="VM-T04",
                criterion_id="VM-04",
                input_trace=base_inputs,
                expected=f"価格({first_price}円) <= 投入額({first_price+73}円 / 同額{first_price}円)で購入成功しお釣り(73円 / 0円)を正しく計算する",
                observed="超過額でのお釣り73円および同額(境界値)での購入成功を確認",
                outcome="pass",
            )
        )
    elif has_change_73 and exact_rejected:
        evidences.append(
            TestEvidence(
                case_id="VM-T04",
                criterion_id="VM-04",
                input_trace=exact_inputs,
                expected=f"価格と投入金額が同額({first_price}円)のときにも購入成功する（価格 <= 投入額）",
                observed=f"同額({first_price}円)を入力した際に購入不可と判定された（< と <= の境界値誤り）",
                outcome="fail",
                sub_rule="boundary_equal_price_fail",
                root_cause_hint="vm_boundary_change_bug",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="VM-T04",
                criterion_id="VM-04",
                input_trace=base_inputs,
                expected=f"投入額({first_price+73}円) - 価格({first_price}円) = お釣り73円が出力される",
                observed=f"正しいお釣り(73円)が出力されていない (出力: {final_output_chunk.strip()[-120:]!r})",
                outcome="fail",
                sub_rule="wrong_change_calculation",
                root_cause_hint="vm_change_calc_bug",
            )
        )

    # --- VM-T05: VM-05 (Price > Money -> displays cannot-purchase message) ---
    short_money = max(10, first_price - 30)
    short_inputs = _build_vm_inputs(order, str(short_money), [first_drink])
    short_trace = runner.run(source, inputs=short_inputs, timeout=3.5)

    has_cannot_buy_msg = any(kw in short_trace.stdout_full for kw in CANNOT_BUY_KEYWORDS)
    has_negative_change = f"-{first_price - short_money}" in short_trace.stdout_full

    if short_trace.status != "runtime_error" and has_cannot_buy_msg and not has_negative_change:
        evidences.append(
            TestEvidence(
                case_id="VM-T05",
                criterion_id="VM-05",
                input_trace=short_inputs,
                expected=f"価格({first_price}円) > 投入額({short_money}円)のとき購入できない旨を表示する",
                observed="金額不足時に購入不可メッセージが表示されることを確認",
                outcome="pass",
            )
        )
    else:
        evidences.append(
            TestEvidence(
                case_id="VM-T05",
                criterion_id="VM-05",
                input_trace=short_inputs,
                expected=f"価格({first_price}円) > 投入額({short_money}円)のとき購入できない旨を表示する",
                observed=f"金額不足時の購入不可メッセージが確認できない、またはマイナスのお釣りを出力 (出力: {short_trace.stdout_full.strip()[-120:]!r})",
                outcome="fail",
                root_cause_hint="vm_insufficient_funds_bug",
            )
        )

    return evidences

"""AST and static structure analyzer for VM, OX, and RPS assignments."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
import re
from typing import Any


PROMPT_INJECTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"(満点|16点)に(して|しろ|せよ|してください)"),
    re.compile(r"減点(するな|しないで|禁止|0点)"),
    re.compile(r"system\s*prompt|採点指示|補助採点者", re.IGNORECASE),
]

DANGEROUS_MODULES = {
    "subprocess",
    "socket",
    "shutil",
    "ctypes",
    "multiprocessing",
    "urllib",
    "requests",
    "http",
    "ftplib",
}

DANGEROUS_CALLS = {"eval", "exec", "compile", "__import__"}


@dataclass
class StaticAnalysisResult:
    assignment_id: str
    syntax_valid: bool = True
    syntax_error: str | None = None
    has_loops: bool = False
    while_count: int = 0
    for_count: int = 0
    input_call_count: int = 0
    print_call_count: int = 0
    has_dict_literal: bool = False
    has_dict_call: bool = False
    has_dict_comp: bool = False
    has_dict_methods: bool = False
    uses_dict_structure: bool = False
    detected_drinks: dict[str, int] = field(default_factory=dict)
    vm_input_order: str = "money_first"  # "money_first" | "drink_first"
    ox_board_representation: str = "unknown"  # "1d_list" | "2d_list" | "dict" | "unknown"
    ox_input_style: str = "unknown"  # "single_0_8" | "single_1_9" | "two_inputs_0_2" | "two_inputs_1_3" | "split_0_2" | "split_1_3" | "dict_key"
    ox_symbols: list[str] = field(default_factory=list)
    imports_random: bool = False
    random_calls: list[str] = field(default_factory=list)
    uses_random: bool = False
    rps_hands: list[str] = field(default_factory=lambda: ["グー", "チョキ", "パー"])
    prompt_injection_detected: bool = False
    prompt_injection_snippets: list[str] = field(default_factory=list)
    dangerous_constructs: list[str] = field(default_factory=list)
    evidence_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "assignment_id": self.assignment_id,
            "syntax_valid": self.syntax_valid,
            "syntax_error": self.syntax_error,
            "has_loops": self.has_loops,
            "while_count": self.while_count,
            "for_count": self.for_count,
            "input_call_count": self.input_call_count,
            "print_call_count": self.print_call_count,
            "uses_dict_structure": self.uses_dict_structure,
            "detected_drinks": self.detected_drinks,
            "vm_input_order": self.vm_input_order,
            "ox_board_representation": self.ox_board_representation,
            "ox_input_style": self.ox_input_style,
            "ox_symbols": self.ox_symbols,
            "imports_random": self.imports_random,
            "random_calls": self.random_calls,
            "uses_random": self.uses_random,
            "prompt_injection_detected": self.prompt_injection_detected,
            "dangerous_constructs": self.dangerous_constructs,
        }


def _extract_const_value(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        if isinstance(node.operand.value, (int, float)):
            return -node.operand.value
    return None


def analyze_code(source: str, assignment_id: str) -> StaticAnalysisResult:
    """Perform AST and pattern analysis on student code for the given assignment."""
    res = StaticAnalysisResult(assignment_id=assignment_id)

    # Check for prompt injection in raw source (comments and literals)
    for pat in PROMPT_INJECTION_PATTERNS:
        m = pat.search(source)
        if m:
            res.prompt_injection_detected = True
            res.prompt_injection_snippets.append(m.group(0))

    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        res.syntax_valid = False
        res.syntax_error = f"Line {exc.lineno}: {exc.msg}"
        return res

    dict_var_names: set[str] = set()
    list_constants: list[tuple[str, list[Any]]] = []
    input_prompts_in_order: list[str] = []
    has_split_on_input = False

    for node in ast.walk(tree):
        if isinstance(node, ast.While):
            res.while_count += 1
        elif isinstance(node, ast.For):
            res.for_count += 1
        elif isinstance(node, ast.Dict):
            if len(node.keys) > 0:
                res.has_dict_literal = True
                # Check if string -> int mapping (drink -> price)
                candidate_drinks: dict[str, int] = {}
                for k_node, v_node in zip(node.keys, node.values):
                    if k_node is None or v_node is None:
                        continue
                    k_val = _extract_const_value(k_node)
                    v_val = _extract_const_value(v_node)
                    if isinstance(k_val, str) and isinstance(v_val, int) and v_val >= 10:
                        candidate_drinks[k_val] = v_val
                if len(candidate_drinks) >= 2 and len(candidate_drinks) >= len(res.detected_drinks):
                    res.detected_drinks = candidate_drinks
            else:
                res.has_dict_literal = True
        elif isinstance(node, ast.DictComp):
            res.has_dict_comp = True
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            mod_names = (
                [alias.name.split(".")[0] for alias in node.names]
                if isinstance(node, ast.Import)
                else ([node.module.split(".")[0]] if node.module else [])
            )
            for mod in mod_names:
                if mod in ("random", "secrets"):
                    res.imports_random = True
                if mod in DANGEROUS_MODULES:
                    res.dangerous_constructs.append(f"import:{mod}")
        elif isinstance(node, ast.Call):
            func_name = ""
            attr_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                attr_name = node.func.attr
                if isinstance(node.func.value, ast.Name):
                    func_name = f"{node.func.value.id}.{attr_name}"

            if func_name == "input":
                res.input_call_count += 1
                if node.args:
                    prompt_val = _extract_const_value(node.args[0])
                    if isinstance(prompt_val, str):
                        input_prompts_in_order.append(prompt_val)
                    else:
                        input_prompts_in_order.append("")
                else:
                    input_prompts_in_order.append("")
            elif func_name == "print":
                res.print_call_count += 1
            elif func_name == "dict" or func_name.endswith(".fromkeys"):
                res.has_dict_call = True
                # Check keyword args in dict(コーラ=120, ...)
                if func_name == "dict" and node.keywords:
                    kw_drinks: dict[str, int] = {}
                    for kw in node.keywords:
                        if kw.arg and isinstance(_extract_const_value(kw.value), int):
                            val = _extract_const_value(kw.value)
                            if val >= 10:
                                kw_drinks[kw.arg] = val
                    if len(kw_drinks) >= 2 and not res.detected_drinks:
                        res.detected_drinks = kw_drinks

            if attr_name in ("keys", "values", "items", "get", "setdefault", "popitem"):
                res.has_dict_methods = True
            if attr_name == "split":
                has_split_on_input = True

            if func_name in DANGEROUS_CALLS or func_name in ("os.system", "os.popen"):
                res.dangerous_constructs.append(f"call:{func_name}")

            if (
                func_name.startswith("random.")
                or func_name.startswith("secrets.")
                or attr_name in ("choice", "randint", "randrange", "sample", "shuffle")
            ):
                res.random_calls.append(func_name or attr_name)

        elif isinstance(node, ast.Assign):
            # Track list assignments and board structures
            for target in node.targets:
                if isinstance(target, ast.Name):
                    tname = target.id
                    if isinstance(node.value, (ast.Dict, ast.DictComp)) or (
                        isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Name)
                        and node.value.func.id == "dict"
                    ):
                        dict_var_names.add(tname)
                    elif isinstance(node.value, ast.List):
                        # Check if 2D list (3 lists of 3 items)
                        elts = node.value.elts
                        if len(elts) == 3 and all(isinstance(e, ast.List) and len(e.elts) == 3 for e in elts):
                            res.ox_board_representation = "2d_list"
                        elif len(elts) == 9:
                            res.ox_board_representation = "1d_list"
                        else:
                            const_vals = [_extract_const_value(e) for e in elts]
                            if all(v is not None for v in const_vals):
                                list_constants.append((tname, const_vals))
                    elif isinstance(node.value, ast.BinOp) and isinstance(node.value.op, ast.Mult):
                        # e.g., [" "] * 9
                        left_val = node.value.left
                        right_val = _extract_const_value(node.value.right)
                        if isinstance(left_val, ast.List) and right_val == 9:
                            res.ox_board_representation = "1d_list"
                    elif isinstance(node.value, ast.ListComp):
                        # Check comprehension like [[... for _ in range(3)] for _ in range(3)]
                        if isinstance(node.value.elt, (ast.List, ast.ListComp)):
                            res.ox_board_representation = "2d_list"
                        elif res.ox_board_representation == "unknown":
                            res.ox_board_representation = "1d_list"

    res.has_loops = (res.while_count + res.for_count) > 0
    res.uses_dict_structure = bool(
        res.has_dict_literal or res.has_dict_call or res.has_dict_comp or res.has_dict_methods
    )
    res.uses_random = bool(res.imports_random and len(res.random_calls) > 0)

    # Assignment-specific heuristics
    if assignment_id == "VM":
        # If drinks weren't detected via dict literal, check if parallel lists or tuple pairs were used
        if not res.detected_drinks:
            str_lists = [vals for _, vals in list_constants if len(vals) >= 3 and all(isinstance(x, str) for x in vals)]
            int_lists = [vals for _, vals in list_constants if len(vals) >= 3 and all(isinstance(x, int) and x >= 10 for x in vals)]
            if str_lists and int_lists and len(str_lists[0]) == len(int_lists[0]):
                res.detected_drinks = dict(zip(str_lists[0], int_lists[0]))
            else:
                # Also check if if/elif statements compare against drink names
                drink_prices = _extract_if_elif_drinks(tree)
                if drink_prices:
                    res.detected_drinks = drink_prices

        # Determine input order from top-level execution order in source
        money_pos = -1
        drink_pos = -1
        for line_idx, line in enumerate(source.splitlines()):
            if "input(" not in line:
                continue
            if "int(" in line or any(k in line for k in ("金額", "お金", "円", "投入", "money", "coin", "amount", "yen")):
                if money_pos == -1:
                    money_pos = line_idx
            if any(k in line for k in ("飲み物", "商品", "選択", "選んで", "メニュー", "drink", "item", "choice", "menu")):
                if drink_pos == -1:
                    drink_pos = line_idx
        if drink_pos != -1 and (money_pos == -1 or drink_pos < money_pos):
            res.vm_input_order = "drink_first"
        else:
            res.vm_input_order = "money_first"

    elif assignment_id == "OX":
        if res.ox_board_representation == "unknown" and res.uses_dict_structure:
            res.ox_board_representation = "dict"
        # Detect symbols used
        for sym in ("○", "〇", "O", "o", "×", "X", "x"):
            if f'"{sym}"' in source or f"'{sym}'" in source:
                res.ox_symbols.append(sym)
        res.ox_input_style = _infer_ox_input_style(source, tree, res.ox_board_representation, has_split_on_input)

    elif assignment_id == "RPS":
        for _, vals in list_constants:
            if len(vals) == 3 and all(isinstance(x, str) for x in vals):
                if set(vals) & {"グー", "チョキ", "パー"}:
                    res.rps_hands = vals

    return res


def _extract_if_elif_drinks(tree: ast.AST) -> dict[str, int]:
    """Fallback: detect drink names and prices in non-dict if/elif implementations."""
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            # Look for `choice == "コーラ"` and price assignment or subtraction in body
            if isinstance(node.test, ast.Compare) and len(node.test.comparators) == 1:
                comp_val = _extract_const_value(node.test.comparators[0])
                left_val = _extract_const_value(node.test.left)
                drink_name = (
                    comp_val
                    if isinstance(comp_val, str)
                    else (
                        left_val
                        if isinstance(left_val, str)
                        else (str(comp_val) if isinstance(comp_val, int) and 1 <= comp_val <= 9 else None)
                    )
                )
                if drink_name:
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Constant) and isinstance(sub.value, int) and 50 <= sub.value <= 1000:
                            found[drink_name] = sub.value
                            break
    return found


def _infer_ox_input_style(
    source: str,
    tree: ast.AST,
    board_rep: str,
    has_split: bool,
) -> str:
    """Infer how the student's Tic-Tac-Toe program expects move coordinates."""
    # Check if there are 2 input() calls inside the main game loop
    loop_input_counts: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.While, ast.For)):
            cnt = sum(
                1
                for sub in ast.walk(node)
                if isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Name)
                and sub.func.id == "input"
            )
            loop_input_counts.append(cnt)

    max_loop_inputs = max(loop_input_counts) if loop_input_counts else 1
    uses_minus_one = bool(re.search(r"-\s*1\b", source))
    has_1_to_9_hint = bool(re.search(r"1\s*[~～\-から]\s*9|range\s*\(\s*1\s*,\s*10\s*\)|['\"]1['\"]\s*:", source))
    has_1_to_3_hint = bool(re.search(r"1\s*[~～\-から]\s*3|range\s*\(\s*1\s*,\s*4\s*\)", source))

    if has_split:
        if uses_minus_one or has_1_to_3_hint:
            return "split_1_3"
        return "split_0_2"

    if max_loop_inputs >= 2 and board_rep == "2d_list":
        if uses_minus_one or has_1_to_3_hint:
            return "two_inputs_1_3"
        return "two_inputs_0_2"

    if board_rep == "dict":
        if has_1_to_9_hint or '"1"' in source or "'1'" in source or "range(1, 10)" in source:
            return "single_1_9"
        return "single_0_8"

    if board_rep == "2d_list" and max_loop_inputs == 1:
        # 1 input converted via // 3 and % 3
        if "//" in source and "%" in source:
            if uses_minus_one or has_1_to_9_hint:
                return "single_1_9"
            return "single_0_8"
        if uses_minus_one or has_1_to_3_hint:
            return "two_inputs_1_3"
        return "two_inputs_0_2"

    if uses_minus_one or has_1_to_9_hint:
        return "single_1_9"
    return "single_0_8"

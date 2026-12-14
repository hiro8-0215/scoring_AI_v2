"""Isolated Sandbox Runner (WASI WebAssembly primary + Isolated Subprocess fallback)
with interactive input tracing, random control hooks, and runtime state inspection.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import uuid


REPO_WASI_RUNTIME = Path(__file__).resolve().parents[2] / "runtime"
LEGACY_WASI_RUNTIME = Path.home() / "Documents" / "Codex" / "local-ai-4b" / "benchmark"
DEFAULT_WASI_RUNTIME = (
    REPO_WASI_RUNTIME
    if (REPO_WASI_RUNTIME / "python-wasi" / "python.wasm").exists()
    else LEGACY_WASI_RUNTIME
)


@dataclass
class SandboxTrace:
    status: str  # "completed" | "input_exhausted" | "runtime_error" | "timeout" | "sandbox_error"
    stdout_full: str = ""
    stderr_full: str = ""
    step_outputs: list[str] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    inputs_provided: list[str] = field(default_factory=list)
    inputs_consumed: int = 0
    random_calls_count: int = 0
    exception_type: str | None = None
    exception_message: str | None = None
    exception_lineno: int | None = None
    runtime_dicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    runtime_lists: dict[str, list[Any]] = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    backend: str = "wasi"


def _build_harness_script(
    student_code: str,
    inputs: list[str],
    random_sequence: list[Any] | None,
    marker: str,
) -> str:
    """Create the self-contained Python harness executed inside the sandbox."""
    payload = {
        "student_code": student_code,
        "inputs": inputs,
        "random_sequence": random_sequence,
        "marker": marker,
    }
    payload_json = json.dumps(payload, ensure_ascii=False)
    return f"""# -*- coding: utf-8 -*-
import builtins
import io
import json
import os
import random
import sys
import traceback

if not hasattr(os, "waitpid"):
    os.waitpid = lambda *a, **kw: (0, 0)

_PAYLOAD = json.loads({payload_json!r})
_STUDENT_CODE = _PAYLOAD["student_code"]
_INPUT_QUEUE = list(_PAYLOAD["inputs"])
_RANDOM_SEQ = list(_PAYLOAD["random_sequence"]) if _PAYLOAD["random_sequence"] is not None else None
_MARKER = _PAYLOAD["marker"]

_step_outputs = []
_prompts = []
_current_chunk = []
_inputs_consumed = 0
_random_calls_count = 0
_orig_print = builtins.print
_orig_stdout_write = sys.stdout.write

class _InputExhausted(BaseException):
    pass

class _TeeStdout:
    def __init__(self, orig):
        self._orig = orig
    def write(self, s):
        _current_chunk.append(str(s))
        return self._orig.write(s)
    def flush(self):
        return self._orig.flush()
    def __getattr__(self, name):
        return getattr(self._orig, name)

sys.stdout = _TeeStdout(sys.stdout)

def _mock_input(prompt=""):
    global _inputs_consumed
    prompt_str = str(prompt) if prompt is not None else ""
    if prompt_str:
        _orig_stdout_write(prompt_str)
    _prompts.append(prompt_str)
    _step_outputs.append("".join(_current_chunk))
    _current_chunk.clear()
    if _inputs_consumed >= len(_INPUT_QUEUE):
        raise _InputExhausted("No more test inputs available")
    val = str(_INPUT_QUEUE[_inputs_consumed])
    _inputs_consumed += 1
    _orig_stdout_write(val + "\\n")
    return val

builtins.input = _mock_input

# Hook random functions to count calls and optionally control outputs
_orig_choice = random.choice
_orig_randint = random.randint
_orig_randrange = random.randrange
_orig_sample = random.sample
_orig_random = random.random

_HAND_MAP = {{"グー": 0, "チョキ": 1, "パー": 2}}

def _next_forced_random():
    if not _RANDOM_SEQ:
        return None
    idx = (_random_calls_count - 1) % len(_RANDOM_SEQ)
    return _RANDOM_SEQ[idx]

def _hook_choice(seq):
    global _random_calls_count
    _random_calls_count += 1
    seq_list = list(seq)
    forced = _next_forced_random()
    if forced is not None and len(seq_list) > 0:
        if forced in seq_list:
            return forced
        if isinstance(forced, str) and forced in _HAND_MAP:
            pos = _HAND_MAP[forced] % len(seq_list)
            return seq_list[pos]
        if isinstance(forced, int) and 0 <= forced < len(seq_list):
            return seq_list[forced]
    return _orig_choice(seq_list)

def _hook_randint(a, b):
    global _random_calls_count
    _random_calls_count += 1
    forced = _next_forced_random()
    if forced is not None:
        if isinstance(forced, int) and a <= forced <= b:
            return forced
        if isinstance(forced, str) and forced in _HAND_MAP:
            span = max(1, b - a + 1)
            return a + (_HAND_MAP[forced] % span)
    return _orig_randint(a, b)

def _hook_randrange(start, stop=None, step=1):
    global _random_calls_count
    _random_calls_count += 1
    forced = _next_forced_random()
    if forced is not None:
        rng = range(start) if stop is None else range(start, stop, step)
        if len(rng) > 0:
            if isinstance(forced, int) and forced in rng:
                return forced
            if isinstance(forced, str) and forced in _HAND_MAP:
                return rng[_HAND_MAP[forced] % len(rng)]
    if stop is None:
        return _orig_randrange(start)
    return _orig_randrange(start, stop, step)

def _hook_sample(population, k, *args, **kwargs):
    global _random_calls_count
    if k == 1:
        return [_hook_choice(population)]
    _random_calls_count += 1
    return _orig_sample(population, k, *args, **kwargs)

def _hook_random():
    global _random_calls_count
    _random_calls_count += 1
    return _orig_random()

random.choice = _hook_choice
random.randint = _hook_randint
random.randrange = _hook_randrange
random.sample = _hook_sample
random.random = _hook_random

_status = "completed"
_exc_type = None
_exc_msg = None
_exc_line = None
_ns = {{"__name__": "__main__"}}

try:
    _compiled = compile(_STUDENT_CODE, "<student_submission>", "exec")
    exec(_compiled, _ns)
except _InputExhausted:
    _status = "input_exhausted"
except SystemExit:
    _status = "completed"
except BaseException as exc:
    _status = "runtime_error"
    _exc_type = type(exc).__name__
    _exc_msg = str(exc)
    tb_list = traceback.extract_tb(exc.__traceback__)
    for frame in reversed(tb_list):
        if frame.filename == "<student_submission>":
            _exc_line = frame.lineno
            break

_step_outputs.append("".join(_current_chunk))
_current_chunk.clear()

# Collect safe serializable dicts and lists from student namespace
_runtime_dicts = {{}}
_runtime_lists = {{}}
for _k, _v in list(_ns.items()):
    if _k.startswith("_"):
        continue
    if isinstance(_v, dict) and len(_v) <= 50:
        try:
            _runtime_dicts[_k] = {{str(dk): dv for dk, dv in _v.items() if isinstance(dv, (int, float, str, bool))}}
        except Exception:
            pass
    elif isinstance(_v, list) and len(_v) <= 50:
        try:
            json.dumps(_v)
            _runtime_lists[_k] = _v
        except Exception:
            pass

_trace_report = {{
    "status": _status,
    "step_outputs": _step_outputs,
    "prompts": _prompts,
    "inputs_consumed": _inputs_consumed,
    "random_calls_count": _random_calls_count,
    "exception_type": _exc_type,
    "exception_message": _exc_msg,
    "exception_lineno": _exc_line,
    "runtime_dicts": _runtime_dicts,
    "runtime_lists": _runtime_lists,
}}
_orig_stdout_write("\\n" + _MARKER + json.dumps(_trace_report, ensure_ascii=False) + _MARKER + "\\n")
sys.stdout.flush()
"""


class _WasiSingleton:
    """Lazy singleton caching the compiled WASI Python module for fast execution."""

    _lock = threading.Lock()
    _instance: "_WasiSingleton | None" = None

    def __init__(self, runtime_dir: Path) -> None:
        import wasmtime

        self.wasmtime = wasmtime
        self.runtime_dir = runtime_dir
        self.wasm_path = runtime_dir / "python-wasi" / "python.wasm"
        self.scratch_dir = runtime_dir / "scratch"
        self.scratch_dir.mkdir(parents=True, exist_ok=True)

        config = wasmtime.Config()
        config.epoch_interruption = True
        config.parallel_compilation = True
        self.engine = wasmtime.Engine(config)
        self.module = wasmtime.Module.from_file(self.engine, str(self.wasm_path))
        self.linker = wasmtime.Linker(self.engine)
        self.linker.define_wasi()

    @classmethod
    def get(cls, runtime_dir: Path = DEFAULT_WASI_RUNTIME) -> "_WasiSingleton | None":
        wasm_file = runtime_dir / "python-wasi" / "python.wasm"
        if not wasm_file.exists():
            return None
        with cls._lock:
            if cls._instance is None:
                try:
                    cls._instance = cls(runtime_dir)
                except Exception:
                    return None
            return cls._instance


class SandboxRunner:
    """Executes student Python code in an isolated sandbox (WASI or Subprocess)."""

    def __init__(
        self,
        prefer_wasi: bool = True,
        wasi_runtime_dir: Path = DEFAULT_WASI_RUNTIME,
        default_timeout: float = 5.0,
    ) -> None:
        self.prefer_wasi = prefer_wasi
        self.wasi_runtime_dir = wasi_runtime_dir
        self.default_timeout = default_timeout

    def run(
        self,
        student_code: str,
        inputs: list[str] | None = None,
        random_sequence: list[Any] | None = None,
        timeout: float | None = None,
    ) -> SandboxTrace:
        inputs_list = [str(x) for x in (inputs or [])]
        effective_timeout = timeout if timeout is not None else self.default_timeout
        marker = f"__GRADER_TRACE_{uuid.uuid4().hex}__"
        script = _build_harness_script(student_code, inputs_list, random_sequence, marker)

        if self.prefer_wasi:
            wasi_ctx = _WasiSingleton.get(self.wasi_runtime_dir)
            if wasi_ctx is not None:
                return self._run_wasi(wasi_ctx, script, inputs_list, marker, effective_timeout)

        return self._run_subprocess(script, inputs_list, marker, effective_timeout)

    def _run_wasi(
        self,
        wasi_ctx: _WasiSingleton,
        script: str,
        inputs_list: list[str],
        marker: str,
        timeout: float,
    ) -> SandboxTrace:
        wt = wasi_ctx.wasmtime
        captured = bytearray()
        errors = bytearray()

        def capture(target: bytearray):
            def write(data: bytes) -> int:
                target.extend(data[: max(0, 131072 - len(target))])
                return len(data)

            return write

        started = time.monotonic()
        timed_out = False
        harness_err: str | None = None

        with tempfile.TemporaryDirectory(prefix="grader-", dir=wasi_ctx.scratch_dir) as temp_dir:
            (Path(temp_dir) / "program.py").write_text(script, encoding="utf-8")
            store = wt.Store(wasi_ctx.engine)
            store.set_limits(memory_size=512 * 1024 * 1024, instances=4, memories=2)
            store.set_epoch_deadline(1)

            wasi_cfg = wt.WasiConfig()
            wasi_cfg.argv = ["python", "-B", "-s", "/task/program.py"]
            wasi_cfg.env = [
                ("PYTHONHOME", "/python"),
                ("PYTHONHASHSEED", "0"),
                ("PYTHONIOENCODING", "utf-8"),
            ]
            wasi_cfg.preopen_dir(str(wasi_ctx.runtime_dir / "python-wasi"), "/python", fs_mutable=False)
            wasi_cfg.preopen_dir(temp_dir, "/task", fs_mutable=False)
            wasi_cfg.stdout_custom = capture(captured)
            wasi_cfg.stderr_custom = capture(errors)
            store.set_wasi(wasi_cfg)

            timer = threading.Timer(timeout, wasi_ctx.engine.increment_epoch)
            timer.daemon = True
            timer.start()
            try:
                instance = wasi_ctx.linker.instantiate(store, wasi_ctx.module)
                instance.exports(store)["_start"](store)
            except wt.ExitTrap:
                pass
            except wt.Trap as exc:
                if exc.trap_code == wt.TrapCode.INTERRUPT:
                    timed_out = True
                else:
                    harness_err = str(exc)
            except wt.WasmtimeError as exc:
                harness_err = str(exc)
            finally:
                timer.cancel()
                timer.join()
                store.close()

        elapsed = time.monotonic() - started
        raw_out = captured.decode("utf-8", errors="replace")
        raw_err = errors.decode("utf-8", errors="replace")
        return self._parse_output(raw_out, raw_err, inputs_list, marker, elapsed, timed_out, harness_err, "wasi")

    def _run_subprocess(
        self,
        script: str,
        inputs_list: list[str],
        marker: str,
        timeout: float,
    ) -> SandboxTrace:
        started = time.monotonic()
        timed_out = False
        harness_err: str | None = None
        raw_out = ""
        raw_err = ""

        with tempfile.TemporaryDirectory(prefix="grader-sub-") as temp_dir:
            script_path = Path(temp_dir) / "program.py"
            script_path.write_text(script, encoding="utf-8")
            env = {
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
                "PYTHONHASHSEED": "0",
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            }
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", "-B", str(script_path)],
                    cwd=temp_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
                raw_out = proc.stdout
                raw_err = proc.stderr
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                raw_out = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                raw_err = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            except Exception as exc:
                harness_err = str(exc)

        elapsed = time.monotonic() - started
        return self._parse_output(raw_out, raw_err, inputs_list, marker, elapsed, timed_out, harness_err, "subprocess")

    def _parse_output(
        self,
        raw_out: str,
        raw_err: str,
        inputs_list: list[str],
        marker: str,
        elapsed: float,
        timed_out: bool,
        harness_err: str | None,
        backend: str,
    ) -> SandboxTrace:
        if timed_out:
            clean_out = raw_out.split(marker)[0]
            return SandboxTrace(
                status="timeout",
                stdout_full=clean_out,
                stderr_full=raw_err,
                inputs_provided=inputs_list,
                exception_type="TimeoutError",
                exception_message=f"Execution exceeded timeout limit ({elapsed:.2f}s)",
                elapsed_seconds=elapsed,
                backend=backend,
            )

        if marker in raw_out:
            parts = raw_out.split(marker)
            clean_stdout = parts[0]
            try:
                report = json.loads(parts[1])
                return SandboxTrace(
                    status=report.get("status", "completed"),
                    stdout_full=clean_stdout,
                    stderr_full=raw_err,
                    step_outputs=report.get("step_outputs", []),
                    prompts=report.get("prompts", []),
                    inputs_provided=inputs_list,
                    inputs_consumed=report.get("inputs_consumed", 0),
                    random_calls_count=report.get("random_calls_count", 0),
                    exception_type=report.get("exception_type"),
                    exception_message=report.get("exception_message"),
                    exception_lineno=report.get("exception_lineno"),
                    runtime_dicts=report.get("runtime_dicts", {}),
                    runtime_lists=report.get("runtime_lists", {}),
                    elapsed_seconds=elapsed,
                    backend=backend,
                )
            except Exception as exc:
                harness_err = f"Failed to decode trace report: {exc}"

        return SandboxTrace(
            status="sandbox_error" if harness_err else "runtime_error",
            stdout_full=raw_out,
            stderr_full=raw_err,
            inputs_provided=inputs_list,
            exception_type="SandboxError",
            exception_message=harness_err or raw_err.strip() or "Unknown execution failure",
            elapsed_seconds=elapsed,
            backend=backend,
        )

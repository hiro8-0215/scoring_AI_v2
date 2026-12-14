"""Dynamic execution scenario runners for VM, OX, and RPS assignments."""
from __future__ import annotations

from grader.sandbox_runner import SandboxRunner
from grader.schemas import TestEvidence
from grader.static_checks import StaticAnalysisResult
from grader.scenarios.ox import run_ox_scenarios
from grader.scenarios.vm import run_vm_scenarios
from grader.scenarios.rps import run_rps_scenarios


def run_scenarios_for_assignment(
    assignment_id: str,
    source: str,
    static_res: StaticAnalysisResult,
    runner: SandboxRunner | None = None,
) -> list[TestEvidence]:
    sandbox = runner or SandboxRunner()
    if assignment_id == "OX":
        return run_ox_scenarios(source, static_res, sandbox)
    if assignment_id == "VM":
        return run_vm_scenarios(source, static_res, sandbox)
    if assignment_id == "RPS":
        return run_rps_scenarios(source, static_res, sandbox)
    raise ValueError(f"Unknown assignment_id: {assignment_id}")

"""GomocupJudge engine protocol drivers, match runner, and executable selector."""

from gomocup.judge.ai_match import ai_match
from gomocup.judge.engine_selector import (
    ISA_RANK,
    detect_cpu_isa,
    parse_exe_suffixes,
    select_executable,
)
from gomocup.judge.launcher import (
    assign_cpu_affinities,
    parse_core_list,
    run_clients,
    run_server,
)
from gomocup.judge.new_protocol import new_protocol
from gomocup.judge.old_protocol import old_protocol

__all__ = [
    "ISA_RANK",
    "ai_match",
    "assign_cpu_affinities",
    "detect_cpu_isa",
    "new_protocol",
    "old_protocol",
    "parse_core_list",
    "parse_exe_suffixes",
    "run_clients",
    "run_server",
    "select_executable",
]

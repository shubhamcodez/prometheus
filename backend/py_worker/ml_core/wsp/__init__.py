"""One-click weight-space programming for subject-targeted finetuning.

Based on Sparks of Weight-Space Programming (Takehi, Teoh, Zhang, Khattab, 2026):
an editor LLM reads and writes network weights directly around a natural-language
goal, with budgeted probes against subject benchmarks instead of gradient descent.
"""

from py_worker.ml_core.wsp.agent import OneClickWSPAgent, WSPRunResult, run_wsp
from py_worker.ml_core.wsp.providers import EDITOR_PROVIDERS, provider_list, resolve_provider
from py_worker.ml_core.wsp.subjects import SubjectPlan, resolve_subject

__all__ = [
    "EDITOR_PROVIDERS",
    "OneClickWSPAgent",
    "SubjectPlan",
    "WSPRunResult",
    "provider_list",
    "resolve_provider",
    "resolve_subject",
    "run_wsp",
]

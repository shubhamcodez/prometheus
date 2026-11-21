# Suite isolation evidence (S0 / CI honesty)

Date: 2026-11-19 (local dirty main, pre-leap). **Do not treat as Actions green.**

## Fail list (reproduced before fix)

| Order (same process) | Symptom | Root cause |
| --- | --- | --- |
| `test_f18_billing` → `test_unattended_ceiling` | `assert_allowed("shell")` → `Ask mode is on — … will not shell` | `PricingHonestyTests` called `start_run` without clearing `current_run_id`; Ask (or frozen) pin poisoned later suites that only patch `get_run_mode` |
| `test_f10_pr07_task_machine` → `test_unattended_ceiling` | Same Ask-mode false FAIL | `BudgetExhaustionTests.test_spend_cap_still_halts` left `start_run` current |
| Deliberate unit probe | Ask pin + agent patch → blocked shell; after `reset_for_tests` → allowed | Confirms `mode_label()` prefers active execution pin over patched settings |

Suites OK alone (including `test_unattended_ceiling`) hid the bleed under lucky ordering — the S0 audit risk.

## Fixes

1. **`agents.run_control.reset_for_tests`** — clears `_RUNS`, recent costs, checkpoint list cache, and context run/chat ids.
2. **`agents.execution_policy.reset_for_tests`** — clears harness-write / unattended / MCP tool ContextVars.
3. **`tests/_isolation.py`** + **`tests/conftest.py`** (pytest autouse) + **`tests/__init__.py`** (unittest `TestCase.run` wrap) — reset runs/policy/revocation/handshake, restore `cwd`, snapshot/restore `PROMETHEUS_*` env, invalidate config cache around each test.
4. **Defense in depth** — tearDown on `test_f18_billing.PricingHonestyTests` and `test_f10_pr07_task_machine.BudgetExhaustionTests`.
5. **Canary** — `tests/test_suite_isolation.py` (ordered leave-Ask-pin → agent shell clean; PROMETHEUS env marker restore; unit proof of reset).

## Final combined runs (this machine)

```text
# Mechanism
RAW bleed: Ask mode is on — …
AFTER reset: None

# unittest canary
python -m unittest tests.test_suite_isolation -q  → 5 OK

# Formerly failing orders (unittest, same process)
test_f18_billing → test_unattended_ceiling                         → OK (14)
test_f10_pr07_task_machine → test_unattended_ceiling               → OK (17)
test_f22_task_pins → test_f18_billing → test_unattended_ceiling    → OK (22)
test_suite_isolation → test_unattended_ceiling → test_f18_billing  → OK (19)
```

```text
# pytest (CI-shaped discovery) — isolation-sensitive batch
poetry/python -m pytest \
  tests/test_suite_isolation.py \
  tests/test_f18_billing.py \
  tests/test_f10_pr07_task_machine.py \
  tests/test_f22_task_pins.py \
  tests/test_unattended_ceiling.py \
  tests/test_pr03_containment.py \
  tests/test_pr05_capability_gateway.py \
  tests/test_orchestrator_schedule.py \
  tests/test_always_on_agents.py \
  tests/test_f08_f09_admission_commit.py -q
→ 157 passed, 7 subtests passed in ~3.5s
```

## Out of scope / residual

- `test_launch_hardening` BrandEnvAlias huge/corrupt settings cases can still disagree with a dirty local `user_data` provider (F25 recovery / last-good). Not the Ask-pin bleed; track separately if CI images seed non-default settings.
- Ask-pin bleed itself is **closed** on this tree (local). GitHub Actions green + deliberate `PROMETHEUS_CI_CANARY_BREAK=1` red still required for full F20/S0 CI honesty (`gh` unavailable; local 3.14 vs CI 3.12).
- Playwright `file://` env residual is separate from isolation (see `f20-ci-evidence/TRIAGE.md`).

# Entry points

Use `bash code/launch.sh` for ordinary Linux2 production. All paths come from
[project_config.sh](project_config.sh) and [common.py](common.py).
`bash code/run_logged.sh COMMAND` runs a foreground command. Both use
the same coordinator, private logs, source checks, locks and resource budget.

| Command or compatible script | Operation |
|---|---|
| `doctor` | Check installations, effective shell backend, versions, paths and resource limits |
| `preflight`, `build_L1_manifest.py`, `run_gen3colfiles.sh` | Freeze union inventory, prepare EVs, nuisance matrices, audits, storage estimates and preview designs |
| `launch` | Preflight followed by gated production |
| `pilot` | Run only the representative groups from the current frozen plan |
| `run` | Validate or finish the pilot and continue all eligible work |
| `bash code/launch_p3.sh /path/to/parent/work/PLAN --jobs auto --overlap` | Fit P3 from sealed smoothing inputs in a sibling checkout, then join the final parent report under lock |
| `smoothing`, `run_smoothing.sh` | Verify or create only the shared spatial inputs |
| `l1`, `L1stats.sh`, `run_L1stats.sh` | Require verified smoothing, fit runs and construct an L2 plan |
| `build_L2_manifest.py` | Validate existing smoothing and L1 outputs, write the L2 plan without fitting it |
| `l2`, `L2stats.sh`, `run_L2stats.sh` | Require verified L1s, fit fixed effects and export the handoff |
| `check_smoothing.py`, `check_L1_outputs.py`, `check_L2_outputs.py` | Independently check through the named level with no fitting |
| `status`, `limit`, `publish` | Inspect progress, adjust live concurrency or append sanitized records |

Shell entry points source the configuration. For the equivalent Python
scripts source it once and run `"$DEN_PYTHON" code/check_L2_outputs.py`,
for example. Stage commands are for troubleshooting. They process the
eligible plan for their stage and do not perform the normal pilot gate.

## Implementation

1. `inventory.py` and `preflight.py` resolve approved run keys, fingerprint
   inputs and freeze the plan. `MakeConfounds.py` owns variant eligibility.
2. `spatial.py` checks the grid, provenance and achieved smoothness.
   Its two shell helpers run in private working directories.
3. `models.py` prepares common EVs, renders the templates, and checks actual
   fitted matrices, images and fixed-effect lineage. `jobs.py` executes
   FEAT, verifies seals and keeps failed attempts.
4. `resources.py` and `scheduler.py` measure and dispatch local processes.
   `membership.py` computes subset intersections. `handoff.py` writes
   technical and paired inventories. `records.py` validates the Git index
   and publishes numeric aggregate records independently of that index.

See [the runbook](../docs/linux2-runbook.md) before resuming or retrying.

# EnergyInfra code and experiment refactor plan

## Why refactor now

The Thor experiments have converged on a stable protocol vocabulary: model,
platform, hardware point, workload trace, serving strategy, SLO profile,
telemetry and Pareto report. The current implementation still mixes these
concerns across long `scripts/active` files, duplicated no-hup launchers and
experiment-specific JSON schemas. This makes it easy for a result to depend
on an incidental script default.

The refactor should preserve all existing result directories and hashes. It is
an organization and interface change, not a license to rewrite old results.

## Target layers

```text
configs/
  platforms/       platform identity and sysfs capabilities
  models/          model manifests and provenance
  workloads/       frozen traces and workload generators
  experiments/     small experiment manifests referencing the above

src/energyinfra/
  core/            protocol, run identity, locking, resumable journals
  platform/        hardware adapters and capability discovery
  control/         phase switch, DVFS, admission and thermal controllers
  serving/         llama-server/client and request-stream adapters
  telemetry/       tegrastats/power/clock sampling
  metrics/         TTFT, TPOT, energy/token, SLO and Pareto metrics
  reporting/       JSONL/CSV/Markdown summaries

scripts/cli/       thin run/report/restore entry points
scripts/active/    compatibility wrappers and historical protocols
data/              immutable experiment outputs, never imported as code
docs/              protocol, results and reproducibility documentation
```

## Migration rules

1. New experiments import the shared modules and keep a small manifest; they
   do not copy hardware, telemetry or percentile implementations.
2. Hardware writes go through one platform adapter and one process lock.
3. Serving code emits request events; it does not decide how sysfs/debugfs is
   written. Control code consumes explicit phase events and returns timed
   transition records.
4. Metrics are pure functions over raw JSONL. Report regeneration must not
   start a model or touch hardware.
5. Every run records config hash, model/runtime hash, trace hash, platform
   profile, SLO profiles, source implementation hash and restore status.
6. Existing `scripts/active/run_*_v1.py` protocols remain frozen compatibility
   entry points until their outputs have been migrated and cross-checked.

## Planned sequence

1. Complete the workload×SLO matrix and the control-only phase-path
   measurement; rerun only the serving gate needed to populate exact steady
   ITL fields.
2. Extract shared `PhaseSwitchController`, telemetry and metric interfaces; the
   first compatibility-safe extraction is now in
   `src/energyinfra/control/phase_switch.py`, with the historical
   `src/controller/phase_switch.py` path re-exporting it. Shared path, atomic
   persistence, locking and percentile helpers are also available under
   `src/energyinfra/`.
3. Move one representative Thor p2 experiment to the new interfaces and
   compare its raw journal and summary against the v2 result.
4. Add Orin and Thor platform adapters behind the same capability interface.
5. Move launchers to a common CLI while retaining shell wrappers for nohup and
   root boundary handling.
6. Rebuild the documentation index and publish only code, configs, summaries,
   hashes and reproducible commands; keep large models, raw telemetry and
   build products outside Git.

## Migration status (2026-12-07)

- [x] Introduce `src.energyinfra` compatibility package without moving legacy
  scripts or changing existing output directories.
- [x] Migrate the phase-control path runner to shared path, atomic-write,
  locking, phase-switch and percentile primitives.
- [x] Add package-level contract tests for config inheritance, atomic output,
  percentile semantics, compatibility imports and phase-switch validation.
- [x] Add a dependency-light hard/soft SLO Pareto selector with explicit
  power-first, energy-first and latency-first preferences, plus an offline
  summary adapter.
- [ ] Migrate telemetry/platform/serving adapters after raw-output parity tests.

## Non-goals

- no deletion of historical data during migration;
- no silent change of SLO semantics or denominator definitions;
- no claim that random-weight measurements establish model quality;
- no automatic submission of large model files or telemetry logs to GitHub.

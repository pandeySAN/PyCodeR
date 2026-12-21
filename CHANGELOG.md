# Changelog

## [3.0.0] — PyCodeR 3.0 (Engineering Upgrade)

### New in 3.0

**Packaging & distribution**
- Added `pyproject.toml` (primary packaging metadata) with `py.typed` marker.
- Published on Python 3.10–3.13; classifiers updated.
- Two console commands: `pycoder` (recommended) and `pylint-pro` (legacy).

**CLI (`pycoder`)**
- New subcommands: `scan`, `check`, `fix`, `report`, `rules`, `cache`, `benchmark`.
- `--jobs` / `-j` for parallel file analysis.
- `--config` to load `.pylintpro.toml` / `pycoder.toml`.
- `--fail-on` for machine-readable exit codes by minimum severity.
- Legacy `pylint-pro <path> [flags]` interface preserved for backwards compat.

**Configuration**
- `.pylintpro.toml` / `pycoder.toml` support: `enable`, `disable`, `exclude`,
  `cache_dir`, per-rule `severity`/`enabled`/config.

**Analysis engine (correctness & accuracy)**
- Branch- and path-sensitive undefined-variable detection.
- Argument-count matching with defaults, keywords, `*args`/`**kwargs`.
- Framework-aware dead-code and unused-symbol detection (Flask/FastAPI routes,
  pytest tests/fixtures, Django views).
- Scope-aware symbol resolution; `except X as e`, walrus, `__future__`, and
  type-annotation-only imports handled.

**Type inference**
- Branch-sensitive inference with union and optional/nullable types.
- Function argument and return-type inference.
- `Optional[X]`, `Union[X, Y]`, decorators, closures, generators, async.

**Security analysis (interprocedural taint tracking)**
- Sources (`input()`, `request.args.get()`, file/socket reads, …) tracked to
  sinks (`os.system`, `subprocess.*`, `cursor.execute`, `eval`, `exec`,
  `pickle.load(s)`, `yaml.load`, …) across function calls.
- Source-to-sink data-flow traces on every taint finding (SARIF code flows).
- Sanitizers recognized (`str`, `int`, parameterised queries, …) so sanitised
  values are not reported.
- New rules: SEC003–SEC012 (hardcoded credentials, dangerous functions, path
  traversal, SSRF, unsafe deserialization, weak crypto, insecure temp files,
  improper TLS, sensitive-data exposure, unsafe subprocess).

**Rule engine**
- Stable rule IDs, categories, tags, per-rule severity, precision/recall
  tracking, extensible custom rules without touching the core engine.
- Inline suppression comments: `# pycoder: ignore` / `# pycoder: ignore SEC001`.

**Auto-fixing**
- Dry-run mode with unified-diff previews.
- Multiple-fix conflict detection (keeps highest-confidence fix).
- Syntax validation after modification; rollback on failure.
- Applied vs. skipped fix reporting.

**Performance & caching**
- Content-hash cache with dependency-aware invalidation (config / rule changes
  invalidate stale entries).
- Parallel file analysis.

**Reporting**
- Console, JSON, HTML and SARIF 2.1.0 reports.
- JSON reports include severity, rule, category and confidence distributions.
- SARIF reports include source-to-sink data-flow traces (code flows).

**Testing & evaluation**
- Evaluation framework with precision / recall / F1 / FP-rate / FN-rate per
  rule category against a curated ground-truth corpus.
- Regression fixtures for false positives, security fixtures, auto-fix tests,
  cache-invalidation tests, SARIF tests.

### Breaking changes
- None to the public Python API or the legacy `pylint-pro` CLI.
- `pylint_pro.detectors.security.scan_security` now returns `Diagnostic`
  objects (still accepted by the engine) instead of plain dicts.

### Removed
- The legacy `analysis/interprocedural.py` taint sink reporting is superseded
  by the new `analysis/taint.py` engine (used by the security detector). The
  module remains importable for direct use.

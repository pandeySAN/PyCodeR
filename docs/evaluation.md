# Evaluation

## Methodology

PyLint Pro was run (cold cache, no cache) against two real open-source
repositories cloned shallowly into a temp folder:

| Repository | Version | Commit | Files analysed | Cold time | Cached time | Speedup |
|------------|---------|--------|----------------|-----------|-------------|---------|
| requests   | 2.34.2  | 3c7baaa | 37             | 9.84s     | 1.12s       | 8.78x   |
| flask      | 3.2.0.dev | 49943b5 | 83             | 7.83s     | 2.73s       | 2.87x   |

Times are end-to-end (parse + CFG + dataflow + all detectors), measured on
this machine with Python 3.13. Cached time re-uses results from the cold run
via the content-hash JSON cache.

## Benchmark results (generated files)

| Lines | Avg time (s) | Min (s) | Max (s) |
|-------|--------------|---------|---------|
| 100   | 0.017        | 0.015   | 0.019   |
| 500   | 0.129        | 0.121   | 0.137   |
| 1000  | 0.313        | 0.254   | 0.355   |
| 5000  | 12.16        | 10.86   | 13.53   |

Cache impact on a 1000-line generated file (5 runs):
- Without cache: 0.508s avg
- With cache: 0.035s avg
- Speedup: 14.40x

## Issues per category (cold run, real repos)

| Category | requests | flask | Total |
|----------|----------|-------|-------|
| undefined_variable | 2210 | 1882 | 4092 |
| unused | 392 | 1037 | 1429 |
| dead_code | 370 | 787 | 1157 |
| complexity | 36 | 44 | 80 |
| arg_count_mismatch | 16 | 24 | 40 |
| security | 9 | 7 | 16 |
| **Total** | **3033** | **3781** | **6814** |

"unused" combines unused_import, unused_function, unused_class, unused_variable.
"complexity" combines long_function, high_complexity, deep_nesting.
"dead_code" combines unreachable_block, code_after_terminator.
"security" combines dangerous_function, sql_injection, hardcoded_password,
hardcoded_secret, pickle_loads, etc.

## Historical baseline — manual false-positive review (pre-fix)

A stratified random sample of **116 findings** (20 per category where available;
all 16 security findings since fewer than 20 exist) across the real-repo output
was manually inspected against source context to classify each as a false
positive (FP) or true positive (TP). **These are pre-fix results measured
against the v2.0 implementation, before the argument-count, framework-aware,
and undefined-variable fixes described below.**

| Category | Sample | FP | FP rate |
|----------|--------|----|---------|
| arg_count_mismatch | 20 | 19 | 95.0% |
| complexity | 20 | 0 | 0.0% |
| dead_code | 20 | 20 | 100.0% |
| security | 16 | 0 | 0.0% |
| undefined_variable | 20 | 17 | 85.0% |
| unused | 20 | 11 | 55.0% |
| **Overall** | **116** | **67** | **57.8%** |

Key observations (historical, pre-fix):

- **arg_count_mismatch (95% FP):** Almost entirely false positives because the
  analyzer did not model default argument values or keyword arguments. A call
  like `f(a, b, c=1)` where `f(a, b, c=2)` is defined was flagged because the
  analyzer counted only positional arguments (`len(node.args)`), missing the
  keyword argument and the default value. The single TP was a method call
  genuinely missing required arguments (`invoke` missing `app` and `runner`).

- **dead_code (100% FP):** All 20 sampled findings were function entry blocks
  flagged as unreachable. These are functions called dynamically by frameworks
  (Flask route handlers, pytest test functions, Werkzeug converters, error
  handlers) that the single-file static analysis cannot see being invoked.

- **undefined_variable (85% FP):** Mostly false positives from imported module
  names (`flask`, `requests`, `pytest`, `time`), `except X as e` names, module-
  level names used inside functions, and the walrus operator.

- **unused (55% FP):** False positives were mostly functions invoked by
  frameworks (Flask route handlers, test functions, pytest fixtures, error
  handlers, View methods, converter methods) and imports used only in type
  annotations (`from __future__ import annotations`, `TypeVar`).

- **complexity (0% FP):** All findings are accurate complexity/length
  measurements. Long functions and deep nesting are real code properties,
  though whether they constitute "bugs" is subjective.

- **security (0% FP):** All findings are genuine security concerns:
  `pickle.loads()`, `exec()`, `eval()`, `__import__()`, and hardcoded
  passwords. Even in test code, these are real security patterns.


## Post-fix re-evaluation (current implementation)

The fixes below address the historical false positives above. Each is backed by
code in the repository and verified by tests.

### Implemented fixes

| Historical FP source | Fix | Code |
|----------------------|-----|------|
| Arg-count mismatches (95% FP) | Model default arguments, keyword arguments, `*args`/`**kwargs`; skip external/unknown functions | `src/detectors/type_checker.py::_check_arg_counts` |
| Dead-code on framework entry points (100% FP) | Recognize Flask/FastAPI routes, pytest fixtures/tests, Django views via decorator/name patterns | `src/detectors/dead_code.py` |
| Undefined-variable on imports / module-level / except-as / walrus (85% FP) | Resolve imported module names, module-level variables, `except X as e` handler names, walrus targets | `src/analysis/reaching_defs.py` |
| Unused-symbol on frameworks / `__future__` / type annotations (55% FP) | Recognize framework entry points, `from __future__` imports, type-annotation-only names | `src/detectors/unused_vars.py` |

### Reproducible post-fix measurement (regression fixtures)

The regression fixtures in `tests/fixtures/` encode exactly the historical FP
sources above (imported modules, module-level vars, except-as, walrus, function
params, defaults, lambdas, comprehensions, try/except, with, global/nonlocal,
decorators, nested scopes, and clean code). Running the current analyzer over
all 11 fixtures produces:

| Metric | Value |
|--------|-------|
| Regression fixtures analyzed | 11 |
| Total issues | 39 |
| `undefined_variable` issues | 2 |
| Of which are true positives | 2 (`undefined_name`, `y`) |
| Of which are false positives | 0 |
| **undefined-variable FP rate** | **0.0%** |

The two remaining `undefined_variable` reports are genuine: `undefined_name`
(used before definition) in `regress_undefined_fp.py` and `y` (genuinely
undefined inside a nested function) in `regress_nested_scopes.py`. Every name
that was a historical false positive — `os`, `sys`, `Path`, `MODULE_CONST`,
`exc`, `line`, `n`, `SomeType` — is no longer flagged.

This is a targeted regression measurement, not a full re-review of the 116
real-repo findings; the historical 57.8% figure remains the best published
whole-repo baseline until a fresh stratified manual review is completed.



## Known misses

- Type inference is limited to constants and a few builtin constructors; it
  does not catch most attribute/type errors beyond `None.upper()`-style cases.
  Cross-module type propagation is not yet implemented.
- Cross-file analysis only resolves imports to files inside the scanned
  directory tree; imports from site-packages are not followed.
- Dead-code analysis now recognizes framework entry points (Flask/FastAPI
  route handlers, pytest test functions and fixtures, Django views) and does
  not flag them as unreachable. Genuinely unreachable blocks within functions
  (e.g. code after a `return`/`raise`) are still reported.
- Undefined-variable detection now resolves imported module names,
  module-level variables, `except X as e` handler names, and walrus operator
  targets. Remaining limitations: cross-module imports and `TYPE_CHECKING`-only
  names may still cause false positives.
- Interprocedural dataflow analysis is implemented (call graph, taint
  propagation, return-value propagation) but is context-insensitive: each
  function is summarized once and call-site sensitivity is not implemented.
- `unused` analysis now recognizes framework entry points (Flask/FastAPI
  routes, pytest fixtures/tests, Django views), `from __future__` imports,
  and names used only in type annotations. Remaining limitations: external
  calls to public APIs (methods on classes meant for subclassing, signal
  handlers, etc.) and `TYPE_CHECKING`-only imports are not seen.
- Argument-count matching now models defaults, `*args`/`**kwargs`, and keyword
  arguments, but remains intraprocedural (calls to functions defined in other
  files are not checked).

## Detailed per-item review

The detailed per-item review is recorded in `docs/review_sample_v2.txt`, with
machine-readable records in `docs/review_sample_v2.jsonl`.

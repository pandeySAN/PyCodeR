# PyCodeR 3.0

**PyCodeR** is the project and repository name; **PyLint Pro** is the analyzer's
display name and legacy CLI command (`pylint-pro`). Both refer to the same
tool. The new command name is **`pycoder`**.

A production-grade Python static-analysis and code-intelligence platform that
combines AST parsing, control-flow and data-flow analysis, interprocedural
taint tracking, type inference, an extensible rule engine, safe auto-fixing,
incremental caching, and SARIF reporting.

## Installation

```bash
git clone https://github.com/pandeySAN/PyCodeR
cd PyCodeR
pip install -e .
```

This provides two console commands: `pycoder` (recommended) and `pylint-pro`
(legacy, backwards compatible).

## Quick Start

```bash
# Analyze a single file
pycoder scan myfile.py

# Analyze an entire project
pycoder scan src/

# Analyze and fail CI on errors or worse
pycoder check src/ --fail-on error

# JSON report (machine-readable)
pycoder scan src/ --format json --output report.json

# SARIF report (GitHub Code Scanning)
pycoder scan src/ --format sarif --output report.sarif

# Preview auto-fixes (dry-run)
pycoder fix src/ --dry-run

# Apply safe auto-fixes
pycoder fix src/

# List available rules
pycoder rules

# Cache statistics / clearing
pycoder cache stats
pycoder cache clear

# Performance benchmarks
pycoder benchmark
```

The legacy `pylint-pro` flag-based interface still works:

```bash
pylint-pro myfile.py --format json --output report.json
pylint-pro src/ --enable security,dead_code --disable complexity
```

## Features

### 1. Logic & correctness analysis
- Undefined-variable / use-before-definition detection (branch- and path-sensitive)
- Argument-count mismatch (models defaults, keywords, `*args`/`**kwargs`)
- Unreachable and dead-code detection (framework-aware: Flask/FastAPI routes,
  pytest tests/fixtures, Django views)
- Infinite-loop detection

### 2. Type analysis
- Branch-sensitive type inference with union types
- Optional / nullable type handling (`Optional[X]`, `Union[X, Y]`)
- Possible and definite `None` dereference detection
- Function argument and return-type inference
- Missing return-type annotation detection

### 3. Security analysis (interprocedural taint tracking)
Tracks untrusted data from sources to sinks across function calls and modules,
with source-to-sink traces in every finding:

- SQL injection (SEC001), command injection (SEC002), path traversal (SEC005)
- SSRF (SEC006), unsafe deserialization (SEC007), weak cryptography (SEC008)
- Hardcoded credentials and secrets (SEC003)
- Dangerous dynamic execution (SEC004: eval/exec/pickle/...)
- Improper TLS verification (SEC010)
- Sensitive-data exposure (SEC011)
- Unsafe subprocess / shell=True (SEC012)

Recognizes common sanitizers (e.g. `str()`, `int()`, parameterised queries) so
properly sanitised values are not reported.

### 4. Maintainability
- Unused variable, import, function and parameter detection
- Cyclomatic complexity, nesting depth, function length

### 5. Rule engine
- Stable rule IDs (PY001…, TYPE001…, SEC001…, PERF001…)
- Per-rule severity, tags, enable/disable
- Per-project configuration via `.pylintpro.toml`
- Inline suppression comments (`# pycoder: ignore`, `# pycoder: ignore SEC001`)
- Directory and file exclusions

### 6. Auto-fixing
- Safe, deterministic transformations (unused imports, unused variables)
- Dry-run mode with unified-diff previews
- Multiple-fix conflict detection
- Syntax validation after modification; rollback on failure
- Reporting of applied vs. skipped fixes

### 7. Performance & caching
- Content-hash cache with dependency-aware invalidation (config / rule changes
  invalidate stale entries)
- Parallel file analysis (`--jobs`)
- Incremental re-analysis of changed files

### 8. Reporting & integrations
- Console, JSON, HTML and SARIF 2.1.0 reports
- JSON reports include severity, rule, category and confidence distributions
- SARIF reports include source-to-sink data-flow traces (code flows)
- Git changed-file analysis, pre-commit and GitHub Actions ready
- Machine-readable exit codes

## Features

### 1. Logic Error Detection

Catches bugs that static type checkers miss:

```python
def process(data):
    result = None
    if data:
        result = data.strip()
    return result.upper()  # ❌ May be None!
```

**PyLint Pro detects:**
```
ERROR: Line 5: Calling 'upper' on potentially None object 'result'
```

### 2. Dead Code Detection

```python
def example():
    return True
    print("Never executed")  # ❌ Unreachable code
```

### 3. Infinite Loop Detection

```python
while True:
    process_data()
    # ❌ No break statement - infinite loop!
```

### 4. Cross-File Analysis **[NEW in v2.0]**

Detects unused imports across your entire codebase:

```python
# utils.py
from requests import get, post  # 'post' is imported but never used anywhere

# main.py
from utils import undefined_function  # ❌ Not defined in utils.py
```

### 5. Security Scanning

- SQL injection patterns (taint-aware, traces untrusted input to `execute()`)
- Command injection vulnerabilities (taint-aware, traces `input()` to `os.system()`)
- Hardcoded secrets (passwords, API keys, tokens)
- Dangerous function usage (eval, exec, pickle.loads)
- Path traversal, SSRF, unsafe deserialization, weak cryptography rules

### 6. Interprocedural Dataflow Analysis **[NEW]**

- Function call graph generation
- Taint propagation through assignments and function calls
- Cross-function undefined variable detection
- Unused parameter detection
- Return-value propagation

### 7. Branch-Sensitive Type Inference **[NEW]**

- `if/else` branch-sensitive type tracking with union types
- Function return-type inference
- Parameter and argument type tracking
- Optional/nullable type detection
- List and dictionary element type inference
- Possible `None` dereference detection

### 8. Auto-Fixing **[NEW]**

- Remove unused imports safely
- Remove unused local variables
- Preview changes with `--fix --dry-run` (unified diff)
- Apply with `--fix`

### 9. Performance Caching **[NEW in v2.0]**

Only re-analyzes files that changed:

```bash
# First run: analyzes everything
pylint-pro src/

# Second run: uses cache (only re-analyzes changed files)
pylint-pro src/
```

## Advanced Usage

### CI/CD Integration

PyLint Pro returns non-zero exit codes when errors are found:

```bash
# In your CI pipeline
pylint-pro src/ --format json --output report.json
if [ $? -ne 0 ]; then
    echo "Analysis failed - fix issues before merging"
    exit 1
fi
```

### GitHub Actions

Add to `.github/workflows/analysis.yml`:

```yaml
- name: Run PyLint Pro
  run: |
    pip install -e .
    pylint-pro src/ --format json --output report.json
```

See [.github/workflows/pylint-pro.yml](.github/workflows/pylint-pro.yml) for full example.

### Pre-commit Hooks

Install the git hook:

```bash
python hooks/install-hook.py
```

Or use with pre-commit framework:

```yaml
# .pre-commit-config.yaml
repos:
  - repo: local
    hooks:
      - id: pylint-pro
        name: PyLint Pro
        entry: pylint-pro
        language: system
        types: [python]
```

### Rule Configuration

```bash
# Run only security and dead code checks
pylint-pro src/ --enable security,dead_code

# Disable complexity checking
pylint-pro src/ --disable complexity

# Available rules (rule ID → description → category → default severity):

| Rule ID   | Name                      | Category       | Severity  |
|-----------|---------------------------|----------------|-----------|
| PY001     | undefined_variable        | correctness    | error     |
| PY002     | unused_variable           | maintainability| warning   |
| PY003     | unreachable_code          | correctness    | warning   |
| PY004     | unused_import             | maintainability| warning   |
| PY005     | unused_function           | maintainability| info      |
| PY006     | arg_count_mismatch        | correctness    | error     |
| PY007     | infinite_loop             | correctness    | error     |
| TYPE001   | possible_none_dereference | type           | error     |
| TYPE002   | type_mismatch             | type           | warning   |
| TYPE003   | missing_return_type       | type           | info      |
| SEC001    | sql_injection             | security       | critical  |
| SEC002    | command_injection         | security       | critical  |
| SEC003    | hardcoded_credentials     | security       | high      |
| SEC004    | dangerous_function        | security       | high      |
| SEC005    | path_traversal            | security       | high      |
| SEC006    | ssrf                      | security       | high      |
| SEC007    | unsafe_deserialization    | security       | high      |
| SEC008    | weak_cryptography         | security       | warning   |
| SEC009    | insecure_temp_file        | security       | warning   |
| SEC010    | improper_tls_verification | security       | high      |
| SEC011    | sensitive_data_exposure   | security       | warning   |
| SEC012    | unsafe_subprocess         | security       | high      |
| PERF001   | n_plus_one_query          | performance    | warning   |
| PERF002   | inefficient_string_concat | performance    | info      |
| PERF003   | nested_loop               | performance    | info      |

Rule IDs can also be used directly:

```bash
pylint-pro src/ --enable TYPE001,SEC001,PY001
pycoder scan src/ --enable SEC005,SEC006
```
```

### Output Formats

**Console** (default):
```bash
pylint-pro myfile.py
```

**JSON** (for tooling integration):
```bash
pylint-pro src/ --format json --output report.json
```

**HTML** (for reports):
```bash
pylint-pro src/ --format html --output report.html
```

## Architecture

```
Input Files
    ↓
AST Parser ─────────→ Symbol Table
    ↓                      ↓
CFG Builder ←──────────────┘
    ↓
Call Graph ─────────→ Dataflow Analysis
    ↓                      ├─→ Liveness Analysis
Taint Analysis ←───────────┤─→ Reaching Definitions
                           └─→ Interprocedural propagation
    ↓
Pattern Detectors
    ├─→ Dead Code
    ├─→ Type Errors
    ├─→ Security Issues
    ├─→ Complexity
    └─→ Cross-File Analysis
    ↓
Issue Reports
```

### Key Components

**AST Parser**: Converts Python source into abstract syntax tree
**CFG Builder**: Constructs control flow graph with basic blocks
**Call Graph**: Resolves function call relationships for interprocedural analysis
**Symbol Table**: Tracks variable scopes and definitions
**Dataflow Analysis**: Computes liveness, reaching definitions, and taint propagation
**Taint Analysis**: Tracks untrusted input from sources to security-sensitive sinks
**Detectors**: Pattern-based issue detection
**Cache System**: Stores analysis results keyed by file hash

## Performance

Measured on this machine (Python 3.13), end-to-end (parse + CFG + dataflow +
all detectors). The full benchmark methodology and real-repo measurements are
published in `docs/evaluation.md`; the tables below are reproduced here for
quick reference.

Generated files (cold, avg of 3 runs):

| Lines | Avg time (s) | Min (s) | Max (s) |
|-------|--------------|---------|---------|
| 100   | 0.017        | 0.015   | 0.019   |
| 500   | 0.129        | 0.121   | 0.137   |
| 1000  | 0.313        | 0.254   | 0.355   |
| 5000  | 12.16        | 10.86   | 13.53   |

Cache impact on a 1000-line generated file (avg of 5 runs):

| Mode   | Avg time (s) |
|--------|--------------|
| No cache | 0.508       |
| Cache    | 0.035       |
| Speedup  | 14.40x      |

Real open-source repos (cold vs cached):

| Repository | Version | Files | Cold time | Cached time | Speedup |
|------------|---------|-------|-----------|-------------|---------|
| requests   | 2.34.2  | 37    | 9.84s     | 1.12s       | 8.78x   |
| flask      | 3.2.0.dev | 83  | 7.83s     | 2.73s       | 2.87x   |

Run benchmarks yourself:

```bash
python benchmarks/run_benchmarks.py
```

## Accuracy

Two manual false-positive reviews are published. The README sample below is the
**v2.0 baseline**; `docs/evaluation.md` is the **more comprehensive current
assessment**.

### README sample — v2.0 baseline (50 findings, 26% FP)

A stratified random sample of 50 findings produced against real repos
(requests 2.34.2, flask 3.2.0.dev) gave the following false-positive rates per
detector:

| Category | Sample | FP | FP rate |
|----------|--------|----|---------|
| arg_count_mismatch | 6 | 6 | 100% |
| unused | 14 | 6 | 42.9% |
| undefined_variable | 14 | 1 | 7.1% |
| dead_code | 8 | 0 | 0% |
| security | 6 | 0 | 0% |
| **Overall** | **50** | **13** | **26%** |

"unused" combines unused_import, unused_function, unused_class, unused_variable.

Arg-count mismatches were mostly FP because the analyzer counted only positional
arguments, missing default values, keyword arguments, `*args` and `**kwargs`.
This is now fixed: default arguments, keyword arguments, `*args`/`**kwargs` and
calls to external functions are modeled (see `pylint_pro/detectors/type_checker.py`).

Unused-symbol reports were partly FP because pytest test functions and dunder
methods are referenced by frameworks rather than by static source references.
Framework entry points (Flask/FastAPI routes, pytest fixtures/tests, Django
views) are now recognized as used.

### Current assessment — `docs/evaluation.md` (116 findings, 57.8% FP)

The larger manual review covering all six detector categories is the more
comprehensive and current assessment, with per-item reasoning recorded in
`docs/evaluation_sample.md`. Its key findings:

| Category | Sample | FP | FP rate |
|----------|--------|----|---------|
| arg_count_mismatch | 20 | 19 | 95.0% |
| complexity | 20 | 0 | 0.0% |
| dead_code | 20 | 20 | 100.0% |
| security | 16 | 0 | 0.0% |
| undefined_variable | 20 | 17 | 85.0% |
| unused | 20 | 11 | 55.0% |
| **Overall** | **116** | **67** | **57.8%** |

**Implemented improvements** (now in the codebase):
- **Argument-count matching** models defaults, keyword arguments, `*args` and
  `**kwargs`; calls to external/unknown functions are not flagged.
- **Framework-aware dead-code detection** recognizes Flask/FastAPI route
  handlers, pytest test functions and fixtures, and Django views, so they are
  not flagged as unreachable.
- **Undefined-variable detection** resolves imported module names, module-level
  variables, `except X as e` handler names, and walrus operator targets.
- **Unused-symbol detection** recognizes framework entry points, `from __future__`
  imports, and names used only in type annotations.

**Remaining limitations** (targeted at v2.1+):
- Argument-count matching and undefined-variable checks remain intraprocedural;
  calls to functions defined in other files are not checked.
- Cross-module imports and `TYPE_CHECKING`-only names may still cause false
  positives.
- Dead-code and unused-symbol analysis do not see cross-module references
  (e.g. public API methods meant for subclassing, signal handlers).

See `docs/evaluation.md` for full benchmark numbers, repo versions, per-category
issue counts on real repos, and the list of known misses.


## Limitations & Known Issues

**Honest assessment:**

1. **Type inference is intraprocedural** - doesn't match mypy's sophistication. We use CFG-aware heuristics within each function but no cross-module type propagation.

2. **Cross-file analysis is local** - only analyzes files in the current directory tree. Can't follow imports to site-packages.

3. **Interprocedural analysis is context-insensitive** - each function is analyzed once with a summary; call-site sensitivity is not implemented.

4. **Some false positives** - Dataflow analysis is conservative. May flag valid code patterns.

5. **Python 3.10+ only** - Uses AST features not available in older versions.

6. **Performance** - Complex files (>5000 lines) can be slow. Cache helps but first run is heavy.

**Use PyCodeR for:** Logic errors, security issues, taint tracking, code quality checks
**Use mypy for:** Comprehensive type checking
**Use black for:** Code formatting

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/

# With coverage
coverage run -m pytest tests/
coverage report

# Run benchmarks
python benchmarks/run_benchmarks.py

# Clear cache
pylint-pro --clear-cache
```

## Project Structure

```
pylint-pro/
├── pylint_pro/
│   ├── parser/          # AST parsing, symbol tables
│   ├── cfg/             # Control flow graph construction
│   ├── analysis/        # Dataflow analysis (liveness, reaching defs, cross-file)
│   ├── detectors/       # Issue detection modules
│   ├── reporters/       # Output formatters (console, JSON, HTML)
│   ├── cache.py         # Analysis result caching
│   └── cli.py           # Command-line interface
├── tests/               # Test suite
├── benchmarks/          # Performance tests
├── hooks/               # Git hook installers
└── .github/workflows/   # CI configuration
```

## Contributing

Contributions welcome! Areas for improvement:

- Better type inference
- More security patterns
- IDE integrations
- Performance optimizations

Please include tests for new features.

## License

MIT License - see LICENSE file

## FAQ

**Q: How is this different from Pylint?**
A: PyLint Pro focuses on deep semantic analysis (CFG, dataflow) while Pylint is primarily style-focused. We catch different types of bugs.

**Q: Can I use this in production?**
A: Yes, but understand the limitations. It's a complementary tool, not a replacement for mypy or other linters.

**Q: Why build this instead of contributing to existing tools?**
A: This is a learning/portfolio project demonstrating compiler theory and static analysis techniques. Different architecture than existing tools.

**Q: Does it support Python 2?**
A: No. Python 3.10+ only.

## Roadmap

The Features section above documents what is **implemented** in v2.0
(cross-file analysis, interprocedural dataflow, branch-sensitive type
inference, auto-fixing, performance caching, framework-aware dead-code and
unused-symbol detection). The items below are **planned** for future releases:

- [ ] VSCode extension
- [ ] Better type inference using constraint solving (v2.2)
- [ ] Parallel file analysis (v2.2)
- [ ] Configuration file support (`.pylintpro.json`)
- [ ] More auto-fix capabilities
- [ ] Integration with Language Server Protocol (v3.0)
- [ ] GitHub Code Scanning integration (v3.0)
- [ ] Advanced dashboard and historical issue tracking (v3.0)


[![Architecture diagram of pandeysan/pycoder](https://gitdiagram.com/pandeysan/pycoder/diagram.png)](https://gitdiagram.com/pandeysan/pycoder?utm_source=readme&utm_medium=picture)

---

**Built to demonstrate:** Compiler theory, static analysis, dataflow algorithms, and production software engineering practices.


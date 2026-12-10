# PyLint Pro v2.0

**PyCodeR** is the project and repository name; **PyLint Pro** is the analyzer's
display name and CLI command (`pylint-pro`). Both refer to the same tool.

A static code analyzer for Python that goes beyond traditional linters by combining AST parsing, control flow analysis, and dataflow analysis to catch logic errors, security issues, and code quality problems.

## Why PyLint Pro?

Most linters focus on style and simple pattern matching. PyLint Pro performs **deep semantic analysis**:

- **Control Flow Analysis**: Builds CFG to detect unreachable code and infinite loops
- **Dataflow Analysis**: Tracks variable definitions and uses to find bugs like using variables before assignment
- **Cross-File Analysis**: Detects unused imports and undefined symbols across your entire project
- **Security Scanning**: Identifies SQL injection, command injection, and hardcoded secrets
- **Smart Caching**: Only re-analyzes files that changed, making it fast for large projects

### How it compares

PyLint Pro is a small, stdlib-only static analyzer that focuses on control-flow
and dataflow bugs (use-before-assignment, possible `None` dereferences,
unreachable code, infinite loops) plus pattern-based security checks. It is not
a replacement for mature linters:

- **Pylint** does style, convention, some flow analysis, and limited
  cross-file checks. PyLint Pro catches a different, complementary set of
  logic bugs.
- **Flake8** (PyFlakes + pycodestyle) catches undefined names and unused
  imports. PyLint Pro adds CFG/dataflow reasoning on top.

PyLint Pro's strengths are its CFG builder, reaching-definitions and liveness
analyses, and its optional result cache. Its limitations are listed below.

## Installation

```bash
git clone https://github.com/pandeySAN/PyCodeR
cd PyCodeR
pip install -e .
```

## Quick Start

```bash
# Analyze single file
pylint-pro myfile.py

# Analyze entire project
pylint-pro src/

# Generate JSON report
pylint-pro src/ --format json --output report.json

# Generate SARIF report (for GitHub Code Scanning)
pylint-pro src/ --format sarif --output report.sarif

# Only run specific checks
pylint-pro src/ --enable security,dead_code

# Disable certain checks
pylint-pro src/ --disable complexity

# Preview auto-fixes (dry-run)
pylint-pro src/ --fix --dry-run

# Apply auto-fixes
pylint-pro src/ --fix

# Show cache statistics
pylint-pro --cache-stats

# Clear cache
pylint-pro --clear-cache

# Disable caching for a single run
pylint-pro src/ --no-cache
```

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

# Available rules (legacy names and rule IDs):
#   Legacy name   Rule ID     Description
#   -----------   -------     -----------
#   unused_vars   PY002       Unused variable
#   dead_code     PY003       Unreachable code
#   infinite_loop PY007       Infinite loop
#   type_check    TYPE001     Possible None dereference
#   security      SEC001      SQL injection / command injection
#   complexity    PERF001     Performance issues
#   undefined_vars PY001      Undefined variable
#   cross_file    PY004       Unused import

# Rule IDs can also be used directly:
pylint-pro src/ --enable TYPE001,SEC001,PY001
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
| requests   | 2.34.2  | 37    | 17.80s    | 2.85s       | 6.25x   |
| flask      | 3.2.0.dev | 83  | 16.27s    | 6.96s       | 2.34x   |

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

5. **Python 3.8+ only** - Uses AST features not available in older versions.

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
A: No. Python 3.8+ only.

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


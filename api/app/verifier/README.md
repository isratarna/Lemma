# Answer verifier (`app.verifier`)

Selling point 2 from PLAN.md: *numerical answers are re-computed with code, and errors in
the slides get flagged.* This package is a pure library: no database, no routes. The next
phase wires it into the API and the MCP `verify_answer` tool.

## Design

```
verify_answer(question, candidate, context, llm, sandbox)
  1. parse candidate            answers.parse_answer      prose/proof/"see graph" -> unverifiable, no LLM call
  2. LLM writes a program       tier "smart", structured  SolutionProgram{verifiable, reason, code}
  3. run it in the sandbox      Sandbox.run               stdout's last line: {"value","unit","exact"}
     crash / timeout / no JSON  -> traceback back to the LLM, retry (max_retries, default 2)
  4. optional second program    INDEPENDENT_SYSTEM prompt  different method; if the two differ -> unverifiable
  5. compare                    answers.compare_answers   agrees | disagrees | unverifiable
```

- The program-writing LLM **never sees the candidate**, so it cannot just agree with it.
- `check_slide_example(slide_text, llm, sandbox)` extracts worked numerical claims
  (`claim`, `stated_value`, `inputs`, a self-contained `question`; tier `fast`), runs each
  through `verify_answer` with the stated value as the candidate and the slide as context,
  and returns a `SlideIssue` for every `disagrees`. The independent second solution is on
  by default here, because a flagged slide error is shown to students. `check_slide()`
  returns the same plus every claim's full `Verification` (for the errata list and evals).
- `answers.py` does the parsing and comparison: numbers, fractions, percentages,
  scientific notation (`2.5e-1`, `2.5 × 10^-1`), unicode (`≈`, `−`, `²`, `½`, `π`, `√`),
  LaTeX (`\frac`, `\sqrt[n]`, `\binom`, `\boxed`, `\text`), mixed numbers, thousands
  separators, simple units (`units.py`: SI prefixes, `km/h`, `J/(mol K)`, `%`, `°C`,
  currencies), symbolic expressions (equivalence by numeric sampling, with sympy `simplify`
  as a fallback), unordered value lists (`x = 2 or x = 3`) and labelled parts
  (`(a) 0.3 (b) 0.7`).
- **Tolerance** (`Tolerance(rel=1e-6, abs=1e-12, allow_rounding=True)`, defaults from
  `VERIFIER_REL_TOL` / `VERIFIER_ABS_TOL`): a candidate that is evidently rounded may be
  off by half a unit in its last place. That covers decimals with two or more significant
  figures (`0.518`, `0.33`), integers with a unit (`52%`, `18 m/s`), anything marked
  approximate (`≈0.3`), and explicit `to 3 dp` / `3 s.f.`. `0.5` for 0.518 disagrees, and
  so does `0.517` (truncated, not rounded).

## Public API

```python
from app.verifier import (
    verify_answer, check_slide_example, check_slide, compare_answers, parse_answer,
    get_sandbox, LocalSubprocessSandbox, DockerSandbox, Tolerance,
)

verify_answer(question: str, candidate: str | None, context: str | None, llm, sandbox, *,
              independent_check=False, tolerance=None, max_retries=None, timeout_s=None,
              mem_mb=None, tier="smart", settings=None) -> Verification
check_slide_example(slide_text: str, llm, sandbox, **check_slide_kwargs) -> list[SlideIssue]
check_slide(slide_text, llm, sandbox, *, independent_check=True, max_claims=8,
            extract_tier="fast", tolerance=None, settings=None) -> SlideCheck
compare_answers(candidate: str | Answer, reference: str | float | Answer,
                tol: Tolerance | None = None) -> Comparison
Sandbox.run(code: str, timeout_s=10.0, mem_mb=512) -> SandboxResult
get_sandbox(settings=None) -> Sandbox        # VERIFIER_SANDBOX = "local" | "docker"
```

Result shapes (all Pydantic, so `model_dump(mode="json")` works):

- `Verification{verdict: "agrees"|"disagrees"|"unverifiable", reason, question, candidate,
  computed: ComputedAnswer{value, unit, exact, display} | None, comparison: Comparison |
  None, primary: SolutionRun | None, independent: SolutionRun | None, solutions_agree,
  attempts, usage: UsageTotal{calls, totals{input_tokens, output_tokens, cost_usd, ...}},
  duration_ms, prompt_version}` and `.corrected_answer()`.
- `SolutionRun{approach, verifiable, reason, program, output, attempts: [Attempt{number,
  code, result: SandboxResult, error}]}`
- `SandboxResult{stdout, stderr, exit_code, timed_out, duration_ms, output_truncated}`
- `Comparison{match: bool | None, reason, candidate_value, reference_value, abs_error,
  rel_error, parts}`
- `SlideIssue{claim, stated, computed, explanation, confidence, inputs}`

`llm` is anything with the `generate` / `generate_json` methods of `app.ai.base.LLM`
(declared structurally in `llm.py`; this package never imports `app.ai`). LLM errors and
`SandboxError` (e.g. docker missing) propagate. Everything about the *answer* ends up in
the result.

With `candidate=None` the verdict is `unverifiable` ("computed value only") and `computed`
holds the answer.

## Threat model

The programs are written by an LLM whose prompt contains untrusted text (student input,
slides, past papers), so assume prompt injection: the code may try to read secrets,
reach the network, write files, fork-bomb, spin forever or print gigabytes.

| Control | Local (dev) | Docker (prod) |
|---|---|---|
| Secrets | empty env; `-I` ignores `PYTHON*` vars | container gets no host env |
| Network | audit hook blocks `socket.*`, `urllib`, `http` | `--network none` |
| Processes | hook blocks `subprocess`, `os.system/exec/spawn/fork/kill`, `_winapi.CreateProcess`; `RLIMIT_NPROC=0` on POSIX | `--pids-limit`, `--cap-drop ALL`, `no-new-privileges`, `--user nobody` |
| File writes | hook: only inside a fresh temp dir, deleted afterwards | `--read-only` root, `noexec` tmpfs `/tmp` only |
| File reads | hook: Python install tree + temp dir only (so `api/.env` is unreadable) | image contains nothing else |
| CPU / time | parent wall-clock timeout + kill; `RLIMIT_CPU` on POSIX | same timeout + `docker kill`; `--cpus`, `--ulimit cpu` |
| Memory | `RLIMIT_AS` on POSIX; **none on Windows** | `--memory` (= `--memory-swap`) |
| Output | parent caps each stream (64 KiB) and kills on overflow | same |
| Native escapes | hook blocks `ctypes` dlopen/dlsym/calls (except `cast`), `gc` object walks | container |

The **local sandbox is best-effort, not a security boundary.** Audit hooks run in the same
interpreter as the code they police; a determined program can get around them (for example
by monkeypatching the stdlib functions the hook relies on, through native extensions that
do I/O without audit events, or `_posixsubprocess.fork_exec`, which only the NPROC limit
stops). On **Windows there are no memory or CPU limits**: a program can allocate until the
wall-clock timeout kills it. A Job Object would close that gap and is not implemented. Use
the local sandbox for development and tests only.

The answer parser never `eval`s untrusted text. Input is length-capped, normalised and
checked against a whitelist (digits, operators, known function/constant names,
single-letter variables) before sympy parses it with empty builtins and
`evaluate=False`. Values are computed by a small float evaluator, so `9^9^9^9` or
`100000!` overflow to `inf` straight away instead of hanging the API process.

## Switching to Docker in production

```bash
cd api
docker build -t marginalia-verifier:1 sandbox/     # python 3.14.7-slim + pinned numpy/scipy/sympy
export VERIFIER_SANDBOX=docker                      # or put it in api/.env
# optional: VERIFIER_DOCKER_IMAGE, VERIFIER_DOCKER_CPUS, VERIFIER_DOCKER_PIDS_LIMIT,
#           VERIFIER_DOCKER_RUNTIME=runsc (gVisor), VERIFIER_TIMEOUT_S, VERIFIER_MEM_MB
```

Then call `get_sandbox()` instead of building a sandbox by hand. Each run is a fresh
`docker run --rm` container, so it costs roughly 0.5 to 1 s of start-up (on top of the
timeout there is a 5 s start-up grace period). The API host needs the docker CLI and
daemon access. That access is root-equivalent, so in a hosted deployment prefer running
the API's sandbox calls on a separate worker host, or use gVisor. Pin the base image by
digest when deploying (see the Dockerfile header). Keep the library pins in the
Dockerfile in sync with `api/requirements.txt`, so dev and prod compute the same numbers.

Settings (`VerifierSettings`, env prefix `VERIFIER_`): `SANDBOX`, `TIMEOUT_S` (10),
`MEM_MB` (512), `MAX_OUTPUT_BYTES` (65536), `REL_TOL` (1e-6), `ABS_TOL` (1e-12),
`MAX_RETRIES` (2), `DOCKER_IMAGE`, `DOCKER_BINARY`, `DOCKER_CPUS`, `DOCKER_PIDS_LIMIT`,
`DOCKER_RUNTIME`.

## Eval hook: "verifier on vs off" (PLAN.md section 5)

For each hand-labelled numerical question `(question, gold, slide_context)`:

```python
answer = answer_model(question, context)  # the system's own answer

# verifier OFF arm
off_correct = compare_answers(answer, gold).match is True

# verifier ON arm
v = verify_answer(question, answer, context, llm, get_sandbox(), independent_check=True)
final = v.corrected_answer()  # candidate if agrees/unverifiable, computed value if disagrees
on_correct = final is not None and compare_answers(final, gold).match is True

log(v.verdict, v.solutions_agree, v.attempts, v.usage.totals, v.duration_ms, v.prompt_version)
```

- Use the same `compare_answers` for scoring both arms, with the same `Tolerance`, so the
  two arms differ only by the verifier.
- Report: error rate off vs on, the verdict distribution, how often the verifier
  *overturned a correct answer* (off correct, on wrong), cost and latency per question
  (`usage.totals["cost_usd"]`, `duration_ms`), and the share that was `unverifiable`.
- Run the slide checker over the course's slides with `check_slide()` and hand-check a
  sample of `SlideIssue`s for precision. Seed a few known-wrong slides to measure recall.
- `prompt_version` (`prompts.PROMPT_VERSION`) is recorded on every result, so runs with
  different prompts are never mixed.

## Files

```
verifier/
  answers.py      parse + compare answers (the part with the most tests)
  units.py        tiny unit table/parser
  verify.py       verify_answer, solve (retry loop), result models
  slides.py       check_slide / check_slide_example
  prompts.py      system prompts and prompt builders
  llm.py          structural LLM Protocol, UsageTotal
  config.py       VerifierSettings (VERIFIER_*)
  sandbox/
    base.py       Sandbox Protocol, SandboxResult, SandboxError
    local.py      LocalSubprocessSandbox (dev, best-effort)
    docker.py     DockerSandbox (production)
    _process.py   subprocess runner with timeout + output cap
    _bootstrap.py child-side audit hook + rlimits (stdlib only)
api/sandbox/Dockerfile
api/tests/verifier/   FakeLLM, FakeSandbox, and the tests
```

# VMAR-PS
Verified Multi-Agent ReAct for Program Synthesis

## Research Question

Can language-model agents improve program synthesis by generating code, checking it in isolation, using visible-test feedback, and making bounded corrections?

## Main Idea

The original framework generated candidates from profiles such as independent solver, algorithm specialist, edge-case specialist, and simplicity specialist, then used execution failures to guide ReAct revisions. The rewrite uses simple generation, review, and repair functions with fixed call limits. It generates up to four candidates rather than H-001's 24 and checks all supplied visible examples before repairing. All roles use the configured model; this is role-based collaboration, not a comparison of providers.

The historical C1-C5 conditions were single-pass, single-agent ReAct, multi-agent sampling, verified selection, and full VMAR-PS.

## Agent Workflow

```mermaid
flowchart TD
    P[Problem and public examples] --> G[Generate candidates]
    G --> S[Run in restricted Docker]
    S --> V[Compare outputs with expected values]
    V --> R[Review visible failures]
    R --> D[Repair within call and attempt limits]
    D --> S
    V --> F[Select best visible-test candidate]
    F --> H[Hidden evaluation after selection]
```

`baseline` generates once, `debug` repairs one candidate, `review` adds a reviewer before one repair, and `full` generates several candidates, selects with visible tests, then reviews and repairs. These are bounded rewrite conditions, not exact reproductions of the historical runs.

## Execution Sandbox

Programs run only in Docker: network disabled, non-root UID, read-only root filesystem and code mount, limited CPU, memory, processes, time, and captured output. Docker and the `python:3.12-slim` image must already be available; there is no host-execution fallback or automatic image pull.

## Evaluation

Process exit success only means the program did not report a runtime failure. Visible-test success means every supplied example matches, but does not prove hidden-case correctness. Empty output is rejected when an answer is expected; an explicitly empty expected answer is allowed. Tests default to whitespace-normalized comparison; exact and numeric-tolerance modes must be requested in the test data.

Visible examples may guide selection and repair. Hidden tests are passed only to final evaluation, after agents stop. The CSV separates attempted and completed tests so infrastructure failures remain visible in coverage. `attempts` counts candidate generations; `model_calls` also includes review calls. This repository's example contains no hidden tests, so it cannot measure hidden accuracy.

## Historical Evaluation Error

H-001's `results2.json` preserves 24 factorial candidate traces. All 24 legacy success flags are true, but all 24 captured outputs are empty; four code entries contain API quota-error text. The run also recorded one iteration per candidate, despite allowing three refinement rounds, and the old verifier used only the first test with broken stdin handling. The `24/24` figure is invalid as a correctness rate. The rewritten evaluator requires expected outputs and checks actual output, exit status, timeout, and infrastructure state; its regression test rejects the historical empty-output pattern.

## Results

No research measurements were produced during this rewrite. `docs/paper.md` reports a later HumanEval/MBPP comparison, but its task-level archive is absent, so those claims cannot be reproduced. H-001 remains evidence of an evaluation failure, not method accuracy.

## How to Run

```bash
python main.py --demo
docker pull python:3.12-slim
export GEMINI_API_KEY="your-key"
python main.py --limit 5
python main.py --method baseline
python main.py --method debug
python main.py --method full
python main.py --all
python main.py --reevaluate-h001
```

The demo is offline, simulates model and execution responses, and writes no research CSV. Real runs write a timestamped CSV under `results/`, preserving earlier runs; calls to Gemini may incur charges. Provider token counts are recorded only when returned. The preserved YAML files and long-form documents describe the historical framework, not the new `config.py` defaults.

`--reevaluate-h001` runs only the preserved candidate code, with Docker, against the bundled visible factorial examples. It makes no model calls and produces a new re-evaluation CSV, not a replacement historical result.

## Limitations

H-001 used one toy factorial problem, and its model/provider were not recorded. Historical configs target Gemini, but do not establish which model ran. The later study lacks raw task-level results. The bundled factorial case is a safe fixture, not a representative benchmark. Equal call limits do not imply equal FLOPs or cost.

## References

- Historical methods and H-001 evidence: [`docs/research_report.md`](docs/research_report.md)
- Original study write-up: [`docs/paper.md`](docs/paper.md)
- Dataset citations and project metadata: [`CITATION.cff`](CITATION.cff)

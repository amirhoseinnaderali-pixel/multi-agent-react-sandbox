# Execution Security

The current rewrite executes generated Python only through the Docker CLI. It never falls back to running candidate code on the host. A missing Docker daemon or local image is an explicit infrastructure failure.

Each run uses a non-root UID, disabled networking, CPU, memory, process, and wall-clock limits, a read-only container filesystem, a read-only mount containing only the candidate, a small temporary filesystem, and bounded captured output. The container is removed after execution. Host environment variables and credentials are not passed into it; the Docker socket is not mounted.

The image is not pulled automatically. Keep `python:3.12-slim` available locally before a real run. These controls reduce risk but do not prove the container runtime is immune to vulnerabilities.

## Historical implementation

The earlier framework could select a subprocess fallback when Docker was unavailable. That mode did not disable network access and was not equivalent to container isolation. H-001 also recorded empty output as process success. The rewritten evaluator requires output comparison and records Docker or evaluation failures separately. The original source and raw H-001 trace remain in Git history and `results2.json`.

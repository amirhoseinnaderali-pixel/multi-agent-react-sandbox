import math

from sandbox import run_program

VERDICTS = {
    "PASS",
    "WRONG_ANSWER",
    "EMPTY_OUTPUT",
    "TIMEOUT",
    "RUNTIME_ERROR",
    "COMPILE_ERROR",
    "INFRASTRUCTURE_ERROR",
    "NO_TESTS",
}


def _normalized(text):
    return " ".join(str(text).split())


def _outputs_match(actual, expected, test):
    comparison = test.get("comparison", "whitespace")
    if comparison == "exact":
        return actual == expected
    if comparison == "numeric":
        if "tolerance" not in test:
            return False
        try:
            actual_numbers = [float(value) for value in actual.split()]
            expected_numbers = [float(value) for value in expected.split()]
            tolerance = float(test["tolerance"])
        except (TypeError, ValueError):
            return False
        if not math.isfinite(tolerance) or tolerance < 0:
            return False
        return len(actual_numbers) == len(expected_numbers) and all(
            math.isclose(left, right, rel_tol=0.0, abs_tol=tolerance)
            for left, right in zip(actual_numbers, expected_numbers)
        )
    return _normalized(actual) == _normalized(expected)


def _test_verdict(run, test):
    if run.get("infrastructure_error"):
        return "INFRASTRUCTURE_ERROR"
    if run.get("timed_out"):
        return "TIMEOUT"
    if run.get("output_limited"):
        return "RUNTIME_ERROR"
    if run.get("exit_code") != 0:
        error_text = str(run.get("stderr") or "")
        if "SyntaxError" in error_text or "IndentationError" in error_text:
            return "COMPILE_ERROR"
        return "RUNTIME_ERROR"

    actual = run.get("stdout", "")
    expected = str(test["expected_output"])
    if not actual.strip() and expected.strip():
        return "EMPTY_OUTPUT"
    return "PASS" if _outputs_match(actual, expected, test) else "WRONG_ANSWER"


def evaluate_program(code, tests, run_fn=None):
    tests = list(tests or [])
    if not tests or any(
        not isinstance(test, dict) or "expected_output" not in test
        or test.get("expected_output") is None
        for test in tests
    ):
        return {
            "verdict": "NO_TESTS",
            "tests_passed": 0,
            "tests_total": len(tests),
            "tests_run": 0,
            "tests_completed": 0,
            "runtime": 0.0,
            "test_results": [],
            "error": "No complete input/expected-output test set was supplied.",
        }

    run_fn = run_fn or run_program
    results = []
    elapsed = 0.0
    passed = 0
    completed = 0
    verdicts = []
    for number, test in enumerate(tests, start=1):
        run = run_fn(code, str(test.get("input", "")))
        verdict = _test_verdict(run, test)
        elapsed += float(run.get("runtime", 0.0))
        verdicts.append(verdict)
        if verdict != "INFRASTRUCTURE_ERROR":
            completed += 1
        if verdict == "PASS":
            passed += 1
        results.append({
            "test_number": number,
            "verdict": verdict,
            "input": str(test.get("input", "")),
            "expected": str(test["expected_output"]),
            "actual": run.get("stdout", ""),
            "error": run.get("error", ""),
            "exit_code": run.get("exit_code"),
            "runtime": run.get("runtime", 0.0),
        })
        if verdict == "INFRASTRUCTURE_ERROR":
            break

    for verdict in (
        "INFRASTRUCTURE_ERROR",
        "TIMEOUT",
        "COMPILE_ERROR",
        "RUNTIME_ERROR",
        "EMPTY_OUTPUT",
        "WRONG_ANSWER",
    ):
        if verdict in verdicts:
            final_verdict = verdict
            break
    else:
        final_verdict = "PASS"

    return {
        "verdict": final_verdict,
        "tests_passed": passed,
        "tests_total": len(tests),
        "tests_run": len(results),
        "tests_completed": completed,
        "runtime": round(elapsed, 4),
        "test_results": results,
        "error": next(
            (row["error"] for row in results if row["verdict"] != "PASS" and row["error"]),
            "",
        ),
    }


def summarize_rows(rows):
    count = len(rows)
    verdicts = [
        row.get("hidden_verdict", "NO_TESTS")
        if int(row.get("hidden_tests_total", 0)) > 0
        else row.get("visible_verdict", "NO_TESTS")
        for row in rows
    ]
    visible_passed = sum(int(row.get("visible_tests_passed", 0)) for row in rows)
    visible_completed = sum(int(row.get("visible_tests_completed", 0)) for row in rows)
    visible_total = sum(int(row.get("visible_tests_total", 0)) for row in rows)
    hidden_available = sum(int(row.get("hidden_tests_total", 0)) > 0 for row in rows)
    hidden_test_cases = sum(int(row.get("hidden_tests_total", 0)) for row in rows)
    hidden_tests_completed = sum(int(row.get("hidden_tests_completed", 0)) for row in rows)
    hidden_measured = [
        verdict for row, verdict in zip(rows, verdicts)
        if int(row.get("hidden_tests_total", 0)) > 0
        and verdict not in ("INFRASTRUCTURE_ERROR", "MODEL_ERROR", "NO_TESTS")
    ]
    hidden_passed = hidden_measured.count("PASS")
    return {
        "problems": count,
        "visible_tests_passed": visible_passed,
        "visible_tests_completed": visible_completed,
        "visible_tests_total": visible_total,
        "visible_pass_rate": visible_passed / visible_total if visible_total else None,
        "visible_coverage": (
            visible_completed / visible_total if visible_total else None
        ),
        "hidden_passed": hidden_passed,
        "hidden_measured": len(hidden_measured),
        "hidden_available": hidden_available,
        "hidden_test_cases": hidden_test_cases,
        "hidden_tests_completed": hidden_tests_completed,
        "hidden_coverage": (
            hidden_tests_completed / hidden_test_cases if hidden_test_cases else None
        ),
        "hidden_accuracy": (
            hidden_passed / len(hidden_measured) if hidden_measured else None
        ),
        "empty_output_count": verdicts.count("EMPTY_OUTPUT"),
        "runtime_error_count": verdicts.count("RUNTIME_ERROR"),
        "timeout_count": verdicts.count("TIMEOUT"),
        "infrastructure_error_count": sum(
            row.get("visible_verdict") == "INFRASTRUCTURE_ERROR"
            or row.get("hidden_verdict") == "INFRASTRUCTURE_ERROR"
            for row in rows
        ),
        "model_error_count": sum(
            verdict == "MODEL_ERROR" or bool(row.get("model_error"))
            for row, verdict in zip(rows, verdicts)
        ),
        "verdict_counts": {
            verdict: verdicts.count(verdict)
            for verdict in (
                "PASS", "WRONG_ANSWER", "EMPTY_OUTPUT", "TIMEOUT",
                "RUNTIME_ERROR", "COMPILE_ERROR", "MODEL_ERROR",
                "INFRASTRUCTURE_ERROR", "NO_TESTS",
            )
        },
        "average_attempts": (
            sum(int(row.get("attempts", 0)) for row in rows) / count if count else 0.0
        ),
        "average_model_calls": (
            sum(int(row.get("model_calls", 0)) for row in rows) / count if count else 0.0
        ),
        "average_runtime": (
            sum(float(row.get("runtime", 0.0)) for row in rows) / count if count else 0.0
        ),
        "average_tokens": _average_known(rows, "total_tokens"),
        "repair_attempts": sum(bool(row.get("repair_attempted")) for row in rows),
        "successful_repairs": sum(bool(row.get("repair_success")) for row in rows),
    }


def _average_known(rows, field):
    values = [int(row[field]) for row in rows if row.get(field) is not None]
    return sum(values) / len(values) if values else None

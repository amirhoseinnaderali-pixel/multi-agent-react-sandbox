import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agents
import main
from evaluate import evaluate_program, summarize_rows
from sandbox import check_docker, run_program


def fake_run(exit_code=0, stdout="", stderr="", timed_out=False, infrastructure=False):
    return {
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "runtime": 0.01,
        "timed_out": timed_out,
        "output_limited": False,
        "infrastructure_error": infrastructure,
        "error": stderr,
    }


class EvaluationTests(unittest.TestCase):
    def test_correct_output_passes(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "120"}],
            lambda code, data: fake_run(stdout="120\n"),
        )
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["tests_passed"], 1)

    def test_wrong_output_fails(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "120"}],
            lambda code, data: fake_run(stdout="121\n"),
        )
        self.assertEqual(result["verdict"], "WRONG_ANSWER")

    def test_empty_output_is_not_success_after_legacy_zero_exit(self):
        # Safe regression fixture for H-001: old success=true with no answer.
        legacy_fixture = {"success": True, "output": ""}
        self.assertTrue(legacy_fixture["success"])
        result = evaluate_program(
            "pass", [{"input": "5\n", "expected_output": "120"}],
            lambda code, data: fake_run(exit_code=0, stdout=legacy_fixture["output"]),
        )
        self.assertEqual(result["verdict"], "EMPTY_OUTPUT")

    def test_whitespace_only_output_is_empty(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "answer"}],
            lambda code, data: fake_run(stdout=" \n\t"),
        )
        self.assertEqual(result["verdict"], "EMPTY_OUTPUT")

    def test_empty_answer_is_allowed_when_expected_is_empty(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": ""}],
            lambda code, data: fake_run(stdout=""),
        )
        self.assertEqual(result["verdict"], "PASS")

    def test_runtime_error(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "1"}],
            lambda code, data: fake_run(exit_code=1, stderr="RuntimeError"),
        )
        self.assertEqual(result["verdict"], "RUNTIME_ERROR")

    def test_compile_error(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "1"}],
            lambda code, data: fake_run(exit_code=1, stderr="SyntaxError: invalid syntax"),
        )
        self.assertEqual(result["verdict"], "COMPILE_ERROR")

    def test_timeout(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "1"}],
            lambda code, data: fake_run(exit_code=-9, timed_out=True),
        )
        self.assertEqual(result["verdict"], "TIMEOUT")

    def test_infrastructure_error_is_separate(self):
        result = evaluate_program(
            "unused", [{"input": "", "expected_output": "1"}],
            lambda code, data: fake_run(infrastructure=True),
        )
        self.assertEqual(result["verdict"], "INFRASTRUCTURE_ERROR")
        self.assertEqual(result["tests_completed"], 0)

    def test_missing_expected_output_is_not_a_test(self):
        result = evaluate_program("unused", [{"input": "1"}])
        self.assertEqual(result["verdict"], "NO_TESTS")
        self.assertEqual(result["tests_run"], 0)

    def test_zero_tests_is_not_success(self):
        result = evaluate_program("print(1)", [])
        self.assertEqual(result["verdict"], "NO_TESTS")
        self.assertEqual(result["tests_run"], 0)

    def test_numeric_tolerance_is_explicit(self):
        result = evaluate_program(
            "unused",
            [{"input": "", "expected_output": "1.0", "comparison": "numeric", "tolerance": 0.01}],
            lambda code, data: fake_run(stdout="1.005\n"),
        )
        self.assertEqual(result["verdict"], "PASS")


class AgentTests(unittest.TestCase):
    def test_debugging_stops_at_attempt_limit(self):
        calls = []

        def request(prompt, model, max_tokens):
            calls.append(prompt)
            return {"text": "print(0)", "input_tokens": 1, "output_tokens": 1}

        def evaluate(code, tests):
            return {
                "verdict": "WRONG_ANSWER",
                "tests_passed": 0,
                "tests_total": 1,
                "tests_run": 1,
                "test_results": [],
            }

        code, result, stats = agents.solve_problem(
            "Print one.", [{"input": "", "expected_output": "1"}],
            method="debug", request_fn=request, evaluate_fn=evaluate,
            max_attempts=2, max_model_calls=10,
        )
        self.assertEqual(len(calls), 3)
        self.assertEqual(stats["attempts"], 3)
        self.assertEqual(stats["model_calls"], 3)
        self.assertEqual(result["verdict"], "WRONG_ANSWER")

    def test_token_usage_counts_every_model_call(self):
        responses = iter(("print(0)", "print(1)"))

        def request(prompt, model, max_tokens):
            return {
                "text": next(responses),
                "input_tokens": 3,
                "output_tokens": 2,
            }

        def evaluate(code, tests):
            passed = code == "print(1)"
            return {
                "verdict": "PASS" if passed else "WRONG_ANSWER",
                "tests_passed": int(passed),
                "tests_total": 1,
                "tests_run": 1,
                "test_results": [],
            }

        _, result, stats = agents.solve_problem(
            "Print one.", [{"input": "", "expected_output": "1"}],
            method="debug", request_fn=request, evaluate_fn=evaluate,
            max_attempts=2, max_model_calls=5,
        )
        self.assertEqual(stats["model_calls"], 2)
        self.assertEqual(stats["input_tokens"], 6)
        self.assertEqual(stats["output_tokens"], 4)
        self.assertEqual(stats["total_tokens"], 10)
        self.assertTrue(stats["repair_success"])
        self.assertEqual(result["verdict"], "PASS")

    def test_model_call_budget_includes_review_calls(self):
        prompts = []

        def request(prompt, model, max_tokens):
            prompts.append(prompt)
            return {"text": "print(0)", "input_tokens": 1, "output_tokens": 1}

        def evaluate(code, tests):
            return {
                "verdict": "WRONG_ANSWER",
                "tests_passed": 0,
                "tests_total": 1,
                "tests_run": 1,
                "test_results": [],
            }

        _, _, stats = agents.solve_problem(
            "Print one.", [{"input": "", "expected_output": "1"}],
            method="review", request_fn=request, evaluate_fn=evaluate,
            max_attempts=3, max_model_calls=2,
        )
        self.assertEqual(stats["model_calls"], 2)
        self.assertEqual(len(prompts), 2)
        self.assertTrue(stats["budget_exhausted"])

    def test_missing_provider_usage_is_not_fabricated(self):
        _, _, stats = agents.solve_problem(
            "Print one.", [{"input": "", "expected_output": "1"}],
            method="baseline",
            request_fn=lambda prompt, model, max_tokens: {"text": "print(1)"},
            evaluate_fn=lambda code, tests: {
                "verdict": "PASS", "tests_passed": 1, "tests_total": 1,
                "tests_run": 1, "test_results": [],
            },
        )
        self.assertIsNone(stats["input_tokens"])
        self.assertIsNone(stats["output_tokens"])
        self.assertFalse(stats["token_usage_complete"])

    def test_full_workflow_selects_candidates_then_reviews_and_repairs(self):
        responses = iter(("print(0)", "print(0)", "The constant is wrong.", "print(1)"))
        prompts = []

        def request(prompt, model, max_tokens):
            prompts.append(prompt)
            return {"text": next(responses), "input_tokens": 1, "output_tokens": 1}

        def evaluate(code, tests):
            passed = code == "print(1)"
            return {
                "verdict": "PASS" if passed else "WRONG_ANSWER",
                "tests_passed": int(passed),
                "tests_total": 1,
                "tests_run": 1,
                "test_results": [],
            }

        code, result, stats = agents.solve_problem(
            "Print one.", [{"input": "", "expected_output": "1"}],
            method="full", request_fn=request, evaluate_fn=evaluate,
            max_attempts=1, max_model_calls=8, num_agents=2,
        )
        self.assertEqual(code, "print(1)")
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(stats["model_calls"], 4)
        self.assertEqual(stats["attempts"], 3)
        self.assertTrue(stats["repair_success"])
        self.assertIn("The constant is wrong.", prompts[-1])

    def test_prompt_contains_visible_tests_only(self):
        prompts = []

        def request(prompt, model, max_tokens):
            prompts.append(prompt)
            return {"text": "print(1)", "input_tokens": 1, "output_tokens": 1}

        visible = [{"input": "visible-input", "expected_output": "visible-output"}]
        agents.solve_problem(
            "Print one.", visible, method="baseline", request_fn=request,
            evaluate_fn=lambda code, tests: {
                "verdict": "PASS", "tests_passed": 1, "tests_total": 1,
                "tests_run": 1, "test_results": [],
            },
        )
        self.assertIn("visible-input", prompts[0])
        self.assertIn("visible-output", prompts[0])
        self.assertNotIn("hidden", prompts[0].lower())


class DataAndCsvTests(unittest.TestCase):
    def test_dataset_loader_keeps_tests_separate(self):
        problems = main.load_problems()
        self.assertTrue(problems)
        self.assertIn("visible_tests", problems[0])
        self.assertIn("hidden_tests", problems[0])
        self.assertEqual(problems[0]["hidden_tests"], [])

    def test_hidden_tests_are_evaluated_after_reasoning(self):
        events = []
        problem = {
            "problem_id": "isolation",
            "prompt": "Print one.",
            "visible_tests": [{"input": "", "expected_output": "1"}],
            "hidden_tests": [{"input": "secret-input", "expected_output": "secret-answer"}],
        }

        def fake_solve(prompt, visible_tests, method):
            events.append(("solve", prompt, visible_tests))
            return "print(1)", {
                "verdict": "PASS", "tests_passed": 1, "tests_total": 1,
            }, {
                "attempts": 1, "model_calls": 1, "input_tokens": 1,
                "output_tokens": 1, "total_tokens": 2, "runtime": 0.01,
                "repair_attempted": False, "repair_success": False,
                "token_usage_complete": True, "infrastructure_error": False,
            }

        def fake_evaluate(code, tests):
            events.append(("evaluate", tests))
            return {
                "verdict": "PASS", "tests_passed": 1, "tests_total": 1,
                "tests_run": 1,
            }

        with patch("main.solve_problem", side_effect=fake_solve), patch(
            "main.evaluate_program", side_effect=fake_evaluate
        ):
            row = main.run_problem(problem, "baseline")
        self.assertEqual(events[0][0], "solve")
        self.assertEqual(events[0][2], problem["visible_tests"])
        self.assertNotIn("secret", str(events[0]))
        self.assertEqual(events[1], ("evaluate", problem["hidden_tests"]))
        self.assertEqual(row["hidden_verdict"], "PASS")

    def test_csv_generation(self):
        row = {field: "" for field in main.CSV_FIELDS}
        row.update({"problem_id": "fixture", "final_verdict": "NO_TESTS"})
        with tempfile.TemporaryDirectory() as directory:
            path = main.save_results([row], Path(directory, "rows.csv"))
            with path.open(newline="", encoding="utf-8") as file:
                saved = list(csv.DictReader(file))
        self.assertEqual(saved[0]["problem_id"], "fixture")
        self.assertEqual(saved[0]["final_verdict"], "NO_TESTS")

    def test_h001_archived_code_reevaluation_does_not_call_model(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory, "archive.json")
            output = Path(directory, "reevaluation.csv")
            archive.write_text(
                '{"solutions":[{"agent_id":"api_1","code":"pass"}]}',
                encoding="utf-8",
            )
            with patch("main.check_docker", return_value={"available": True, "error": ""}), patch(
                "main.evaluate_program",
                return_value={
                    "verdict": "EMPTY_OUTPUT", "tests_passed": 0, "tests_total": 3,
                    "tests_run": 3, "runtime": 0.1,
                },
            ) as evaluate:
                rows = main.reevaluate_h001(archive, output)
            self.assertTrue(output.exists())
            self.assertEqual(rows[0]["method"], "h001_safe_reevaluation")
            self.assertEqual(rows[0]["model_calls"], 0)
            self.assertEqual(rows[0]["visible_verdict"], "EMPTY_OUTPUT")
            self.assertEqual(evaluate.call_count, 1)

    def test_hidden_accuracy_is_not_inferred_from_visible_tests(self):
        summary = summarize_rows([{
            "final_verdict": "NO_TESTS",
            "hidden_verdict": "NO_TESTS",
            "visible_tests_passed": 3,
            "visible_tests_total": 3,
            "attempts": 1,
            "total_tokens": None,
        }])
        self.assertIsNone(summary["hidden_accuracy"])
        self.assertEqual(summary["visible_pass_rate"], 1.0)

    def test_hidden_coverage_uses_completed_test_denominator(self):
        summary = summarize_rows([{
            "hidden_verdict": "INFRASTRUCTURE_ERROR",
            "hidden_tests_total": 2,
            "hidden_tests_completed": 1,
            "visible_verdict": "PASS",
            "visible_tests_passed": 1,
            "visible_tests_total": 1,
            "visible_tests_completed": 1,
            "attempts": 1,
        }])
        self.assertEqual(summary["hidden_coverage"], 0.5)
        self.assertIsNone(summary["hidden_accuracy"])


class DockerSafetyTests(unittest.TestCase):
    def test_missing_docker_is_infrastructure_error(self):
        with patch("sandbox.shutil.which", return_value=None):
            result = run_program("print('must not run')")
        self.assertTrue(result["infrastructure_error"])
        self.assertIsNone(result["exit_code"])


@unittest.skipUnless(check_docker()["available"], "Docker daemon or local image unavailable")
class DockerIntegrationTests(unittest.TestCase):
    def test_non_root_container_reads_input_and_prints_answer(self):
        result = run_program(
            "import os\nprint(os.geteuid())\nprint(input())",
            "safe-input\n",
            timeout=10,
        )
        self.assertFalse(result["infrastructure_error"], result["error"])
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["stdout"].splitlines(), ["65534", "safe-input"])

    def test_empty_output_is_rejected_in_real_container(self):
        result = evaluate_program(
            "pass",
            [{"input": "5\n", "expected_output": "120"}],
            lambda code, data: run_program(code, data, timeout=10),
        )
        self.assertEqual(result["verdict"], "EMPTY_OUTPUT")

    def test_real_container_timeout(self):
        result = run_program("while True:\n    pass\n", timeout=0.5)
        self.assertTrue(result["timed_out"])
        self.assertFalse(result["infrastructure_error"])

    def test_real_container_output_is_bounded(self):
        result = run_program("print('x' * 100000)", timeout=10)
        self.assertTrue(result["output_limited"])
        self.assertLessEqual(len(result["stdout"].encode("utf-8")), 65536)


if __name__ == "__main__":
    unittest.main()

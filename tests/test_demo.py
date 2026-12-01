import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.evaluate import evaluate_report
from demo.runner import DemoRunner


class DemoEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.report = {
            "status": "completed",
            "extraction": {
                "changes": [
                    {
                        "evidence": [
                            {
                                "quote": "The deprecated proxies argument has now been removed.",
                                "final_url": "https://github.com/encode/httpx/releases/tag/0.28.0",
                            }
                        ]
                    }
                ]
            },
            "searches": [
                {
                    "outcome": "completed",
                    "context": {"analysis_complete": True},
                    "locations": [
                        {
                            "file": "app.py",
                            "line": 5,
                            "verified": True,
                            "reason": "passes removed proxies to httpx.Client",
                        }
                    ],
                }
            ],
        }
        self.expected = [{"file": "app.py", "line": 5}]

    def test_accepts_verified_positive_and_complete_negative(self):
        self.assertTrue(evaluate_report(self.report, self.expected)["success"])
        self.report["searches"][0]["locations"] = []
        self.assertTrue(evaluate_report(self.report, [])["success"])

    def test_rejects_false_positive_wrong_line_and_missing_evidence(self):
        self.assertFalse(evaluate_report(self.report, [])["success"])
        wrong = copy.deepcopy(self.report)
        wrong["searches"][0]["locations"][0]["line"] = 1
        self.assertFalse(evaluate_report(wrong, self.expected)["success"])
        self.report["extraction"]["changes"] = []
        self.assertFalse(evaluate_report(self.report, self.expected)["success"])

    def test_incomplete_or_unverified_empty_search_cannot_pass(self):
        self.report["searches"][0]["locations"][0]["verified"] = False
        self.assertFalse(evaluate_report(self.report, self.expected)["success"])
        self.report["searches"][0]["locations"] = []
        self.report["searches"][0]["context"]["analysis_complete"] = False
        self.assertFalse(evaluate_report(self.report, [])["success"])
        self.report["searches"] = []
        self.assertFalse(evaluate_report(self.report, [])["success"])


class DemoFailureTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        importlib.util.find_spec("nbformat"), "requires uv sync --group demo"
    )
    def test_notebook_reloads_stale_runner_before_launch(self):
        checkout = Path(__file__).resolve().parents[1]
        script = """
import asyncio
from pathlib import Path
import nbformat
import demo.runner

async def stale_run(self, case):
    raise FileNotFoundError('removed cases.json from a cached module')

demo.runner.DemoRunner.run = stale_run
notebook = nbformat.read('demo/demo.ipynb', as_version=4)
cell = next(cell for cell in notebook.cells if 'run_folder = await DemoRunner' in cell.source)
namespace = {}
exec(cell.source.split('run_folder = await DemoRunner')[0], namespace)
try:
    asyncio.run(namespace['DemoRunner'](Path.cwd()).run('../outside'))
except ValueError:
    pass
else:
    raise AssertionError('stale runner was not replaced')
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=checkout,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(
        importlib.util.find_spec("IPython"), "requires uv sync --group demo"
    )
    def test_failed_search_does_not_claim_no_usages(self):
        from demo.view import RunView

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "trace.json").write_text(json.dumps({"run_id": folder.name}))
            (folder / "timing.json").write_text(json.dumps({"seconds": 1}))
            for outcome in ("failed", "partial", "completed"):
                report = {
                    "run_id": folder.name,
                    "status": outcome,
                    "reason": None,
                    "extraction": {
                        "changes": [{"description": "removed proxies", "evidence": []}]
                    },
                    "searches": [
                        {"change_id": "change-0", "outcome": outcome, "locations": []}
                    ],
                }
                (folder / "report.json").write_text(json.dumps(report))
                output = RunView(folder).result().data
                if outcome == "completed":
                    self.assertIn("не найдено", output)
                else:
                    self.assertIn("Поиск не завершён", output)
                    self.assertNotIn("не найдено", output)

    @unittest.skipUnless(
        importlib.util.find_spec("IPython"), "requires uv sync --group demo"
    )
    def test_view_rejects_trace_from_another_run(self):
        from demo.view import RunView

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "report.json").write_text(json.dumps({"run_id": folder.name}))
            (folder / "trace.json").write_text(json.dumps({"run_id": "another-run"}))
            with self.assertRaisesRegex(ValueError, "run IDs differ"):
                RunView(folder)

    async def test_tampered_source_stops_before_model_and_keeps_same_run_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            shutil.copytree(
                Path(__file__).resolve().parents[1] / "demo", checkout / "demo"
            )
            source = checkout / "demo" / "sources" / "httpx-0.28.0.md"
            source.write_text("tampered")
            with patch("demo.runner.create_update_model") as model:
                folder = await DemoRunner(checkout).run()
            model.assert_not_called()
            report = json.loads((folder / "report.json").read_text())
            trace = json.loads((folder / "trace.json").read_text())
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["stages"]["saved_source"]["outcome"], "failed")
            self.assertEqual(report["run_id"], trace["run_id"])
            self.assertEqual(report["run_id"], folder.name)
            self.assertTrue(
                (folder / "snapshot" / "parcelwatch" / "carrier.py").is_file()
            )

    async def test_rejects_unknown_case_before_creating_run(self):
        checkout = Path(__file__).resolve().parents[1]
        with self.assertRaisesRegex(ValueError, "Unknown local demo case"):
            await DemoRunner(checkout).run("../outside")

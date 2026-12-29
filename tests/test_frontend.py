"""Offline smoke test. Uses Node's JavaScript engine without starting a server or browser."""

import json
import shutil
import subprocess
import unittest
from copy import deepcopy
from html.parser import HTMLParser

from dataforge.evaluation.grading import stats
from dataforge.paths import ROOT
from dataforge.reports.analysis_report import build_report
from tests.fixtures import experiment


class MarkupChecker(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.ids = [], set()

    def handle_starttag(self, tag, attrs):
        ident = dict(attrs).get("id")
        if ident:
            if ident in self.ids:
                raise ValueError("Repeated HTML id: " + ident)
            self.ids.add(ident)
        if tag not in {"input", "meta", "link", "br", "img"}:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if self.stack.pop() != tag:
            raise ValueError("Unbalanced HTML near " + tag)


@unittest.skipUnless(shutil.which("node"), "Node is needed for the static UI checks")
class FrontendTests(unittest.TestCase):
    def test_render_and_compare(self):
        example = experiment(models=("a",), sizes=(3,), repeats=1, source="dab-official")
        example.update(
            name="Stock test",
            created_at="2026-01-01T12:00:00Z",
            batch_id="batch1",
            batch_name="Batch <1>",
            grading_kind="official-dab",
        )
        example["config"].update(max_steps=20, max_tokens=4096, python_tool=True)
        dataset = example["manifest"]["datasets"][0]
        dataset.update(
            name="stockindex", official={"dataset": "stockindex"}, id="dab-stockindex-9f4", hints=True
        )
        for n, (task, row) in enumerate(zip(dataset["tasks"], example["results"]), 1):
            task.update(id=f"query{n}", question=f"Stock question {n}")
            row.update(
                id=f"trial{n}",
                dataset_id=dataset["id"],
                task_id=task["id"],
                question=task["question"],
                model_name="A",
                answer="sample",
                grading_kind="official-dab",
                strict_passed=False,
                grading={"kind": "official-dab", "status": "scored", "is_valid": False},
            )
        example["stats"] = stats(example["results"])
        model = example["models"][0]
        model.update(has_key=True, version="v1")
        other = {**model, "id": "M2", "name": "<candidate>", "model": "second", "version": "v2"}
        example["models"].append(other)
        example["results"][0]["strict_passed"] = not example["results"][0]["official_passed"]
        example["results"] += [
            {**r, "id": "copy" + r["id"], "model_id": other["id"], "model_name": other["name"]}
            for r in example["results"]
        ]
        example["total"] = len(example["results"])
        example["stats"]["completed"] = example["total"]
        plan = deepcopy(example)
        plan["id"] = "plan2"
        plan["config"]["architecture"] = plan["manifest"]["architecture"] = "plan"
        fixtures = {"runs": [example, plan], "report": build_report([example, plan])}
        proc = subprocess.run(
            ["node", str(ROOT / "tests" / "render_frontend.cjs")],
            input=json.dumps(fixtures).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            cwd=ROOT,
        )
        error = proc.stderr.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, error[:1000] + error[-300:])
        views = json.loads(proc.stdout)
        views["index"] = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertGreaterEqual(len(views), 16)
        for name, view in views.items():
            with self.subTest(view=name):
                checker = MarkupChecker()
                checker.feed(view)
                checker.close()
                self.assertFalse(checker.stack)
                self.assertNotIn("<candidate>", view)
                self.assertNotIn("undefined", view)
                self.assertNotIn("NaN", view)


if __name__ == "__main__":
    unittest.main()

"""Repository layout contracts for fresh checkouts and development."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dataforge.evaluation import engine
from dataforge.paths import ROOT, STATIC
from dataforge.web import assets


class LayoutTests(unittest.TestCase):
    def test_entry_points_work_outside_the_repository(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        runtime = folder / "runtime"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DATAFORGE_", "DAB_"))}
        env["DATAFORGE_DATA_DIR"] = str(runtime)
        for script in (
            "start.py",
            "official_dab.py",
            "offline_report.py",
            "verify_report.py",
            "check_report.py",
        ):
            with self.subTest(script=script):
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", str(ROOT / script), "--help"],
                    cwd=folder,
                    env=env,
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
                self.assertIn(b"--help", proc.stdout)
        self.assertFalse((runtime / "state.sqlite").exists())

    def test_protocol_files_include_evaluation_modules(self):
        files = engine.source_fingerprints()
        self.assertEqual(files, engine.LOADED_SOURCE_FINGERPRINTS)
        self.assertIn("official/lock.json", files)
        for package in ("datasets", "models", "evaluation", "scenarios"):
            for path in (ROOT / "dataforge" / package).rglob("*.py"):
                if path.name != "__init__.py":
                    self.assertIn(path.relative_to(ROOT).as_posix(), files)

    def test_classic_script_handlers_are_unique(self):
        names = []
        for script in ('app.js', 'reports.js'):
            source = assets.read_asset(script)[0].decode('utf8')
            names.extend(re.findall(r'^(?:async )?function (\w+)\s*\(', source, re.M))
        self.assertEqual([], sorted({name for name in names if names.count(name) > 1}))

    def test_every_frontend_section_is_loaded_once(self):
        bundles = json.loads((STATIC / "bundles.json").read_bytes())
        sections = [path for group in bundles.values() for path in group]
        expected = [
            path.relative_to(STATIC).as_posix()
            for folder in ("js", "css")
            for path in (STATIC / folder).rglob("*." + folder)
        ]
        self.assertCountEqual(sections, expected)
        for name, parts in bundles.items():
            self.assertIn("/" + name, assets.PUBLIC)
            self.assertTrue(all(Path(part).suffix == Path(name).suffix for part in parts))
        self.assertEqual(bundles["app.js"][-1], "js/main.js")

    @unittest.skipUnless(shutil.which("node"), "Node.js required for syntax checks")
    def test_browser_scripts_parse_with_startup_hooks(self):
        for name in ("app.js", "reports.js", "i18n.js", "login.js", "retry.js", "dsh-chat.js"):
            with self.subTest(name=name):
                kind = "module" if name in ("retry.js", "dsh-chat.js") else "commonjs"
                source, _ = assets.read_asset(name)
                proc = subprocess.run(
                    ["node", "--check", "--input-type=" + kind],
                    input=source,
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace")[:800])

"""Regression checks for plan-to-code traceability (no database needed)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
HELPERS = Path(__file__).with_name("trace_helpers")


def run_pytest(*args, fault=None):
    env = dict(os.environ, PYTHONPATH=str(HELPERS) + os.pathsep + str(ROOT))
    env.pop("ASYNCKB_KES_MODE", None)
    if fault:
        env["TRACE_FAULT"] = fault
    return subprocess.run(
        [sys.executable, "-m", "pytest", *args], cwd=ROOT,
        env=env, capture_output=True, text=True,
    )


class ModeSelectionChecks(unittest.TestCase):
    def test_connection_overrides_are_local_to_each_mode(self):
        with patch.object(sys, "path", [str(ROOT), *sys.path]):
            from tests.kes.support.config import KESConfig

        settings = {
            "ASYNCKB_KES_HOST": "shared",
            "ASYNCKB_KES_USER": "tester",
            "ASYNCKB_KES_DATABASE": "common",
            "ASYNCKB_KES_PASSWORD": "common-password",
            "ASYNCKB_KES_MYSQL_PASSWORD": "",
            "ASYNCKB_KES_ORACLE_HOST": "oracle-host",
            "ASYNCKB_KES_ORACLE_PORT": "15432",
            "ASYNCKB_KES_ORACLE_USER": "oracle-user",
            "ASYNCKB_KES_ORACLE_DATABASE": "oracle-db",
            "ASYNCKB_KES_ORACLE_PASSWORD": "a@b:/?#",
            "ASYNCKB_KES_SQLSERVER_PORT": "unused",
        }
        with patch.dict(os.environ, settings, clear=True):
            self.assertEqual(KESConfig.from_env("mysql"), KESConfig(
                "mysql", "shared", 54321, "tester", "common-password", "common",
            ))
            del os.environ["ASYNCKB_KES_PASSWORD"]
            oracle = KESConfig.from_env("oracle")
            self.assertEqual(oracle, KESConfig(
                "oracle", "oracle-host", 15432, "oracle-user", "a@b:/?#",
                "oracle-db",
            ))
            self.assertIn("a%40b%3A%2F%3F%23@", oracle.sqlalchemy_dsn())
            with self.assertRaisesRegex(RuntimeError, "MYSQL_PASSWORD"):
                KESConfig.from_env("mysql")

    def test_single_mode_collects_only_matching_database_regressions(self):
        result = run_pytest(
            "tests/kes", "--collect-only", "-q", "--kes-mode", "oracle",
            "-m", "integration",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("test_transaction_start_failure_recovers_on_live_connection[oracle]",
                      result.stdout)
        self.assertIn("test_oracle_explicit_schema", result.stdout)
        for excluded in ("[mysql]", "[sqlserver]", "test_batch_finalize_timeout",
                         "test_engine_keeps_dialect_identity",
                         "test_sqlalchemy_native_time_and_uuid"):
            self.assertNotIn(excluded, result.stdout)


class TraceabilityChecks(unittest.TestCase):
    def test_every_collected_case_has_one_id_and_report_properties(self):
        result = run_pytest(
            "tests/kes", "--collect-only", "-q", "-p", "trace_probe",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = json.loads(next(
            line.split("=", 1)[1] for line in result.stdout.splitlines()
            if line.startswith("TRACE_RECORDS=")
        ))
        manifest_path = ROOT / "tests/kes/case_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(
            {r["case_id"][0] for r in records if len(r["case_id"]) == 1},
            {case["id"] for case in manifest},
        )
        for record in records:
            self.assertEqual(len(record["case_id"]), 1, record["nodeid"])
            self.assertEqual(
                record["properties"]["case_id"], record["case_id"][0],
            )

    def test_plan_id_selects_its_parameterized_cases(self):
        result = run_pytest(
            "tests/kes", "--collect-only", "-q", "-k", "KB-EXEC-049",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        nodes = [line for line in result.stdout.splitlines()
                 if line.startswith("tests/kes/")]
        self.assertEqual(len(nodes), 6)
        self.assertTrue(all("::test_zip_original_two_select_forms[" in node
                            for node in nodes))

    def test_junit_retains_ids_on_executed_tests(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "identity.xml"
            result = run_pytest(
                "tests/kes/test_package_identity.py", "-q",
                "--junitxml=" + str(report),
            )
            self.assertEqual(
                result.returncode, 0, result.stdout + result.stderr,
            )
            cases = list(ET.parse(report).getroot().iter("testcase"))
        self.assertEqual(len(cases), 3)
        ids = set()
        for case in cases:
            props = {p.attrib["name"]: p.attrib["value"]
                     for p in case.findall("./properties/property")}
            self.assertIn("case_id", props)
            self.assertIn("case_source", props)
            ids.add(props["case_id"])
        self.assertEqual(len(ids), 3)

    def test_bad_markers_stop_collection(self):
        for fault in ("missing", "duplicate", "wrong"):
            with self.subTest(fault=fault):
                result = run_pytest(
                    "tests/kes/test_package_identity.py",
                    "--collect-only", "-q",
                    "-p", "fault_probe", fault=fault,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("case_id", result.stdout + result.stderr)

    def test_static_checker_accepts_current_mapping(self):
        result = subprocess.run(
            [sys.executable, "tools/check_test_traceability.py"], cwd=ROOT,
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()

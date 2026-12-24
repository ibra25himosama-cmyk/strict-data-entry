#!/usr/bin/env python3
"""Unit tests for scripts/local_ai_ollama.py using a mock local Ollama HTTP server."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import local_ai_ollama as mod  # noqa: E402


class _MockOllamaHandler(BaseHTTPRequestHandler):
    recorded_requests: list[dict] = []

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/api/tags":
            self._send_json(
                200,
                {
                    "models": [
                        {"name": "qwen2.5vl:7b"},
                        {"name": "qwen3:8b"},
                        {"name": "translategemma:4b"},
                    ]
                },
            )
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/api/chat":
            self._send_json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.__class__.recorded_requests.append(body)

        messages = body.get("messages") or []
        sys_prompt = messages[0].get("content", "") if messages else ""
        user_msg = messages[-1].get("content", "") if messages else ""
        has_images = bool(messages and messages[-1].get("images"))

        if has_images:
            if body.get("format"):
                content = json.dumps({"civil_id": "290051200018", "description": "Renewal"}, ensure_ascii=False)
            else:
                content = "Civil ID: 290051200018\nNotes: Renewal request"
        elif "strict data-entry extraction engine" in sys_prompt:
            content = "```json\n" + json.dumps(
                {
                    "civil_id": "290051200018",
                    "iban": "KW81CBKU0000000000001234560101",
                    "expiry_date": "2028-10-01",
                    "notes": "Renewal request",
                },
                ensure_ascii=False,
            ) + "\n```"
        elif "Translate strictly" in sys_prompt:
            content = f"[TR] {user_msg}"
        elif "Arabic localization specialist" in sys_prompt:
            content = f"[AR] {user_msg}"
        else:
            content = user_msg

        self._send_json(200, {"message": {"role": "assistant", "content": content}})


class LocalAiOllamaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOllamaHandler)
        cls.host = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        _MockOllamaHandler.recorded_requests.clear()

    def test_status_online(self) -> None:
        models = mod.ollama_list_models(self.host)
        self.assertIn("qwen3:8b", models)
        rc = mod.main(["--host", self.host, "status"])
        self.assertEqual(rc, 0)

    def test_ocr_image_structured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "sample.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            out = Path(tmp) / "ocr.json"
            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "ocr",
                    str(img),
                    "--fields",
                    "civil_id,description",
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["civil_id"], "290051200018")
            self.assertEqual(data["description"], "Renewal")
            self.assertTrue(_MockOllamaHandler.recorded_requests[-1]["messages"][0]["images"])

    def test_extract_sets_think_false_for_qwen3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "extracted.json"
            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "extract",
                    "--text",
                    "Civil ID 290051200018",
                    "--model",
                    "qwen3:8b",
                    "--fields",
                    "civil_id,iban,expiry_date,notes",
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["civil_id"], "290051200018")
            req = _MockOllamaHandler.recorded_requests[-1]
            self.assertIs(req.get("think"), False)
            self.assertIsInstance(req.get("format"), dict)

    def test_translate_json_protects_literal_keys(self) -> None:
        payload = {
            "civil_id": "290051200018",
            "iban": "KW81CBKU0000000000001234560101",
            "expiry_date": "2028-10-01",
            "amount": "150.000",
            "notes": "Renewal request",
            "custom_code": "ABC-999",
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tr.json"
            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "translate",
                    "--json",
                    "--text",
                    json.dumps(payload),
                    "--protect-keys",
                    "custom_code",
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 0)
            res = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(res["civil_id"], "290051200018")
            self.assertEqual(res["iban"], "KW81CBKU0000000000001234560101")
            self.assertEqual(res["expiry_date"], "2028-10-01")
            self.assertEqual(res["amount"], "150.000")
            self.assertEqual(res["custom_code"], "ABC-999")
            self.assertEqual(res["notes"], "[TR] Renewal request")

    def test_arabize_json_with_glossary_and_only_keys(self) -> None:
        payload = {
            "civil_id": "290051200018",
            "notes": "Residency renewal",
            "title": "Keep English",
        }
        with tempfile.TemporaryDirectory() as tmp:
            glossary = Path(tmp) / "glossary.json"
            glossary.write_text(json.dumps({"Residency": "إقامة"}, ensure_ascii=False), encoding="utf-8")
            out = Path(tmp) / "ar.json"
            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "arabize",
                    "--json",
                    "--text",
                    json.dumps(payload),
                    "--glossary",
                    str(glossary),
                    "--only-keys",
                    "notes",
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 0)
            res = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(res["civil_id"], "290051200018")
            self.assertEqual(res["title"], "Keep English")
            self.assertEqual(res["notes"], "[AR] Residency renewal")
            sys_prompt = _MockOllamaHandler.recorded_requests[-1]["messages"][0]["content"]
            self.assertIn("إقامة", sys_prompt)

    def test_pipeline_writes_audit_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "input.txt"
            src.write_text("Civil ID: 290051200018\nNotes: Renewal request", encoding="utf-8")
            out = Path(tmp) / "final.json"
            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "pipeline",
                    str(src),
                    "--fields",
                    "civil_id,iban,expiry_date,notes",
                    "--arabize",
                    "--localize-keys",
                    "notes",
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["civil_id"], "290051200018")
            self.assertEqual(data["iban"], "KW81CBKU0000000000001234560101")
            self.assertEqual(data["notes"], "[AR] Renewal request")

            audit_path = Path(f"{out}.audit.json")
            self.assertTrue(audit_path.exists())
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(audit["source_sha256"], hashlib.sha256(src.read_bytes()).hexdigest())
            self.assertEqual(audit["output_sha256"], hashlib.sha256(out.read_bytes()).hexdigest())

    def test_cli_dispatch_via_strict_entry(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT_DIR / "scripts" / "strict_entry.py"), "local-ai", "--host", self.host, "status", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["reachable"])
        self.assertTrue(report["kuwait_glossary_available"])
        self.assertIn("light", report["profiles"])

    def test_profile_light_and_kuwait_glossary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ar.json"
            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "--profile",
                    "light",
                    "arabize",
                    "--json",
                    "--glossary",
                    "kuwait",
                    "--only-keys",
                    "notes",
                    "--text",
                    json.dumps({"civil_id": "290051200018", "notes": "Civil ID Renewal Request"}),
                    "--output",
                    str(out),
                ]
            )
            self.assertEqual(rc, 0)
            req = _MockOllamaHandler.recorded_requests[-1]
            self.assertEqual(req["model"], "qwen3:4b")
            self.assertIn("وزارة الداخلية", req["messages"][0]["content"])

    def test_cross_check_detects_missing_literal(self) -> None:
        issues = mod._cross_check_literals(
            {"civil_id": "290051200018", "iban": "KW81CBKU0000000000001234560101"},
            "Civil ID: 290051200018",
            set(mod.DEFAULT_PROTECTED_KEYS),
        )
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["field"], "iban")

    def test_batch_and_resume_skip_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = Path(tmp) / "in"
            out_dir = Path(tmp) / "out"
            in_dir.mkdir()
            (in_dir / "doc1.txt").write_text("Civil ID: 290051200018\nNotes: Renewal request", encoding="utf-8")

            rc1 = mod.main(["--host", self.host, "batch", str(in_dir), str(out_dir), "--fields", "civil_id,notes"])
            self.assertEqual(rc1, 0)
            summary1 = json.loads((out_dir / "batch_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary1["ok"], 1)
            self.assertEqual(summary1["skipped"], 0)

            rc2 = mod.main(
                ["--host", self.host, "batch", str(in_dir), str(out_dir), "--fields", "civil_id,notes", "--resume"]
            )
            self.assertEqual(rc2, 0)
            summary2 = json.loads((out_dir / "batch_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary2["skipped"], 1)

    def test_extract_and_fill_blocks_invalid_civil_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.txt"
            src.write_text("Civil ID: 999999999999", encoding="utf-8")
            tpl = Path(tmp) / "tpl.docx"
            tpl.write_bytes(b"placeholder")
            out = Path(tmp) / "out.docx"
            # Override mock handler to return invalid civil_id via monkey-patching run_extract
            orig = mod.run_extract
            mod.run_extract = lambda *a, **kw: {"civil_id": "999999999999", "notes": "bad"}
            try:
                rc = mod.main(["--host", self.host, "extract-and-fill", str(src), str(tpl), str(out)])
            finally:
                mod.run_extract = orig
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())
            audit = json.loads(Path(f"{out.with_suffix('.data.json')}.audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["fill_status"], "BLOCKED_BY_VALIDATION")

    def test_status_reports_missing_models_for_profile(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT_DIR / "scripts" / "strict_entry.py"),
                "local-ai",
                "--host",
                self.host,
                "--profile",
                "light",
                "status",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["active_profile"], "light")
        self.assertIn("qwen2.5vl:3b", report["missing_models"])
        self.assertIn("ollama pull qwen3:4b", report["pull_commands"])

    def test_validate_warns_on_arabic_indic_digits(self) -> None:
        res = mod.validate_extracted_fields({"civil_id": "٢٩٠٠٥١٢٠٠٠١٨"})
        self.assertFalse(res["valid"])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertEqual(res["warnings"][0]["code"], "ARABIC_INDIC_DIGITS_DETECTED")
        self.assertEqual(res["warnings"][0]["ascii_candidate"], "290051200018")

    def test_batch_export_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = Path(tmp) / "in"
            out_dir = Path(tmp) / "out"
            csv_out = out_dir / "all.csv"
            in_dir.mkdir()
            (in_dir / "doc1.txt").write_text("Civil ID: 290051200018\nNotes: Renewal request", encoding="utf-8")

            rc = mod.main(
                [
                    "--host",
                    self.host,
                    "batch",
                    str(in_dir),
                    str(out_dir),
                    "--fields",
                    "civil_id,notes",
                    "--export-csv",
                    str(csv_out),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(csv_out.exists())
            content = csv_out.read_text(encoding="utf-8-sig")
            self.assertIn("_source_file", content)
            self.assertIn("290051200018", content)
            summary = json.loads((out_dir / "batch_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["exports"]["csv"], str(csv_out))

    def test_specialized_glossary_aliases_load(self) -> None:
        for alias, expected_term in (
            ("moi", "وزارة الداخلية"),
            ("pam", "الهيئة العامة للقوى العاملة"),
            ("moci", "وزارة التجارة والصناعة"),
            ("accounting", "ميزان المراجعة"),
        ):
            g = mod._load_glossary(alias)
            self.assertIsInstance(g, dict)
            self.assertIn(expected_term, g.values())

    def test_review_html_includes_only_flagged_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            # Clean record
            (bdir / "ok.json").write_text(json.dumps({"civil_id": "290051200018"}), encoding="utf-8")
            (bdir / "ok.json.audit.json").write_text(
                json.dumps({"source_file": "ok.pdf", "validation": {"valid": True, "errors": [], "warnings": []}, "cross_check_issues": []}),
                encoding="utf-8",
            )
            # Flagged record
            (bdir / "bad.json").write_text(json.dumps({"civil_id": "999999999999"}), encoding="utf-8")
            (bdir / "bad.json.audit.json").write_text(
                json.dumps(
                    {
                        "source_file": "bad.pdf",
                        "validation": {"valid": False, "errors": [{"field": "civil_id", "flags": ["INVALID"]}], "warnings": []},
                        "cross_check_issues": [],
                    }
                ),
                encoding="utf-8",
            )
            out_html = bdir / "review.html"
            rc = mod.main(["review-html", str(bdir), "-o", str(out_html)])
            self.assertEqual(rc, 0)
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("bad.pdf", html_text)
            self.assertNotIn("ok.pdf", html_text)
            self.assertIn("تصدير JSON المصحّح", html_text)

    def test_setup_script_sh_and_ps1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sh_path = Path(tmp) / "setup.sh"
            ps1_path = Path(tmp) / "setup.ps1"
            self.assertEqual(mod.main(["--profile", "light", "setup-script", "--format", "sh", "-o", str(sh_path)]), 0)
            self.assertEqual(mod.main(["--profile", "high", "setup-script", "--format", "ps1", "-o", str(ps1_path)]), 0)
            self.assertIn("ollama pull qwen3:4b", sh_path.read_text(encoding="utf-8"))
            self.assertIn("ollama pull qwen2.5-coder:14b", ps1_path.read_text(encoding="utf-8"))

    def test_prepare_dataset_and_training_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "src"
            lbl_dir = Path(tmp) / "lbl"
            out_dir = Path(tmp) / "ds"
            src_dir.mkdir()
            lbl_dir.mkdir()

            (src_dir / "a.txt").write_text("Civil ID: 290051200019\nNotes: Renewal", encoding="utf-8")
            (lbl_dir / "a.json").write_text(json.dumps({"civil_id": "290051200019", "notes": "تجديد"}), encoding="utf-8")
            (src_dir / "b.txt").write_text("Civil ID: 290051200019\nNotes: Transfer", encoding="utf-8")
            (lbl_dir / "b.json").write_text(json.dumps({"civil_id": "290051200019", "notes": "تحويل"}), encoding="utf-8")
            (src_dir / "bad.txt").write_text("Civil ID: 999999999999", encoding="utf-8")
            (lbl_dir / "bad.json").write_text(json.dumps({"civil_id": "999999999999"}), encoding="utf-8")

            rc = mod.main(["prepare-dataset", str(src_dir), str(lbl_dir), str(out_dir), "--val-ratio", "0.5"])
            self.assertEqual(rc, 0)

            manifest = json.loads((out_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["train_count"], 1)
            self.assertEqual(manifest["val_count"], 1)
            self.assertEqual(manifest["rejected_invalid_count"], 1)

            dry = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ROOT_DIR / "training" / "train_qlora_unsloth.py"),
                    "--train-file",
                    str(out_dir / "train.jsonl"),
                    "--val-file",
                    str(out_dir / "val.jsonl"),
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            info = json.loads(dry.stdout)
            self.assertEqual(info["train_records"], 1)
            self.assertEqual(info["val_records"], 1)


if __name__ == "__main__":
    unittest.main()

"""FacturFlow MCP server verification: real stdio JSON-RPC 2.0 against the real API.

Run from the repository root::

    python -u sdk/verify_mcp.py

Checks:
  1. Real ``src.server:app`` served by uvicorn on 127.0.0.1:<ephemeral> with a temp SQLite DB.
  2. ``python -m facturflow.mcp_server --base-url <url>`` spawned via subprocess.Popen (pipes).
  3. MCP handshake: initialize (serverInfo.version == 1.2.0), notifications/initialized, ping,
     tools/list (5 tools), tools/call for every tool, resources/list + resources/read.
  4. Error paths: unknown tool -> isError, unknown method -> -32601, bad JSON -> -32700.
  5. Stdout purity (no stray text), zero CJK characters in mcp/, mcp_server.py and this file.

Exit code 0 and ``MCP_VERIFY: PASS`` on success.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

SDK_DIR = Path(__file__).resolve().parent
REPO_ROOT = SDK_DIR.parent
PY_SRC = SDK_DIR / "python"
MCP_DIR = SDK_DIR / "mcp"
MCP_SERVER = PY_SRC / "facturflow" / "mcp_server.py"
WORK_ROOT = REPO_ROOT  # temp SQLite DB lives under ventures/facturflow

CJK_RE = re.compile(
    "[\u2e80-\u2eff\u2f00-\u2fdf\u3000-\u303f\u3040-\u30ff\u3100-\u31bf"
    "\u3400-\u4dbf\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff"
    "\ufe30-\ufe4f\uff00-\uffef\U00020000-\U0003ffff]"
)

RESULTS: List[Dict[str, Any]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""), flush=True)
    return bool(ok)


# ------------------------------------------------------------------------- API
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_server(tmp: Path) -> Dict[str, Any]:
    import uvicorn  # imported late so failures are reported cleanly

    sys.path.insert(0, str(REPO_ROOT))
    os.environ["FF_DB_PATH"] = str(tmp / "verify_mcp.db")
    os.environ["FF_FREE_DAILY_LIMIT"] = "1000"

    from src.server import app  # noqa: E402

    port = free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="facturflow-uvicorn", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    last = ""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/health", timeout=2) as resp:
                if resp.status == 200:
                    return {"url": url, "server": server, "thread": thread}
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(0.1)
    server.should_exit = True
    raise RuntimeError(f"uvicorn did not become ready: {last}")


def stop_server(handle: Dict[str, Any]) -> None:
    handle["server"].should_exit = True
    handle["thread"].join(timeout=20)
    if handle["thread"].is_alive():
        handle["server"].force_exit = True
        handle["thread"].join(timeout=5)


# ------------------------------------------------------------------------- MCP
class McpClient:
    """Minimal MCP client speaking newline-delimited JSON-RPC 2.0 over real pipes."""

    def __init__(self, url: str, cwd: Path) -> None:
        env = dict(os.environ)
        env.pop("FACTURFLOW_API_KEY", None)
        env.pop("RAPIDAPI_KEY", None)
        env.pop("FACTURFLOW_PROXY", None)
        env["PYTHONPATH"] = str(PY_SRC)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        self.proc = subprocess.Popen(  # noqa: S603
            [sys.executable, "-u", "-m", "facturflow.mcp_server", "--base-url", url],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.next_id = 0
        self.raw_lines: List[str] = []

    def send(self, message: Dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        message: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def read(self, timeout: float = 120.0) -> Dict[str, Any]:
        assert self.proc.stdout is not None
        box: Dict[str, Any] = {}

        def _reader() -> None:
            try:
                box["line"] = self.proc.stdout.readline()  # type: ignore[union-attr]
            except Exception as exc:  # noqa: BLE001
                box["error"] = exc

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            raise TimeoutError("No response from MCP server within timeout")
        if "error" in box:
            raise RuntimeError(f"stdout read failed: {box['error']}")
        line = box.get("line") or b""
        if not line:
            raise RuntimeError("MCP server closed stdout")
        text = line.decode("utf-8")
        self.raw_lines.append(text)
        return json.loads(text)

    def request(self, method: str, params: Optional[Dict[str, Any]] = None,
                timeout: float = 120.0) -> Dict[str, Any]:
        self.next_id += 1
        msg_id = self.next_id
        self.send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        response = self.read(timeout)
        if response.get("id") != msg_id:
            raise RuntimeError(f"Response id mismatch: expected {msg_id}, got {response.get('id')}")
        return response

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        response = self.request("tools/call", {"name": name, "arguments": arguments})
        return response.get("result") or {}

    def close(self) -> Optional[str]:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            stderr = self.proc.stderr.read().decode("utf-8", "replace") if self.proc.stderr else ""
        except Exception:  # noqa: BLE001
            stderr = ""
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        return stderr


def as_json(result: Dict[str, Any]) -> Dict[str, Any]:
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    content = result.get("content") or []
    if content and isinstance(content[0], dict):
        try:
            return json.loads(content[0].get("text") or "{}")
        except ValueError:
            return {}
    return {}


def tool_text(result: Dict[str, Any]) -> str:
    content = result.get("content") or []
    return content[0].get("text", "") if content and isinstance(content[0], dict) else ""


def main() -> int:
    print("[1] Server boot", flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="ff_mcp_verify_", dir=str(WORK_ROOT)))
    out_dir = tmp / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    handle = start_server(tmp)
    url = handle["url"]
    check("uvicorn on ephemeral port", True, url)
    client = McpClient(url, cwd=PY_SRC)
    stderr_text = ""
    try:
        print("[2] MCP handshake over stdio subprocess", flush=True)
        init = client.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "verify_mcp", "version": "1.0.0"},
        })
        result = init.get("result") or {}
        info = result.get("serverInfo") or {}
        caps = result.get("capabilities") or {}
        check("initialize serverInfo.version", info.get("version") == "1.2.0", str(info))
        check("initialize serverInfo.name", info.get("name") == "facturflow-einvoice", str(info.get("name")))
        check("initialize protocolVersion", result.get("protocolVersion") == "2024-11-05",
              str(result.get("protocolVersion")))
        check("initialize capabilities tools+resources", "tools" in caps and "resources" in caps, str(caps))

        client.notify("notifications/initialized")
        ping = client.request("ping")
        check("ping returns {}", ping.get("result") == {}, str(ping.get("result")))
        bad_json_line = None
        try:
            client.request("tools/list")  # makes sure notifications produced no stray frame
            bad_json_line = "no stray response"
        except Exception as exc:  # noqa: BLE001
            bad_json_line = f"stray frame: {exc}"
        check("notifications/initialized produced no response", bad_json_line == "no stray response", bad_json_line)

        print("[3] tools/list", flush=True)
        tools = (client.request("tools/list").get("result") or {}).get("tools") or []
        names = [t.get("name") for t in tools]
        expected = [
            "facturflow_validate_invoice",
            "facturflow_extract_datev",
            "facturflow_batch_extract",
            "facturflow_generate_einvoice",
            "facturflow_get_sample",
        ]
        check("5 tools listed", len(tools) == 5, f"{len(names)} tools")
        check("all tool names present", all(n in names for n in expected), ", ".join(map(str, names)))
        schemas_ok = all(
            isinstance(t.get("inputSchema"), dict) and t["inputSchema"].get("type") == "object"
            for t in tools
        )
        check("every tool has a JSON Schema inputSchema", schemas_ok)
        check("every tool has a description", all(bool(t.get("description")) for t in tools))

        print("[4] facturflow_get_sample", flush=True)
        de = client.call_tool("facturflow_get_sample", {"country": "de"})
        de_payload = as_json(de)
        de_invoice = de_payload.get("invoice") or {}
        de_xml = de_payload.get("cii_xml") or ""
        check("sample de returns invoice + CII XML", bool(de_invoice) and de_xml.startswith("<?xml"),
              f"number={de_invoice.get('invoice_number')} xml={len(de_xml)} bytes")
        fr = client.call_tool("facturflow_get_sample", {"country": "fr"})
        fr_payload = as_json(fr)
        fr_invoice = fr_payload.get("invoice") or {}
        fr_xml = fr_payload.get("cii_xml") or ""
        check("sample fr returns invoice + CII XML",
              bool(fr_invoice) and fr_xml.startswith("<?xml") and fr_invoice.get("currency") == "EUR",
              f"number={fr_invoice.get('invoice_number')}")

        print("[5] facturflow_validate_invoice", flush=True)
        valid = as_json(client.call_tool("facturflow_validate_invoice", {"xml": de_xml}))
        check("valid XML -> valid: true", valid.get("valid") is True,
              f"rules_passed={valid.get('rules_passed')}/{valid.get('rules_checked')}")
        tampered_xml = de_xml.replace("<ram:LineTotalAmount>", "<ram:LineTotalAmount>-1</ram:LineTotalAmount><!--", 1)
        if tampered_xml == de_xml:  # fallback tamper: drop the seller VAT id
            tampered_xml = re.sub(r"<ram:ID>DE\d{9}</ram:ID>", "<ram:ID>INVALID</ram:ID>", de_xml)
        tampered = as_json(client.call_tool("facturflow_validate_invoice", {"xml": tampered_xml}))
        check("tampered XML -> valid: false", tampered.get("valid") is False,
              f"errors={len(tampered.get('errors') or [])}")

        print("[6] facturflow_generate_einvoice (pdfa3)", flush=True)
        pdf_path = out_dir / "invoice_de.pdf"
        gen = client.call_tool("facturflow_generate_einvoice",
                               {"invoice": de_invoice, "format": "pdfa3", "output_path": str(pdf_path)})
        gen_payload = as_json(gen)
        pdf_bytes = pdf_path.read_bytes() if pdf_path.is_file() else b""
        check("generated PDF written to output_path", pdf_bytes.startswith(b"%PDF-"),
              f"{len(pdf_bytes)} bytes, format={gen_payload.get('format')}")
        check("pdfa3 result reports no big base64 inline", "data_base64" not in gen_payload,
              str(gen_payload.get("hint", ""))[:120])

        print("[7] facturflow_extract_datev (from generated PDF)", flush=True)
        datev_path = out_dir / "buchungsstapel.csv"
        ext = client.call_tool("facturflow_extract_datev",
                               {"file_path": str(pdf_path), "save_datev_path": str(datev_path)})
        ext_payload = as_json(ext)
        datev_raw = datev_path.read_bytes() if datev_path.is_file() else b""
        check("extract from hybrid PDF returns parsed invoice + totals",
              bool(ext_payload.get("parsed_invoice")) and bool((ext_payload.get("totals") or {}).get("grand_total")),
              str(ext_payload.get("totals")))
        check("DATEV CSV starts with EXTF;700", datev_raw.lstrip(b"\xef\xbb\xbf").startswith(b"EXTF;700"),
              datev_raw[:40].decode("utf-8", "replace"))
        check("DATEV CSV saved as utf-8-sig (BOM)", datev_raw.startswith(b"\xef\xbb\xbf"), str(len(datev_raw)))

        print("[8] facturflow_batch_extract (DE PDF + FR XML)", flush=True)
        fr_xml_path = out_dir / "invoice_fr.xml"
        fr_xml_path.write_text(fr_xml, encoding="utf-8")
        batch_datev = out_dir / "merged_datev.csv"
        batch_excel = out_dir / "merged_batch.xlsx"
        batch = client.call_tool("facturflow_batch_extract", {
            "file_paths": [str(pdf_path), str(fr_xml_path)],
            "include_excel": True,
            "only_valid_in_exports": True,
            "save_datev_path": str(batch_datev),
            "save_excel_path": str(batch_excel),
        })
        batch_payload = as_json(batch)
        check("batch valid_count == 2", batch_payload.get("valid_count") == 2,
              f"valid={batch_payload.get('valid_count')} exported={batch_payload.get('exported_count')} "
              f"totals={batch_payload.get('totals_by_currency')}")
        check("batch returns per-invoice summaries",
              isinstance(batch_payload.get("items"), list) and len(batch_payload["items"]) == 2,
              str([i.get("filename") for i in (batch_payload.get("items") or [])]))
        batch_datev_raw = batch_datev.read_bytes() if batch_datev.is_file() else b""
        check("merged DATEV CSV starts with EXTF;700",
              batch_datev_raw.lstrip(b"\xef\xbb\xbf").startswith(b"EXTF;700"),
              f"{len(batch_datev_raw)} bytes")
        excel_raw = batch_excel.read_bytes() if batch_excel.is_file() else b""
        check("merged Excel starts with PK\\x03\\x04", excel_raw.startswith(b"PK\x03\x04"), f"{len(excel_raw)} bytes")
        sheet_names: List[str] = []
        if excel_raw:
            with zipfile.ZipFile(str(batch_excel)) as wb:
                sheet_names = re.findall(r'<sheet[^>]*name="([^"]+)"', wb.read("xl/workbook.xml").decode("utf-8"))
        check("merged Excel has 5 sheets", len(sheet_names) == 5, ", ".join(sheet_names))
        dump = json.dumps(batch_payload)
        check("big base64 never dumped into tool output", '"merged_excel_base64"' not in dump
              and batch_payload.get("merged_excel_inline") is None,
              str(batch_payload.get("merged_excel_hint", ""))[:100])

        docs_batch = as_json(client.call_tool("facturflow_batch_extract", {
            "documents": [
                {"filename": "de.xml", "xml": de_xml},
                {"filename": "fr.pdf", "pdf_base64": __import__("base64").b64encode(
                    _generate_fr_pdf(client, fr_invoice, out_dir)).decode("ascii")},
            ],
            "include_excel": False,
        }))
        check("inline documents batch valid_count == 2", docs_batch.get("valid_count") == 2,
              f"valid={docs_batch.get('valid_count')} invalid={docs_batch.get('invalid_count')}")

        print("[9] resources/list + resources/read", flush=True)
        resources = (client.request("resources/list").get("result") or {}).get("resources") or []
        uris = [r.get("uri") for r in resources]
        check("2 resources listed", len(resources) == 2, ", ".join(map(str, uris)))
        guide = client.request("resources/read", {"uri": "facturflow://guides/eu-mandates-2026-2027"})
        guide_text = ((guide.get("result") or {}).get("contents") or [{}])[0].get("text", "")
        check("guide resource mentions 2027 + 800,000 + non-tax-advice",
              "2027" in guide_text and "800,000" in guide_text and "not tax advice" in guide_text.lower())
        pricing = client.request("resources/read", {"uri": "facturflow://pricing/rapidapi"})
        pricing_text = ((pricing.get("result") or {}).get("contents") or [{}])[0].get("text", "")
        check("pricing resource mentions $29 / 1,000 / 50 + RapidAPI link",
              "$29" in pricing_text and "1,000" in pricing_text and "50" in pricing_text
              and "rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing" in pricing_text)
        missing = client.request("resources/read", {"uri": "facturflow://does-not-exist"})
        check("unknown resource -> error", (missing.get("error") or {}).get("code") == -32602)

        print("[10] error paths", flush=True)
        unknown_tool = client.call_tool("facturflow_delete_everything", {})
        check("unknown tool -> isError true", unknown_tool.get("isError") is True, tool_text(unknown_tool)[:90])
        bad_args = client.call_tool("facturflow_validate_invoice", {})
        check("missing xml/file_path -> isError true", bad_args.get("isError") is True, tool_text(bad_args)[:90])
        unknown_method = client.request("totally/unknown", {})
        check("unknown method -> -32601", (unknown_method.get("error") or {}).get("code") == -32601,
              str(unknown_method.get("error")))
        client.send({"jsonrpc": "2.0", "id": 9999, "method": "ping", "params": {}})
        assert client.proc.stdin is not None
        client.proc.stdin.write(b"{this is not json\n")
        client.proc.stdin.flush()
        first = client.read()
        second = client.read(timeout=30)
        codes = {first.get("id"): (first.get("error") or {}).get("code"),
                 second.get("id"): (second.get("error") or {}).get("code")}
        check("invalid JSON -> -32700 and loop survives", codes.get(9999) is None and -32700 in codes.values(),
              str(codes))

        stray = [line for line in client.raw_lines if line.strip() and not line.strip().startswith("{")]
        protocol_ok = True
        for line in client.raw_lines:
            try:
                frame = json.loads(line)
            except ValueError:
                protocol_ok = False
                continue
            if frame.get("jsonrpc") != "2.0":
                protocol_ok = False
        check("stdout carries JSON-RPC frames only", not stray and protocol_ok, f"{len(client.raw_lines)} frames")
    finally:
        stderr_text = client.close() or ""

    print("[11] process + file hygiene", flush=True)
    check("MCP server exits 0 on stdin EOF", client.proc.returncode == 0, f"exit={client.proc.returncode}")
    check("diagnostics went to stderr", "facturflow-mcp" in stderr_text, stderr_text.strip().splitlines()[-1][:100]
          if stderr_text.strip() else "stderr empty")

    stop_server(handle)

    targets: List[Path] = [MCP_SERVER, Path(__file__).resolve()]
    if MCP_DIR.is_dir():
        targets += [p for p in MCP_DIR.rglob("*") if p.is_file()]
    offenders: List[str] = []
    for path in targets:
        text = path.read_text(encoding="utf-8", errors="replace")
        if CJK_RE.search(text):
            offenders.append(str(path.relative_to(SDK_DIR)))
    check("zero CJK characters in mcp/ + mcp_server.py + verify_mcp.py", not offenders, ", ".join(offenders) or
          f"{len(targets)} files scanned")

    failed = [r for r in RESULTS if not r["ok"]]
    print("", flush=True)
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed", flush=True)
    if failed:
        print("MCP_VERIFY: FAIL", flush=True)
        return 1
    print("MCP_VERIFY: PASS", flush=True)
    return 0


def _generate_fr_pdf(client: McpClient, invoice: Dict[str, Any], out_dir: Path) -> bytes:
    """Build the FR hybrid PDF via the MCP generate tool using an inline base64 path (small PDFs only)."""
    import base64

    result = as_json(client.call_tool("facturflow_generate_einvoice", {"invoice": invoice, "format": "pdfa3", "output_path": str(out_dir / "invoice_fr.pdf")}))
    encoded = result.get("data_base64")
    if encoded:
        return base64.b64decode(encoded)
    saved = result.get("saved_path")
    if saved and Path(saved).is_file():
        return Path(saved).read_bytes()
    raise RuntimeError("FR PDF generation returned neither base64 nor a saved path")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(130)

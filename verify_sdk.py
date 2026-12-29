"""FacturFlow SDK verification: boots the real API on an ephemeral port and exercises every client.

Run from the repository root::

    python -u sdk/verify_sdk.py

Checks:
  1. Real ``src.server:app`` served by uvicorn on 127.0.0.1:<ephemeral> with a temp SQLite DB.
  2. Python SDK: health, get_sample("de"), validate_xml, generate("pdfa3"), validate_file, extract_file.
  3. Python CLI via subprocess: sample, validate, extract.
  4. Node.js SDK (sdk/nodejs/index.mjs) against the same server via a ``node`` subprocess.
  5. n8n workflow JSON structure.
  6. Zero CJK characters in every file under sdk/.

Exit code 0 and ``SDK_VERIFY: PASS`` on success.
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
from typing import Any, Dict, List

SDK_DIR = Path(__file__).resolve().parent
REPO_ROOT = SDK_DIR.parent
PY_SRC = SDK_DIR / "python"
NODE_DIR = SDK_DIR / "nodejs"
WORKFLOW = SDK_DIR / "n8n" / "facturflow-email-to-datev-workflow.json"
BATCH_WORKFLOW = SDK_DIR / "n8n" / "facturflow-batch-zip-to-datev-workflow.json"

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


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_server(tmp: Path) -> Dict[str, Any]:
    """Start uvicorn in a daemon thread; returns handle with url and shutdown callable."""
    import uvicorn  # imported late so failures are reported cleanly

    sys.path.insert(0, str(REPO_ROOT))
    os.environ["FF_DB_PATH"] = str(tmp / "verify.db")
    os.environ["FF_FREE_DAILY_LIMIT"] = "100"

    from src.server import app  # noqa: E402

    port = free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="facturflow-uvicorn", daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    last_error = ""
    while time.time() < deadline:
        if getattr(server, "started", False):
            try:
                with urllib.request.urlopen(url + "/health", timeout=2) as resp:
                    if resp.status == 200:
                        return {"url": url, "server": server, "thread": thread}
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
        time.sleep(0.1)
    server.should_exit = True
    raise RuntimeError(f"uvicorn did not become ready: {last_error}")


def stop_server(handle: Dict[str, Any]) -> None:
    server = handle["server"]
    server.should_exit = True
    handle["thread"].join(timeout=20)
    if handle["thread"].is_alive():
        server.force_exit = True
        handle["thread"].join(timeout=5)


def run(cmd: List[str], env_extra: Dict[str, str], cwd: Path, timeout: float = 120) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("FACTURFLOW_API_KEY", None)
    env.pop("RAPIDAPI_KEY", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(env_extra)
    return subprocess.run(
        cmd, cwd=str(cwd), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def test_python_sdk(url: str, tmp: Path) -> None:
    print("[2] Python SDK", flush=True)
    sys.path.insert(0, str(PY_SRC))
    import facturflow
    from facturflow import FacturFlowClient, FacturFlowError

    check("python import exports", facturflow.__version__ == "1.3.2"
          and FacturFlowClient is not None and issubclass(FacturFlowError, Exception)
          and callable(facturflow.validate_document),
          f"__version__={facturflow.__version__}")

    client = FacturFlowClient(base_url=url, timeout=60)
    health = client.health()
    check("health()", health.get("status") == "ok", f"version={health.get('version')}")

    sample = client.get_sample("de")
    xml = sample.get("cii_xml") or ""
    check("get_sample('de')", bool(xml) and "invoice" in sample, f"{len(xml)} chars")

    validation = client.validate_xml(xml)
    checked = int(validation.get("rules_checked") or 0)
    passed = int(validation.get("rules_passed") or 0)
    check("validate_xml()", bool(validation.get("valid")) and checked > 0,
          f"valid={validation.get('valid')} rules={passed}/{checked}")

    pdf = client.generate(sample["invoice"], fmt="pdfa3")
    hybrid = isinstance(pdf, bytes) and pdf.startswith(b"%PDF-") and b"factur-x.xml" in pdf
    check("generate('pdfa3')", hybrid, f"{len(pdf) if isinstance(pdf, bytes) else 0} bytes hybrid={hybrid}")

    b64 = client.generate(sample["invoice"], fmt="ubl_xml", return_base64=True)
    ubl_ok = isinstance(b64, dict) and client.decode_base64(b64.get("data_base64", "")).lstrip().startswith(b"<?xml")
    check("generate(return_base64=True)", ubl_ok, f"filename={b64.get('filename') if isinstance(b64, dict) else None}")

    xml_path = tmp / "sample_de.xml"
    xml_path.write_text(xml, encoding="utf-8")
    file_check = client.validate_file(xml_path)
    check("validate_file()", bool(file_check.get("valid")), f"source={file_check.get('source')}")

    pdf_path = tmp / "invoice.pdf"
    pdf_path.write_bytes(pdf)
    extracted = client.extract_file(pdf_path)
    datev = extracted.get("datev_csv") or ""
    check("extract_file() -> EXTF;700", datev.startswith("EXTF;700"),
          f"header={datev.splitlines()[0][:24]!r}" if datev else "no datev")

    # v1.1 batch methods: files, zip, and inline documents
    fr_xml = client.get_sample("fr").get("cii_xml") or ""
    fr_path = tmp / "sample_fr.xml"
    fr_path.write_text(fr_xml, encoding="utf-8")
    b_files = client.batch_extract_files([pdf_path, fr_path])
    check("batch_extract_files() -> 2/2 valid + EXTF;700 + xlsx",
          b_files.get("valid_count") == 2 and b_files.get("exported_count") == 2
          and (b_files.get("merged_datev_csv") or "").startswith("EXTF;700")
          and bool(b_files.get("merged_excel_base64")),
          f"exported={b_files.get('exported_count')} totals={b_files.get('totals_by_currency')}")

    zip_path = tmp / "batch_invoices.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(pdf_path, "de_invoice.pdf")
        zf.write(fr_path, "fr_invoice.xml")
    b_zip = client.batch_extract_zip(zip_path)
    check("batch_extract_zip() -> 2/2 valid + merged xlsx decodes",
          b_zip.get("valid_count") == 2 and b_zip.get("exported_count") == 2
          and client.decode_base64(b_zip.get("merged_excel_base64", "")).startswith(b"PK\x03\x04"),
          f"filename={b_zip.get('merged_excel_filename')}")

    b_docs = client.batch_extract_documents([
        {"filename": "de.xml", "xml": xml},
        {"filename": "fr.xml", "xml": fr_xml},
    ])
    check("batch_extract_documents() -> 2/2 valid",
          b_docs.get("valid_count") == 2 and b_docs.get("exported_count") == 2,
          f"batch_id={b_docs.get('batch_id')}")

    # The API never raises 5xx on hostile input: it returns valid=False with a security/parse error code.
    malformed = client.validate_xml("<Invoice>broken")
    codes = malformed.get("error_codes") or []
    check("malformed doc -> valid=False", malformed.get("valid") is False and len(codes) > 0,
          f"error_codes={codes}")

    try:
        client.generate({"invoice_number": "X"}, fmt="nope")
        check("bad format rejected client-side", False, "no error raised")
    except FacturFlowError as exc:
        check("bad format rejected client-side", exc.status_code == 422)

    try:
        client.generate({"invoice_number": "X"}, fmt="cii_xml")
        check("invalid invoice -> 422", False, "no error raised")
    except FacturFlowError as exc:
        check("invalid invoice -> 422", exc.status_code == 422, exc.detail[:70])

    check("error attributes", isinstance(FacturFlowError(429, "quota").to_dict().get("status_code"), int))

    try:
        client.validate_file(tmp / "does-not-exist.xml")
        check("missing file -> FacturFlowError", False, "no error raised")
    except FacturFlowError as exc:
        check("missing file -> FacturFlowError", exc.status_code == 0, exc.detail[:80])


def test_cli(url: str, tmp: Path) -> None:
    print("[3] Python CLI", flush=True)
    base = [sys.executable, "-m", "facturflow.cli"]
    env = {"PYTHONPATH": str(PY_SRC), "FACTURFLOW_BASE_URL": url}

    sample_out = tmp / "cli_sample.xml"
    proc = run(base + ["sample", "de", "--out", str(sample_out)], env, PY_SRC)
    check("cli sample de", proc.returncode == 0 and sample_out.exists() and "<" in sample_out.read_text("utf-8"),
          proc.stderr.strip()[-160:] or f"{sample_out.stat().st_size if sample_out.exists() else 0} bytes")

    proc = run(base + ["validate", str(sample_out)], env, PY_SRC)
    check("cli validate", proc.returncode == 0 and "VALID" in proc.stdout, proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else proc.stderr[-160:])

    # Offline MIT validator CLI (no server URL needed!)
    offline_env = {"PYTHONPATH": str(PY_SRC), "FACTURFLOW_BASE_URL": "http://127.0.0.1:1"}
    proc_loc = run(base + ["validate", str(sample_out), "--local", "--json"], offline_env, PY_SRC)
    loc_data = json.loads(proc_loc.stdout) if proc_loc.returncode == 0 and proc_loc.stdout.strip().startswith("{") else {}
    check("cli validate --local (100% offline MIT engine)",
          proc_loc.returncode == 0 and loc_data.get("valid") is True and int(loc_data.get("rules_checked") or 0) > 0,
          f"valid={loc_data.get('valid')} rules={loc_data.get('rules_passed')}/{loc_data.get('rules_checked')}")

    # Self-hosted MIT HTTP server (facturflow.local_server)
    from facturflow import FacturFlowClient as _LocalClient
    from facturflow.local_server import create_server

    local_httpd = create_server("127.0.0.1", 0)
    local_port = local_httpd.server_address[1]
    local_thread = threading.Thread(target=local_httpd.serve_forever, daemon=True)
    local_thread.start()
    try:
        local_url = f"http://127.0.0.1:{local_port}"
        with urllib.request.urlopen(local_url + "/health", timeout=5) as resp:
            hdata = json.loads(resp.read().decode("utf-8"))
        check("self-hosted MIT server GET /health",
              hdata.get("status") == "ok" and hdata.get("license") == "MIT" and hdata.get("network_calls") is False,
              f"engine={hdata.get('engine')} ver={hdata.get('version')}")
        local_client = _LocalClient(base_url=local_url, timeout=15)
        lres_xml = local_client.validate_file(sample_out)
        check("self-hosted MIT server POST /api/v1/validate (XML)",
              lres_xml.get("valid") is True and int(lres_xml.get("rules_checked") or 0) > 0,
              f"rules={lres_xml.get('rules_passed')}/{lres_xml.get('rules_checked')}")
        lres_pdf = local_client.validate_file(tmp / "invoice.pdf")
        check("self-hosted MIT server POST /api/v1/validate (hybrid PDF/A-3)",
              lres_pdf.get("valid") is True, f"standard={lres_pdf.get('standard_detected')}")

        # Edge cases requested during German Ablago DMS review: credit note (381), prepaid (BT-113), discounts (BT-107/BT-136)
        from facturflow import validate_document as _val_doc
        credit_note_xml = """<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
 xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
 xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
 <rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter>
  <ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter>
 </rsm:ExchangedDocumentContext>
 <rsm:ExchangedDocument><ram:ID>CN-2026-001</ram:ID><ram:TypeCode>381</ram:TypeCode>
  <ram:IssueDateTime><udt:DateTimeString format="102">20261229</udt:DateTimeString></ram:IssueDateTime>
 </rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction>
  <ram:IncludedSupplyChainTradeLineItem>
   <ram:AssociatedDocumentLineDocument><ram:LineID>1</ram:LineID></ram:AssociatedDocumentLineDocument>
   <ram:SpecifiedTradeProduct><ram:Name>Returned Consulting Block</ram:Name></ram:SpecifiedTradeProduct>
   <ram:SpecifiedLineTradeAgreement><ram:NetPriceProductTradePrice>
     <ram:ChargeAmount>100.00</ram:ChargeAmount></ram:NetPriceProductTradePrice></ram:SpecifiedLineTradeAgreement>
   <ram:SpecifiedLineTradeDelivery><ram:BilledQuantity unitCode="HUR">2</ram:BilledQuantity></ram:SpecifiedLineTradeDelivery>
   <ram:SpecifiedLineTradeSettlement>
    <ram:ApplicableTradeTax><ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>19</ram:RateApplicablePercent></ram:ApplicableTradeTax>
    <ram:SpecifiedTradeAllowanceCharge><ram:ChargeIndicator><udt:Indicator>false</udt:Indicator></ram:ChargeIndicator><ram:ActualAmount>20.00</ram:ActualAmount></ram:SpecifiedTradeAllowanceCharge>
    <ram:SpecifiedTradeSettlementLineMonetarySummation><ram:LineTotalAmount>180.00</ram:LineTotalAmount></ram:SpecifiedTradeSettlementLineMonetarySummation>
   </ram:SpecifiedLineTradeSettlement>
  </ram:IncludedSupplyChainTradeLineItem>
  <ram:ApplicableHeaderTradeAgreement>
   <ram:SellerTradeParty><ram:Name>Seller GmbH</ram:Name>
    <ram:PostalTradeAddress><ram:LineOne>Main St 1</ram:LineOne><ram:PostcodeCode>10115</ram:PostcodeCode><ram:CityName>Berlin</ram:CityName><ram:CountryID>DE</ram:CountryID></ram:PostalTradeAddress>
    <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">DE123456789</ram:ID></ram:SpecifiedTaxRegistration>
   </ram:SellerTradeParty>
   <ram:BuyerTradeParty><ram:Name>Buyer GmbH</ram:Name>
    <ram:PostalTradeAddress><ram:LineOne>Ring 2</ram:LineOne><ram:PostcodeCode>80331</ram:PostcodeCode><ram:CityName>Munich</ram:CityName><ram:CountryID>DE</ram:CountryID></ram:PostalTradeAddress>
   </ram:BuyerTradeParty>
  </ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeSettlement>
   <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
   <ram:PayeePartyCreditorFinancialAccount><ram:IBANID>DE89370400440532013000</ram:IBANID></ram:PayeePartyCreditorFinancialAccount>
   <ram:ApplicableTradeTax><ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode>
    <ram:RateApplicablePercent>19</ram:RateApplicablePercent><ram:BasisAmount>160.00</ram:BasisAmount>
    <ram:CalculatedAmount>30.40</ram:CalculatedAmount></ram:ApplicableTradeTax>
   <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    <ram:LineTotalAmount>180.00</ram:LineTotalAmount>
    <ram:AllowanceTotalAmount>20.00</ram:AllowanceTotalAmount>
    <ram:TaxBasisTotalAmount>160.00</ram:TaxBasisTotalAmount>
    <ram:TaxTotalAmount currencyID="EUR">30.40</ram:TaxTotalAmount>
    <ram:GrandTotalAmount>190.40</ram:GrandTotalAmount>
    <ram:TotalPrepaidAmount>50.00</ram:TotalPrepaidAmount>
    <ram:DuePayableAmount>140.40</ram:DuePayableAmount>
   </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
  </ram:ApplicableHeaderTradeSettlement>
 </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""
        cn_res = _val_doc(credit_note_xml.encode("utf-8"), "credit_note_prepaid_discount.xml")
        check("credit note (381) + line/doc discounts (BT-136/BT-107) + prepaid (BT-113) -> valid",
              cn_res.get("valid") is True and (cn_res.get("parsed_invoice") or {}).get("totals", {}).get("due_payable") == 140.4,
              f"valid={cn_res.get('valid')} errors={cn_res.get('errors')} due={(cn_res.get('parsed_invoice') or {}).get('totals', {}).get('due_payable')}")
    finally:
        local_httpd.shutdown()
        local_httpd.server_close()
        local_thread.join(timeout=5)

    datev_out = tmp / "cli_datev.csv"
    proc = run(base + ["extract", str(sample_out), "--datev", str(datev_out)], env, PY_SRC)
    header = datev_out.read_text("utf-8").splitlines()[0] if datev_out.exists() else ""
    check("cli extract --datev", proc.returncode == 0 and header.startswith("EXTF;700"),
          proc.stderr.strip()[-160:] or f"header={header[:16]!r}")

    invoice_json = tmp / "invoice.json"
    invoice_payload = {"invoice_number": "FF-CLI-1"}
    try:
        sys.path.insert(0, str(PY_SRC))
        from facturflow import FacturFlowClient as _C
        invoice_payload = _C(base_url=url).get_sample("de")["invoice"]
    except Exception:  # noqa: BLE001 - fallback keeps the CLI invocation meaningful
        pass
    invoice_json.write_text(json.dumps({"invoice": invoice_payload}), encoding="utf-8")
    proc = run(base + ["generate", str(invoice_json), "--format", "cii_xml",
                       "--out", str(tmp / "cli_gen.xml")], env, PY_SRC)
    check("cli generate cii_xml", proc.returncode == 0, proc.stdout.strip()[-160:] or proc.stderr.strip()[-160:])

    b_datev_out = tmp / "cli_batch_datev.csv"
    b_xlsx_out = tmp / "cli_batch.xlsx"
    b_acc_out = tmp / "cli_batch_acc.csv"
    proc = run(base + ["batch-extract", str(tmp / "batch_invoices.zip"),
                       "--datev", str(b_datev_out), "--excel", str(b_xlsx_out),
                       "--accounting", str(b_acc_out)], env, PY_SRC)
    check("cli batch-extract --datev --excel --accounting",
          proc.returncode == 0
          and b_datev_out.exists() and b_datev_out.read_text("utf-8").startswith("EXTF;700")
          and b_xlsx_out.exists() and b_xlsx_out.read_bytes().startswith(b"PK\x03\x04")
          and b_acc_out.exists() and "BATCH_TOTAL" in b_acc_out.read_text("utf-8"),
          proc.stdout.strip().replace("\n", " | ")[:160] or proc.stderr.strip()[-160:])

    proc_sum = run(base + ["batch-extract", str(tmp / "batch_invoices.zip")], env, PY_SRC)
    check("cli batch-extract summary stdout",
          proc_sum.returncode == 0 and "2/2 valid" in proc_sum.stdout and "EUR" in proc_sum.stdout,
          proc_sum.stdout.strip().replace("\n", " | ")[:160] or proc_sum.stderr.strip()[-160:])


NODE_SCRIPT = r"""
import { readFile, writeFile, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { FacturFlowClient, FacturFlowError } from './index.mjs';

const url = process.argv[2];
const out = await mkdtemp(join(tmpdir(), 'ff-node-verify-'));
const results = [];
const check = (name, ok, detail = '') => results.push({ name, ok: Boolean(ok), detail });

try {
  const client = new FacturFlowClient({ baseUrl: url });
  const health = await client.health();
  check('node health()', health.status === 'ok', `version=${health.version}`);

  const sample = await client.getSample('de');
  const xml = sample.cii_xml || '';
  check("node getSample('de')", xml.length > 0, `${xml.length} chars`);

  const validation = await client.validateXml(xml);
  check('node validateXml()', validation.valid === true && validation.rules_checked > 0,
    `valid=${validation.valid} rules=${validation.rules_passed}/${validation.rules_checked}`);

  const pdf = await client.generate(sample.invoice, 'pdfa3');
  const hybrid = Buffer.isBuffer(pdf) && pdf.subarray(0, 5).toString('latin1') === '%PDF-'
    && pdf.includes(Buffer.from('factur-x.xml'));
  check("node generate('pdfa3')", hybrid, `${pdf.length} bytes`);

  const b64 = await client.generate(sample.invoice, 'ubl_xml', true);
  const decoded = Buffer.from(b64.data_base64, 'base64').toString('utf8');
  check('node generate(returnBase64)', decoded.trimStart().startsWith('<?xml'), `filename=${b64.filename}`);

  const xmlPath = join(out, 'sample_de.xml');
  await writeFile(xmlPath, xml, 'utf8');
  const fileCheck = await client.validateFile(xmlPath);
  check('node validateFile()', fileCheck.valid === true, `source=${fileCheck.source}`);

  const pdfPath = join(out, 'invoice.pdf');
  await writeFile(pdfPath, pdf);
  const extracted = await client.extractFile(pdfPath);
  const datev = extracted.datev_csv || '';
  check('node extractFile() -> EXTF;700', datev.startsWith('EXTF;700'), `header="${datev.slice(0, 16)}"`);

  const frSample = await client.getSample('fr');
  const frPath = join(out, 'sample_fr.xml');
  await writeFile(frPath, frSample.cii_xml || '', 'utf8');
  const bFiles = await client.batchExtractFiles([pdfPath, frPath]);
  check('node batchExtractFiles() -> 2/2 valid + EXTF;700 + xlsx',
    bFiles.valid_count === 2 && bFiles.exported_count === 2
    && (bFiles.merged_datev_csv || '').startsWith('EXTF;700')
    && Boolean(bFiles.merged_excel_base64),
    `exported=${bFiles.exported_count}`);

  const bDocs = await client.batchExtractDocuments([
    { filename: 'de.xml', xml },
    { filename: 'fr.xml', xml: frSample.cii_xml || '' },
  ]);
  check('node batchExtractDocuments() -> 2/2 valid',
    bDocs.valid_count === 2 && bDocs.exported_count === 2,
    `batch_id=${bDocs.batch_id}`);

  let errored = false;
  try { await client.validateXml(''); } catch (err) { errored = err instanceof FacturFlowError; }
  check('node invalid input handled', errored);
} catch (err) {
  check('node suite completed', false, err && err.message ? err.message : String(err));
}
console.log('NODE_RESULTS=' + JSON.stringify(results));
process.exit(0);
"""


def test_node(url: str, tmp: Path) -> None:
    print("[4] Node.js SDK", flush=True)
    script = tmp / "node_verify.mjs"
    script.write_text(NODE_SCRIPT.replace("./index.mjs", (NODE_DIR / "index.mjs").as_uri()),
                      encoding="utf-8")
    try:
        proc = run(["node", str(script), url], {}, NODE_DIR, timeout=120)
    except FileNotFoundError:
        check("node runtime available", False, "node executable not found on PATH")
        return
    marker = [line for line in proc.stdout.splitlines() if line.startswith("NODE_RESULTS=")]
    if not marker:
        check("node suite ran", False, (proc.stderr or proc.stdout).strip()[-400:])
        return
    for item in json.loads(marker[-1][len("NODE_RESULTS="):]):
        check(item["name"], item["ok"], item.get("detail", ""))


def test_workflow() -> None:
    print("[5] n8n workflow", flush=True)
    try:
        data = json.loads(WORKFLOW.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        check("n8n workflow parses", False, str(exc))
        return
    nodes = data.get("nodes") or []
    connections = data.get("connections") or {}
    names = {n.get("name") for n in nodes}
    check("n8n workflow parses", True, f"{len(nodes)} nodes, {len(connections)} connections")
    check("n8n nodes + connections present", len(nodes) >= 5 and bool(connections))
    urls = [str(n.get("parameters", {}).get("url", "")) for n in nodes]
    check("n8n uses RapidAPI host", all("facturflow-zugferd-factur-x-api.p.rapidapi.com" in u
                                        for u in urls if u) and
          any(u.endswith("/api/v1/validate") for u in urls) and
          any(u.endswith("/api/v1/extract") for u in urls))
    if_node = next((n for n in nodes if n.get("type") == "n8n-nodes-base.if"), None)
    has_valid_cond = if_node is not None and "$json.valid" in json.dumps(if_node)
    check("n8n IF valid === true", has_valid_cond)
    dangling = [src for src in connections if src not in names] + [
        t.get("node") for outs in connections.values() for branch in outs.get("main", [])
        for t in branch if t.get("node") not in names]
    check("n8n graph fully connected", not dangling, f"dangling={dangling}")

    # v1.1 batch ZIP -> DATEV + Excel workflow
    try:
        bdata = json.loads(BATCH_WORKFLOW.read_text(encoding="utf-8"))
        bnodes = bdata.get("nodes") or []
        bconns = bdata.get("connections") or {}
        bnames = {n.get("name") for n in bnodes}
        burls = [str(n.get("parameters", {}).get("url", "")) for n in bnodes]
        bdangling = [src for src in bconns if src not in bnames] + [
            t.get("node") for outs in bconns.values() for branch in outs.get("main", [])
            for t in branch if t.get("node") not in bnames]
        check("n8n batch workflow valid & calls /api/v1/batch/extract",
              len(bnodes) >= 6 and bool(bconns) and not bdangling
              and any("facturflow-zugferd-factur-x-api.p.rapidapi.com/api/v1/batch/extract" in u for u in burls),
              f"{len(bnodes)} nodes, dangling={bdangling}")
    except Exception as exc:  # noqa: BLE001
        check("n8n batch workflow valid", False, str(exc))


def test_no_cjk() -> None:
    print("[6] CJK scan", flush=True)
    binary_exts = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".pdf", ".wasm", ".zip", ".gz", ".vsix"}
    files = [
        p for p in SDK_DIR.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and ".git" not in p.parts
        and p.suffix.lower() not in binary_exts
    ]
    bad: List[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if CJK_RE.search(line):
                bad.append(f"{path.relative_to(SDK_DIR)}:{lineno}")
    check("0 CJK characters under sdk/", not bad, f"{len(files)} files scanned; hits={bad[:5]}")


def test_examples_importable() -> None:
    print("[7] Examples compile", flush=True)
    for rel in ("python/examples/validate_and_datev.py", "python/facturflow/client.py",
                "python/facturflow/cli.py", "python/facturflow/validator.py",
                "python/facturflow/local_server.py"):
        proc = run([sys.executable, "-m", "py_compile", str(SDK_DIR / rel)], {}, REPO_ROOT)
        check(f"compile {rel}", proc.returncode == 0, proc.stderr.strip()[-200:])
    proc = run(["node", "--check", str(NODE_DIR / "example.mjs")], {}, NODE_DIR)
    check("node --check example.mjs", proc.returncode == 0, proc.stderr.strip()[-200:])
    proc = run(["node", "-e", "import('./index.mjs').then(m=>console.log(typeof m.FacturFlowClient))"],
               {}, NODE_DIR)
    check("node ESM import index.mjs", "function" in proc.stdout, proc.stderr.strip()[-200:])


def main() -> int:
    print("FacturFlow SDK verification", flush=True)
    print(f"SDK dir: {SDK_DIR}", flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="ff-sdk-verify-", dir=str(SDK_DIR.parent)))
    handle = None
    try:
        print("[1] Starting src.server:app via uvicorn (ephemeral port)", flush=True)
        handle = start_server(tmp)
        check("uvicorn live", True, handle["url"])
        test_python_sdk(handle["url"], tmp)
        test_cli(handle["url"], tmp)
        test_node(handle["url"], tmp)
        test_workflow()
        test_examples_importable()
        test_no_cjk()
    finally:
        if handle is not None:
            stop_server(handle)
            check("uvicorn clean shutdown", not handle["thread"].is_alive())
        for leftover in tmp.glob("*"):
            try:
                leftover.unlink()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass

    failed = [r for r in RESULTS if not r["ok"]]
    print(f"\nChecks: {len(RESULTS) - len(failed)} passed, {len(failed)} failed", flush=True)
    for item in failed:
        print(f"  FAILED: {item['name']} {item['detail']}", flush=True)
    if failed:
        print("SDK_VERIFY: FAIL", flush=True)
        return 1
    print("SDK_VERIFY: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

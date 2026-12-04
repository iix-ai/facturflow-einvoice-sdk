"""FacturFlow MCP server: Model Context Protocol over stdio (JSON-RPC 2.0).

Zero dependencies (Python 3.9+ standard library) on top of ``facturflow.FacturFlowClient``.
Messages are newline-delimited JSON on stdin/stdout; every diagnostic goes to stderr only.

Wire it into Claude Desktop / Cursor / Windsurf::

    {
      "mcpServers": {
        "facturflow": {
          "command": "facturflow-mcp",
          "args": ["--rapidapi-key", "YOUR_RAPIDAPI_KEY"]
        }
      }
    }

Tools exposed: validate, extract DATEV, batch extract (merged EXTF CSV + 5-sheet XLSX),
generate (PDF/A-3, CII, UBL, XLSX, DATEV, CSV) and sample invoices for DE / FR.
Resources exposed: ``facturflow://guides/eu-mandates-2026-2027`` and
``facturflow://pricing/rapidapi``.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import traceback
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .client import (
    BATCH_EXTENSIONS,
    DEFAULT_BASE_URL,
    DEFAULT_RAPIDAPI_HOST,
    FORMATS,
    MAX_BATCH_UPLOAD_BYTES,
    MAX_UPLOAD_BYTES,
    FacturFlowClient,
    FacturFlowError,
)

__all__ = ["main", "serve", "handle_message", "SERVER_NAME", "SERVER_VERSION", "PROTOCOL_VERSION"]

SERVER_NAME = "facturflow-einvoice"
SERVER_VERSION = "1.2.0"
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26")
MAX_INLINE_BASE64_CHARS = 2000
DEFAULT_TIMEOUT = 120.0
MAX_TOOL_FILE_BYTES = MAX_UPLOAD_BYTES
MAX_BATCH_TOOL_BYTES = MAX_BATCH_UPLOAD_BYTES
UNBOX_GUIDE_URI = "facturflow://guides/eu-mandates-2026-2027"
PRICING_URI = "facturflow://pricing/rapidapi"
RAPIDAPI_URL = "https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api"
RAPIDAPI_PRICING_URL = RAPIDAPI_URL + "/pricing"
SITE_URL = "https://einvoice.ii-x.com"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

EXTENSIONS = {
    "pdfa3": ".pdf",
    "cii_xml": ".xml",
    "ubl_xml": ".xml",
    "xlsx": ".xlsx",
    "datev_csv": ".csv",
    "csv": ".csv",
}
CONTENT_TYPES = {
    "pdfa3": "application/pdf",
    "cii_xml": "application/xml",
    "ubl_xml": "application/xml",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "datev_csv": "text/csv",
    "csv": "text/csv",
}


# --------------------------------------------------------------------------- log
def _log(message: str) -> None:
    """Write a diagnostic line to stderr (never stdout: that channel is the protocol)."""
    try:
        sys.stderr.write("[facturflow-mcp] " + str(message) + "\n")
        sys.stderr.flush()
    except Exception:  # pragma: no cover - stderr closed
        pass


# ----------------------------------------------------------------------- helpers
class ToolInputError(Exception):
    """Raised for bad tool arguments; reported back as an MCP tool error."""


def _read_payload(args: Dict[str, Any], field: str = "file_path", timeout: Optional[float] = None) -> Tuple[bytes, str]:
    """Return ``(bytes, filename)`` from inline ``xml`` or a path in ``field``."""
    xml = args.get("xml")
    path = args.get(field)
    if isinstance(xml, str) and xml.strip():
        return xml.encode("utf-8"), "invoice.xml"
    if isinstance(path, str) and path.strip():
        p = Path(path).expanduser()
        if not p.is_file():
            raise ToolInputError(f"File not found: {p}")
        try:
            data = p.read_bytes()
        except OSError as exc:
            raise ToolInputError(f"Cannot read {p}: {exc}") from None
        if not data:
            raise ToolInputError(f"Empty document: {p}")
        if len(data) > (MAX_BATCH_TOOL_BYTES if timeout else MAX_TOOL_FILE_BYTES):
            raise ToolInputError(f"{p.name} is {len(data)} bytes; the upload limit is {MAX_TOOL_FILE_BYTES} bytes")
        return data, p.name
    raise ToolInputError(f"Provide either 'xml' (inline string) or '{field}' (path to a .xml / .pdf file)")


def _bytes_to_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _truncate(text: str, limit: int = 4000) -> Tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _write_bytes(path_value: str, data: bytes) -> str:
    out = Path(path_value).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return str(out.resolve())


def _write_text(path_value: str, text: str, encoding: str = "utf-8") -> str:
    out = Path(path_value).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    # newline="" must be given to write_text only via open; Path.write_text lacks it pre-3.10,
    # so use open() to keep CRLF untouched (DATEV importers are picky).
    with out.open("w", encoding=encoding, newline="") as handle:
        handle.write(text)
    return str(out.resolve())


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _tool_result(payload: Dict[str, Any], text: Optional[str] = None) -> Dict[str, Any]:
    body = text if text is not None else _json_dumps(payload)
    result: Dict[str, Any] = {"content": [{"type": "text", "text": body}]}
    if isinstance(payload, dict):
        result["structuredContent"] = payload
    return result


def _tool_error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _make_client(opts: Dict[str, Any]) -> FacturFlowClient:
    try:
        return FacturFlowClient(
            api_key=opts.get("api_key"),
            base_url=opts.get("base_url"),
            rapidapi_key=opts.get("rapidapi_key"),
            rapidapi_host=opts.get("rapidapi_host") or DEFAULT_RAPIDAPI_HOST,
            timeout=opts.get("timeout") or DEFAULT_TIMEOUT,
            proxy=opts.get("proxy"),
            user_agent=f"facturflow-mcp/{SERVER_VERSION} (facturflow-python/{SERVER_VERSION})",
        )
    except ValueError as exc:
        raise FacturFlowError(0, str(exc)) from None


# -------------------------------------------------------------------- schemas
_SOURCE_PROPS = {
    "xml": {
        "type": "string",
        "description": "Full invoice XML as text (CII / ZUGFeRD 2.3 / Factur-X / UBL 2.1 / XRechnung 3.0). "
        "Mutually exclusive with file_path.",
    },
    "file_path": {
        "type": "string",
        "description": "Absolute or relative path to an .xml invoice or a hybrid PDF/A-3 (ZUGFeRD / Factur-X) "
        "file on the machine running the MCP server.",
    },
}


def _source_schema(required: bool = False) -> Dict[str, Any]:
    schema: Dict[str, Any] = {
        "type": "object",
        "properties": dict(_SOURCE_PROPS),
        "additionalProperties": False,
    }
    if required:
        schema["anyOf"] = [{"required": ["xml"]}, {"required": ["file_path"]}]
    return schema


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "facturflow_validate_invoice",
        "title": "Validate EN 16931 e-invoice",
        "description": (
            "Validate a European e-invoice against EN 16931 (23 rules). Accepts CII XML "
            "(ZUGFeRD 2.3 / Factur-X), UBL 2.1 (XRechnung 3.0) or a hybrid PDF/A-3 file. "
            "Returns valid (bool), rules_checked, rules_passed, errors[] and warnings[]. "
            "Use it before sending an invoice to a customer or archiving it in DATEV."
        ),
        "inputSchema": _source_schema(required=True),
        "annotations": {"title": "Validate EN 16931 e-invoice", "readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "facturflow_extract_datev",
        "title": "Extract JSON + DATEV EXTF CSV",
        "description": (
            "Parse one invoice (XML or hybrid PDF/A-3) into structured JSON (parsed_invoice), a generic "
            "accounting CSV and a German DATEV Buchungsstapel CSV (EXTF format 700, SKR03 booking rows). "
            "Pass save_datev_path to write the DATEV file with a UTF-8 BOM (default DATEV import encoding). "
            "Inline CSV is truncated in the reply; always save large exports to disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": dict(
                _SOURCE_PROPS,
                save_datev_path={
                    "type": "string",
                    "description": "Optional path; the DATEV EXTF CSV is written there as UTF-8 with BOM.",
                },
            ),
            "anyOf": [{"required": ["xml"]}, {"required": ["file_path"]}],
            "additionalProperties": False,
        },
        "annotations": {"title": "Extract JSON + DATEV EXTF CSV", "readOnlyHint": False, "openWorldHint": True},
    },
    {
        "name": "facturflow_batch_extract",
        "title": "Batch convert invoices to DATEV + Excel",
        "description": (
            "Convert up to 50 invoices in one call: POST /api/v1/batch/extract. Provide local file_paths "
            "(.xml / .pdf / .zip) and/or inline documents ({filename, xml} or {filename, pdf_base64}) "
            "and/or a zip_path. Returns per-invoice summaries, totals_by_currency, a merged DATEV EXTF CSV "
            "preview and, when include_excel is true, a merged 5-sheet Excel workbook. Pass save_datev_path / "
            "save_excel_path to write merged files to disk; big base64 payloads are never echoed into context."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Local paths of .xml, .pdf or .zip invoices to upload (20 MB combined).",
                },
                "zip_path": {
                    "type": "string",
                    "description": "Path to one .zip archive containing many invoices (alternative to file_paths).",
                },
                "documents": {
                    "type": "array",
                    "description": "Inline documents: each item has filename plus xml (string) or pdf_base64.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "filename": {"type": "string"},
                            "xml": {"type": "string"},
                            "pdf_base64": {"type": "string"},
                        },
                        "required": ["filename"],
                        "additionalProperties": False,
                    },
                },
                "include_excel": {
                    "type": "boolean",
                    "default": True,
                    "description": "Generate the merged 5-sheet .xlsx workbook (default true).",
                },
                "only_valid_in_exports": {
                    "type": "boolean",
                    "default": True,
                    "description": "Export only invoices that passed EN 16931 validation (default true).",
                },
                "save_datev_path": {
                    "type": "string",
                    "description": "Optional path for the merged DATEV EXTF CSV (written as utf-8-sig).",
                },
                "save_excel_path": {
                    "type": "string",
                    "description": "Optional path for the merged .xlsx workbook with 5 sheets.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "Batch convert invoices to DATEV + Excel", "readOnlyHint": False, "openWorldHint": True},
    },
    {
        "name": "facturflow_generate_einvoice",
        "title": "Generate PDF/A-3, XML, XLSX or DATEV",
        "description": (
            "Generate an artifact from invoice JSON: pdfa3 (hybrid ZUGFeRD/Factur-X PDF/A-3 with embedded "
            "factur-x.xml), cii_xml, ubl_xml (XRechnung 3.0), xlsx, datev_csv or csv. Pass output_path to write "
            "the binary to disk. Without output_path, text formats are returned inline and binary formats as a "
            "short metadata summary (large base64 is never dumped into the conversation)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "invoice": {
                    "type": "object",
                    "description": "Invoice JSON (same shape as facturflow_get_sample().invoice): invoice_number, "
                    "issue_date, due_date, seller{name,vat_id,address{...}}, buyer{...}, currency, lines[] "
                    "with quantity, unit_price, vat_rate and item{name}.",
                    "additionalProperties": True,
                },
                "format": {
                    "type": "string",
                    "enum": list(FORMATS),
                    "default": "pdfa3",
                    "description": "Output artifact type.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Optional file path; the generated bytes are written there.",
                },
            },
            "required": ["invoice"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Generate PDF/A-3, XML, XLSX or DATEV", "readOnlyHint": False, "openWorldHint": True},
    },
    {
        "name": "facturflow_get_sample",
        "title": "Sample ZUGFeRD / Factur-X invoice",
        "description": (
            "Return a realistic sample invoice for Germany (de, ZUGFeRD 2.3 / CII, 19% VAT) or France "
            "(fr, Factur-X, 20% VAT) as JSON plus ready-to-validate cii_xml and ubl_xml. Copy the invoice "
            "object, edit it, and feed it to facturflow_generate_einvoice."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "country": {
                    "type": "string",
                    "enum": ["de", "fr"],
                    "default": "de",
                    "description": "de = German ZUGFeRD 2.3 sample, fr = French Factur-X sample.",
                }
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "Sample ZUGFeRD / Factur-X invoice", "readOnlyHint": True, "openWorldHint": True},
    },
]


# --------------------------------------------------------------------- resources
UNBOX_GUIDE_TEXT = """# EU e-invoicing mandates 2026-2027 (EN 16931)

Not tax advice. This page is an engineering summary for developers; it is not legal,
tax or accounting advice. Verify every cutoff date, threshold and content standard with
your tax adviser, your ERP provider and the competent authority (BMF, DGFiP) before go-live.

## Germany (Wachstumschancengesetz, section 14 UStG)
- Since 2025-01-01 every German B2B invoice must be an EN 16931 e-invoice for the
  domestic recipient (PDF-only "sonstige Rechnung" is no longer sufficient for B2B Germany).
- Receiving was mandatory from 2025-01-01. Issuing is phased by turnover:
  - From 2027-01-01: businesses with more than EUR 800,000 annual turnover (total
    turnover per section 19 UStG basis) must send structured e-invoices.
  - From 2028-01-01: all remaining businesses (EUR 800,000 or less) follow.
- Practical formats: XRechnung 3.0 (UBL 2.1 or CII) for public sector and B2G,
  ZUGFeRD 2.3 / Factur-X (hybrid PDF/A-3, profile EN 16931 = Comfort) for B2B.
- DATEV import: accountants expect the DATEV Buchungsstapel EXTF format 700 CSV
  (SKR03/SKR04 accounts), not the PDF.

## France (Factur-X / Facture electronique)
- Sept 2026: every company must be able to RECEIVE e-invoices; large companies and
  mid-sized companies (grandes entreprises, ETI) must ISSUE them.
- Sept 2027: small and medium companies (PME/TPE) must issue e-invoices too.
- Network: e-invoicing moves through accredited platforms (PA / PDP) connected to the
  PPF directory. Invoices carry a lifecycle status (deposit, rejection, payment).
- Format: Factur-X (CII EN 16931 with a human-readable PDF) is the recommended hybrid
  format; UBL is also accepted for cross-border exchange.

## What this MCP server gives you
1. facturflow_validate_invoice -> 23 EN 16931 rules, errors and warnings before sending.
2. facturflow_extract_datev -> parsed JSON plus a DATEV EXTF 700 CSV for German bookkeeping.
3. facturflow_batch_extract -> month-end close: many files to merged DATEV CSV + 5-sheet Excel.
4. facturflow_generate_einvoice -> hybrid PDF/A-3, CII XML, UBL XML (XRechnung 3.0), XLSX, DATEV CSV.
5. facturflow_get_sample -> realistic ZUGFeRD 2.3 (DE) and Factur-X (FR) starting points.

## Honest disclosure
These rules are a technical checklist. Compliance with local law, VAT treatment,
XRechnung CIUS profiles, Peppol BIS 3.0 best practices and archiving obligations
remains your responsibility. Dates and turnover thresholds can change.

Docs: https://einvoice.ii-x.com/docs
"""

PRICING_TEXT = """# FacturFlow RapidAPI pricing

Marketplace: https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api
Pricing page: https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing

| Plan | Price | Monthly quota | Batch size |
| --- | --- | --- | --- |
| Basic | $0 / mo | 25 requests | 3 invoices per batch |
| Pro | $29 / mo | 1,000 requests | 50 invoices per batch |
| Ultra | $99 / mo | 5,000 requests | 50 invoices per batch |
| Mega | $299 / mo | 25,000 requests | 50 invoices per batch |

Notes:
- Every MCP tool call that reaches the API (validate, extract, batch, generate, sample) counts as
  one request; get_sample caches nothing, so reuse the returned JSON when you can.
- batch_extract sends the whole batch as ONE request, so a 50-invoice month-end run costs one call.
- The direct API (https://einvoice.ii-x.com) uses X-API-Key instead of RapidAPI keys.
- Quotas reset monthly; prices are managed on RapidAPI and can change there first.
"""

RESOURCES: List[Dict[str, Any]] = [
    {
        "uri": UNBOX_GUIDE_URI,
        "name": "EU e-invoicing mandates 2026-2027",
        "title": "EU e-invoicing mandates 2026-2027 (EN 16931)",
        "description": "Germany 2027 (> EUR 800k) B2B mandate, France Sept 2026 / Sept 2027 Factur-X roadmap, "
        "DATEV EXTF 700 import notes and an honest non-tax-advice disclosure.",
        "mimeType": "text/markdown",
    },
    {
        "uri": PRICING_URI,
        "name": "RapidAPI pricing",
        "title": "FacturFlow RapidAPI pricing",
        "description": "Basic $0 (25 req/mo), Pro $29 (1,000 req/mo, 50/batch), Ultra $99 (5,000 req/mo), "
        "Mega $299 (25,000 req/mo) and the RapidAPI pricing link.",
        "mimeType": "text/markdown",
    },
]

RESOURCE_TEXTS = {UNBOX_GUIDE_URI: UNBOX_GUIDE_TEXT, PRICING_URI: PRICING_TEXT}


# ------------------------------------------------------------------------ tools
def _tool_validate(args: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    data, name = _read_payload(args)
    client = _make_client(opts)
    if name.lower().endswith(".pdf") or not data.lstrip(b"\xef\xbb\xbf \t\r\n")[:5].lower().startswith(
        (b"<?xml", b"<rsm", b"<inv")
    ):
        report = client._send_document("/api/v1/validate", data, name)
    else:
        report = client.validate_xml(data.decode("utf-8"))
    payload = dict(report)
    payload["source"] = name
    summary = (
        f"{'VALID' if report.get('valid') else 'INVALID'} ({name}): "
        f"{report.get('rules_passed', '?')}/{report.get('rules_checked', '?')} rules, "
        f"{len(report.get('errors') or [])} errors, {len(report.get('warnings') or [])} warnings"
    )
    return _tool_result(payload, json.dumps(payload, ensure_ascii=False, indent=2))


def _tool_extract_datev(args: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    data, name = _read_payload(args)
    client = _make_client(opts)
    result = client._send_document("/api/v1/extract", data, name)
    datev = result.get("datev_csv") or ""
    saved = None
    target = args.get("save_datev_path")
    if isinstance(target, str) and target.strip():
        saved = _write_text(target, datev, "utf-8-sig")
    parsed = result.get("parsed_invoice")
    invoice = parsed.get("invoice") if isinstance(parsed, dict) else None
    if invoice is None and isinstance(parsed, dict):
        invoice = parsed
    preview, truncated = _truncate(datev, 4000)
    inv_totals = (invoice or {}).get("totals") if isinstance((invoice or {}).get("totals"), dict) else {}
    payload: Dict[str, Any] = {
        "source": name,
        "parsed_invoice": invoice,
        "totals": {
            "line_total": inv_totals.get("line_total") or (invoice or {}).get("line_total"),
            "tax_basis_total": inv_totals.get("tax_basis_total") or inv_totals.get("tax_basis") or (invoice or {}).get("tax_basis_total"),
            "tax_total": inv_totals.get("tax_total") or (invoice or {}).get("tax_total"),
            "grand_total": inv_totals.get("grand_total") or inv_totals.get("tax_inclusive_total") or (invoice or {}).get("grand_total"),
            "currency": (invoice or {}).get("currency") or inv_totals.get("currency"),
        },
        "datev_format": datev[:11] or None,
        "datev_lines": datev.count("\n") + (1 if datev and not datev.endswith("\n") else 0),
        "datev_preview": preview,
        "datev_truncated": truncated,
        "datev_saved_path": saved,
        "accounting_csv_lines": len((result.get("accounting_csv") or "").splitlines()),
    }
    return _tool_result(payload)


def _load_batch_inputs(args: Dict[str, Any]) -> Tuple[List[Tuple[str, bytes]], Dict[str, Any], List[str]]:
    files: List[Tuple[str, bytes]] = []
    documents: List[Dict[str, Any]] = []
    notes: List[str] = []

    paths: List[str] = []
    for value in (args.get("file_paths") or []):
        if isinstance(value, str) and value.strip():
            paths.append(value.strip())
    zip_path = args.get("zip_path")
    if isinstance(zip_path, str) and zip_path.strip():
        paths.append(zip_path.strip())

    for raw in paths:
        p = Path(raw).expanduser()
        if not p.is_file():
            raise ToolInputError(f"File not found: {p}")
        if p.suffix.lower() not in BATCH_EXTENSIONS:
            raise ToolInputError(f"Unsupported batch file {p.name!r}; use .xml, .pdf or .zip")
        data = p.read_bytes()
        if not data:
            raise ToolInputError(f"Empty document: {p}")
        files.append((p.name, data))

    for idx, doc in enumerate(args.get("documents") or []):
        if not isinstance(doc, dict):
            raise ToolInputError(f"documents[{idx}] must be an object")
        name = str(doc.get("filename") or f"document-{idx + 1}")
        if isinstance(doc.get("xml"), str) and doc["xml"].strip():
            data = doc["xml"].encode("utf-8")
        elif isinstance(doc.get("pdf_base64"), str) and doc["pdf_base64"].strip():
            data = FacturFlowClient.decode_base64(doc["pdf_base64"].strip())
        else:
            raise ToolInputError(f"documents[{idx}] needs an 'xml' or 'pdf_base64' string")
        if not name.lower().endswith(BATCH_EXTENSIONS):
            name += ".xml" if isinstance(doc.get("xml"), str) else ".pdf"
        documents.append({"filename": name, "xml" if name.endswith(".xml") else "pdf_base64": None})
        if name.endswith(".xml"):
            documents[-1]["xml"] = data.decode("utf-8")
            documents[-1].pop("pdf_base64", None)
        else:
            documents[-1].pop("xml", None)
            documents[-1]["pdf_base64"] = _bytes_to_base64(data)

    total = sum(len(b) for _, b in files) + sum(
        len(str(d.get("xml", "")).encode("utf-8")) + (len(d["pdf_base64"]) * 3 // 4 if d.get("pdf_base64") else 0)
        for d in documents
    )
    if total > MAX_BATCH_UPLOAD_BYTES:
        raise ToolInputError(
            f"Batch payload of {total} bytes exceeds the 20 MB limit; split into smaller batches"
        )
    if not files and not documents:
        raise ToolInputError("Provide file_paths, zip_path or documents (at least one invoice)")
    return files, {"documents": documents} if documents else {}, notes


def _tool_batch_extract(args: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    files, json_payload, _ = _load_batch_inputs(args)
    client = _make_client(opts)
    include_excel = bool(args.get("include_excel", True))
    only_valid = bool(args.get("only_valid_in_exports", True))

    if json_payload:
        docs = list(json_payload["documents"])
        if files:
            for name, data in files:
                if name.lower().endswith(".xml"):
                    docs.append({"filename": name, "xml": data.decode("utf-8", "replace")})
                elif name.lower().endswith(".pdf"):
                    docs.append({"filename": name, "pdf_base64": _bytes_to_base64(data)})
                else:
                    # ZIP cannot be inlined together with documents: send it separately first.
                    docs.append({"filename": name, "xml": ""})
    else:
        docs = []

    if files and all(name.lower().endswith(".zip") for name, _ in files) and len(files) == 1 and not docs:
        batch = client.batch_extract_zip(files[0][0] if False else _single_zip_path(args),  # pragma: no cover
                                         include_excel=include_excel, only_valid_in_exports=only_valid)
    elif docs:
        clean = [d for d in docs if d.get("xml") or d.get("pdf_base64")]
        if len(clean) != len(docs):
            raise ToolInputError("ZIP archives inside file_paths cannot be mixed with inline documents; "
                                 "send zips alone or unpack them")
        batch = client.batch_extract_documents(clean, include_excel=include_excel,
                                               only_valid_in_exports=only_valid)
    else:
        batch = client.batch_extract_files([], include_excel=include_excel,
                                           only_valid_in_exports=only_valid) if False else \
            _batch_from_files(client, args, include_excel, only_valid)

    merged_datev = batch.get("merged_datev_csv") or ""
    merged_excel_b64 = batch.get("merged_excel_base64") or ""
    excel_bytes = FacturFlowClient.decode_base64(merged_excel_b64) if merged_excel_b64 else b""
    datev_saved = excel_saved = None
    if isinstance(args.get("save_datev_path"), str) and args["save_datev_path"].strip():
        datev_saved = _write_text(args["save_datev_path"], merged_datev, "utf-8-sig")
    if isinstance(args.get("save_excel_path"), str) and args["save_excel_path"].strip():
        if excel_bytes:
            excel_saved = _write_bytes(args["save_excel_path"], excel_bytes)
        else:
            raise ToolInputError("The server did not return a merged workbook (include_excel=false?)")

    items = batch.get("items") or []
    summaries = []
    for item in items[:50]:
        if not isinstance(item, dict):
            continue
        inv = item.get("invoice") if isinstance(item.get("invoice"), dict) else {}
        summaries.append(
            {
                "filename": item.get("filename"),
                "valid": item.get("valid"),
                "exported": item.get("exported"),
                "invoice_number": inv.get("invoice_number") or item.get("invoice_number"),
                "grand_total": item.get("gross_total") or inv.get("grand_total"),
                "currency": item.get("currency") or inv.get("currency"),
                "error_count": len(item.get("errors") or []),
            }
        )
    preview, truncated = _truncate(merged_datev, 3000)
    payload: Dict[str, Any] = {
        "batch_id": batch.get("batch_id"),
        "total_files": batch.get("total_files"),
        "valid_count": batch.get("valid_count"),
        "invalid_count": batch.get("invalid_count"),
        "exported_count": batch.get("exported_count"),
        "totals_by_currency": batch.get("totals_by_currency"),
        "skipped_files": batch.get("skipped_files"),
        "items": summaries,
        "merged_datev_header": merged_datev[:11] or None,
        "merged_datev_preview": preview,
        "merged_datev_truncated": truncated,
        "merged_datev_saved_path": datev_saved,
        "merged_excel_filename": batch.get("merged_excel_filename"),
        "merged_excel_size_bytes": len(excel_bytes),
        "merged_excel_saved_path": excel_saved,
        "merged_excel_inline": (
            merged_excel_b64 if 0 < len(merged_excel_b64) <= MAX_INLINE_BASE64_CHARS else None
        ),
    }
    if len(merged_excel_b64) > MAX_INLINE_BASE64_CHARS:
        payload["merged_excel_hint"] = (
            f"Workbook base64 omitted ({len(merged_excel_b64)} chars, {len(excel_bytes)} bytes). "
            "Pass save_excel_path to write it to disk, or call facturflow_generate_einvoice with format 'xlsx'."
        )
    if batch.get("upgrade_hint"):
        payload["upgrade_hint"] = batch["upgrade_hint"]
    return _tool_result(payload)


def _single_zip_path(args: Dict[str, Any]) -> Path:
    """Resolve the lone ZIP path (helper used by the zip shortcut)."""
    candidates = [p for p in (args.get("file_paths") or []) if isinstance(p, str)]
    if isinstance(args.get("zip_path"), str):
        candidates.append(args["zip_path"])
    return Path(candidates[0]).expanduser()


def _batch_from_files(client: FacturFlowClient, args: Dict[str, Any], include_excel: bool,
                      only_valid: bool) -> Dict[str, Any]:
    paths = [p for p in (args.get("file_paths") or []) if isinstance(p, str)]
    if isinstance(args.get("zip_path"), str) and args["zip_path"].strip():
        paths.append(args["zip_path"])
    return client.batch_extract_files(paths, include_excel=include_excel, only_valid_in_exports=only_valid)


def _tool_generate(args: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    invoice = args.get("invoice")
    if not isinstance(invoice, dict) or not invoice:
        raise ToolInputError("'invoice' must be a non-empty JSON object (see facturflow_get_sample)")
    fmt = str(args.get("format") or "pdfa3").strip().lower()
    if fmt not in FORMATS:
        raise ToolInputError(f"Unsupported format {fmt!r}; use one of {', '.join(FORMATS)}")
    client = _make_client(opts)
    data = client.generate(invoice, fmt=fmt)
    if not isinstance(data, (bytes, bytearray)):
        data = json.dumps(data).encode("utf-8")
    data = bytes(data)

    output = args.get("output_path")
    saved = None
    if isinstance(output, str) and output.strip():
        saved = _write_bytes(output, data)

    payload: Dict[str, Any] = {
        "format": fmt,
        "content_type": CONTENT_TYPES.get(fmt, "application/octet-stream"),
        "size_bytes": len(data),
        "filename": Path(saved).name if saved else f"invoice{EXTENSIONS.get(fmt, '.bin')}",
        "saved_path": saved,
    }
    text_formats = ("cii_xml", "ubl_xml", "datev_csv", "csv")
    if fmt in text_formats:
        text = data.decode("utf-8-sig", "replace")
        preview, truncated = _truncate(text, 6000)
        if fmt in ("datev_csv", "csv"):
            payload["datev_header"] = text[:11] if fmt == "datev_csv" else None
        payload["content"] = preview if not saved else None
        payload["content_preview"] = preview
        payload["content_truncated"] = truncated
        body: Optional[str] = None
        if not saved:
            body = text if not truncated else preview + "\n... (truncated; pass output_path to save the full file)"
        return _tool_result(payload, body)

    if fmt == "xlsx":
        sheets = _xlsx_sheet_names(data)
        payload["sheet_count"] = len(sheets)
        payload["sheets"] = sheets
    if len(data) <= MAX_INLINE_BASE64_CHARS:
        payload["data_base64"] = _bytes_to_base64(data)
    else:
        payload["base64_omitted"] = True
        payload["hint"] = (
            f"Binary artifact is {len(data)} bytes; base64 would exceed {MAX_INLINE_BASE64_CHARS} chars. "
            + (f"Saved to {saved}." if saved else "Pass output_path to write it to disk.")
        )
    return _tool_result(payload)


def _xlsx_sheet_names(data: bytes) -> List[str]:
    """Read the sheet names of an .xlsx (or of a ZIP containing one) without any dependency."""
    try:
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as outer:
                names = outer.namelist()
                if "xl/workbook.xml" in names:
                    return _parse_workbook(outer.read("xl/workbook.xml"))
                for candidate in names:
                    if candidate.lower().endswith(".xlsx"):
                        with zipfile.ZipFile(io.BytesIO(outer.read(candidate))) as inner:
                            return _parse_workbook(inner.read("xl/workbook.xml"))
    except (zipfile.BadZipFile, KeyError, OSError):
        return []
    return []


def _parse_workbook(workbook_xml: bytes) -> List[str]:
    import re

    text = workbook_xml.decode("utf-8", "replace")
    return [m.group(1) for m in re.finditer(r'<sheet[^>]*name="([^"]+)"', text)]


def _tool_get_sample(args: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    country = str(args.get("country") or "de").strip().lower()
    if country not in ("de", "fr"):
        raise ToolInputError("country must be 'de' (ZUGFeRD 2.3) or 'fr' (Factur-X)")
    client = _make_client(opts)
    sample = client.get_sample(country)
    payload = {
        "country": country,
        "profile": sample.get("profile") or ("ZUGFeRD 2.3 / Factur-X EN 16931" if country == "fr" else
                                             "ZUGFeRD 2.3 EN 16931 (Comfort)"),
        "format": sample.get("format") or "CII",
        "invoice": sample.get("invoice"),
        "cii_xml": sample.get("cii_xml"),
        "ubl_xml": sample.get("ubl_xml"),
        "next_step": "Edit 'invoice' and call facturflow_generate_einvoice, or validate 'cii_xml' with "
        "facturflow_validate_invoice.",
    }
    return _tool_result(payload)


TOOL_HANDLERS: Dict[str, Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]] = {
    "facturflow_validate_invoice": _tool_validate,
    "facturflow_extract_datev": _tool_extract_datev,
    "facturflow_batch_extract": _tool_batch_extract,
    "facturflow_generate_einvoice": _tool_generate,
    "facturflow_get_sample": _tool_get_sample,
}


# ------------------------------------------------------------------ JSON-RPC
def _rpc_error(err_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": err_id, "error": error}


def _result(msg_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _handle_initialize(params: Dict[str, Any]) -> Dict[str, Any]:
    requested = params.get("protocolVersion") if isinstance(params, dict) else None
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {}, "resources": {}},
        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "instructions": (
            "FacturFlow validates, generates and batch-converts European EN 16931 e-invoices "
            "(ZUGFeRD 2.3 / Factur-X / XRechnung 3.0) into German DATEV EXTF CSV (format 700) and a "
            "5-sheet Excel workbook. Start with facturflow_get_sample, then validate, extract or batch. "
            "Pass save_*_path / output_path to write large exports to disk instead of the chat."
        ),
    }


def _call_tool(params: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    name = params.get("name") if isinstance(params, dict) else None
    arguments = params.get("arguments") if isinstance(params, dict) else None
    if not isinstance(name, str) or not name:
        return _tool_error("tools/call requires a 'name' string")
    arguments = arguments if isinstance(arguments, dict) else {}
    handler = TOOL_HANDLERS.get(name)
    if handler is None:
        known = ", ".join(TOOL_HANDLERS)
        return _tool_error(f"Unknown tool {name!r}. Available tools: {known}")
    try:
        return handler(arguments, opts)
    except ToolInputError as exc:
        return _tool_error(f"Invalid arguments for {name}: {exc}")
    except FacturFlowError as exc:
        hint = ""
        if exc.status_code == 401:
            hint = " Check RAPIDAPI_KEY / FACTURFLOW_API_KEY."
        elif exc.status_code == 429:
            hint = f" Quota exhausted: see {RAPIDAPI_PRICING_URL}."
        return _tool_error(f"{name} failed with HTTP {exc.status_code}: {exc.detail}.{hint}".strip())
    except (ValueError, TypeError, KeyError) as exc:
        return _tool_error(f"{name} rejected its arguments: {exc}")
    except Exception as exc:  # noqa: BLE001 - never crash the loop
        _log(f"tool {name} crashed: {exc}\n{traceback.format_exc()}")
        return _tool_error(f"{name} failed unexpectedly: {exc}")


def _read_resource(params: Dict[str, Any]) -> Dict[str, Any]:
    uri = params.get("uri") if isinstance(params, dict) else None
    text = RESOURCE_TEXTS.get(uri) if isinstance(uri, str) else None
    if text is None:
        raise LookupError(f"Unknown resource {uri!r}")
    return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}]}


def handle_message(message: Any, opts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Dispatch one decoded JSON-RPC message; return the response dict or None for notifications."""
    if not isinstance(message, dict):
        return _rpc_error(None, INVALID_REQUEST, "Request must be a JSON object")
    method = message.get("method")
    msg_id = message.get("id")
    is_notification = "id" not in message
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    if not isinstance(method, str):
        if "result" in message or "error" in message:
            return None  # a response from the client; nothing to answer
        return _rpc_error(msg_id, INVALID_REQUEST, "Missing 'method'")

    if is_notification:
        return None

    if method == "initialize":
        return _result(msg_id, _handle_initialize(params))
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        return _result(msg_id, _call_tool(params, opts))
    if method == "resources/list":
        return _result(msg_id, {"resources": RESOURCES})
    if method == "resources/templates/list":
        return _result(msg_id, {"resourceTemplates": []})
    if method == "resources/read":
        try:
            return _result(msg_id, _read_resource(params))
        except LookupError as exc:
            return _rpc_error(msg_id, INVALID_PARAMS, str(exc))
    if method == "prompts/list":
        return _result(msg_id, {"prompts": []})
    if method in ("logging/setLevel", "completion/complete"):
        return _result(msg_id, {})
    return _rpc_error(msg_id, METHOD_NOT_FOUND, f"Method not found: {method}")


def _write_message(stream: Any, message: Dict[str, Any]) -> None:
    stream.write(json.dumps(message, ensure_ascii=False) + "\n")
    stream.flush()


def serve(stdin: Any = None, stdout: Any = None, opts: Optional[Dict[str, Any]] = None) -> int:
    """Run the newline-delimited JSON-RPC loop. Returns 0 on clean EOF."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    opts = dict(opts or {})
    _log(f"ready (server {SERVER_NAME} {SERVER_VERSION}, transport stdio)")
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError as exc:
            _write_message(stdout, _rpc_error(None, PARSE_ERROR, f"Parse error: {exc}"))
            continue
        try:
            response = handle_message(message, opts)
        except Exception as exc:  # noqa: BLE001 - the loop must survive anything
            _log(f"unhandled error: {exc}\n{traceback.format_exc()}")
            msg_id = message.get("id") if isinstance(message, dict) else None
            response = _rpc_error(msg_id, INTERNAL_ERROR, f"Internal error: {exc}")
        if response is not None:
            _write_message(stdout, response)
    return 0


# ------------------------------------------------------------------------- CLI
def build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        prog="facturflow-mcp",
        description="FacturFlow MCP server (stdio JSON-RPC 2.0): validate, generate and batch-convert "
        "European EN 16931 e-invoices to DATEV EXTF CSV + Excel for AI agents.",
    )
    parser.add_argument("--base-url", default=None, help="API base URL (or FACTURFLOW_BASE_URL)")
    parser.add_argument("--api-key", default=None, help="Direct API key (or FACTURFLOW_API_KEY)")
    parser.add_argument("--rapidapi-key", default=None, help="RapidAPI key (or RAPIDAPI_KEY)")
    parser.add_argument("--proxy", default=None, help="HTTP(S) proxy URL (or FACTURFLOW_PROXY)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Per-request timeout seconds")
    parser.add_argument("--version", action="version", version=f"%(prog)s {SERVER_VERSION}")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Console entry point: ``facturflow-mcp``."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    opts = {
        "base_url": args.base_url or os.environ.get("FACTURFLOW_BASE_URL") or None,
        "api_key": args.api_key or os.environ.get("FACTURFLOW_API_KEY") or None,
        "rapidapi_key": args.rapidapi_key or os.environ.get("RAPIDAPI_KEY") or None,
        "proxy": args.proxy or os.environ.get("FACTURFLOW_PROXY") or None,
        "timeout": args.timeout,
    }
    if opts["base_url"] is None and not os.environ.get("FACTURFLOW_BASE_URL"):
        opts["base_url"] = None if opts["rapidapi_key"] else DEFAULT_BASE_URL
    if args.rapidapi_key is None and not os.environ.get("RAPIDAPI_KEY"):
        opts["rapidapi_key"] = None
    try:
        return serve(opts=opts)
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

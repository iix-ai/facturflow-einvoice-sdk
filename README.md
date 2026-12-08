<div align="center">

# FacturFlow SDK v1.2.0

**Zero-dependency Python, Node.js &amp; MCP Server for European e-invoicing.**
Validate ZUGFeRD 2.3, Factur-X, XRechnung 3.0 and any EN 16931 document, generate hybrid PDF/A-3, and batch-extract ZIP archives into a merged German DATEV EXTF CSV + 5-sheet Excel workbook. **New in v1.2.0:** zero-dependency **MCP Server (`facturflow-mcp`)** for Claude Desktop, Cursor, Windsurf, and AI agents! No XSD bundles, no Java, no Gradle, no 400 MB libraries.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.2.0-blueviolet.svg)](#whats-new-in-120)
[![MCP Server](https://img.shields.io/badge/MCP-stdio%20JSON--RPC%202.0-10b981.svg)](#mcp-server-claude-desktop--cursor--ai-agents)
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB.svg)](#python)
[![Node.js](https://img.shields.io/badge/node-18%2B-339933.svg)](#nodejs)
[![Dependencies](https://img.shields.io/badge/runtime%20deps-0-brightgreen.svg)](#why-zero-dependencies)
[![EN 16931](https://img.shields.io/badge/EN%2016931-23%2F23%20rules-0b8.svg)](#what-you-get)

[![Chrome Web Store](https://img.shields.io/badge/Chrome%20Extension-Live-4285F4.svg)](https://chromewebstore.google.com/detail/facturflow-zugferd-xrechn/fpneldeceeibgmdimipfamldbcihanlo)
[![iix-ai/facturflow-einvoice-sdk MCP server](https://glama.ai/mcp/servers/iix-ai/facturflow-einvoice-sdk/badges/score.svg)](https://glama.ai/mcp/servers/iix-ai/facturflow-einvoice-sdk)

[Live Web Playground](https://einvoice.ii-x.com) · [Chrome Extension](https://chromewebstore.google.com/detail/facturflow-zugferd-xrechn/fpneldeceeibgmdimipfamldbcihanlo) · [Direct Checkout ($19 Pass / Card / Alipay)](https://einvoice.ii-x.com/#pricing) · [Partner Program (40% Recurring)](https://einvoice.ii-x.com/partners) · [Interactive Swagger docs](https://einvoice.ii-x.com/docs) · [RapidAPI marketplace](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api)

</div>

---

## Why this SDK exists

German and French B2B e-invoicing (and EU-wide EN 16931) usually means wrestling with `mustangproject`, `koSIT` validator jars, XSD/UBL schema bundles, and a DATEV export nobody documents. FacturFlow wraps that into one JSON API, and this SDK wraps the API into four lines of code.

```python
from facturflow import FacturFlowClient

ff = FacturFlowClient(rapidapi_key="YOUR_RAPIDAPI_KEY")
print(ff.validate_xml(ff.get_sample("de")["cii_xml"])["valid"])   # True, 23/23 rules
```

## What's new in 1.2.0

- **Zero-dependency MCP Server (`facturflow-mcp`)**: Connect Claude Desktop, Cursor, Windsurf, or any MCP client directly to FacturFlow (`facturflow_validate_invoice`, `facturflow_extract_datev`, `facturflow_batch_extract`, `facturflow_generate_einvoice`, `facturflow_get_sample`) plus EU mandate & pricing MCP resources. See [`mcp/README.md`](mcp/README.md).

## MCP Server (Claude Desktop / Cursor / AI Agents)

```json
{
  "mcpServers": {
    "facturflow": {
      "command": "facturflow-mcp",
      "env": {
        "RAPIDAPI_KEY": "YOUR_RAPIDAPI_KEY"
      }
    }
  }
}
```

Ready-to-use configs ship in [`mcp/claude_desktop_config.json`](mcp/claude_desktop_config.json), [`mcp/cursor_mcp.json`](mcp/cursor_mcp.json), and [`mcp/server.json`](mcp/server.json).

### Inspect on Glama

You can preview the FacturFlow MCP server before installing it on the [Glama MCP server listing](https://glama.ai/mcp/servers/iix-ai/facturflow-einvoice-sdk):

- Browse all 5 exposed e-invoicing tools and 2 EU mandate/pricing resources, and check the server quality score.
- Test the server online directly in your browser using [MCP Inspector](https://glama.ai/mcp/inspector).

<a href="https://glama.ai/mcp/servers/iix-ai/facturflow-einvoice-sdk">
  <img width="380" height="200" src="https://glama.ai/mcp/servers/iix-ai/facturflow-einvoice-sdk/badge" alt="FacturFlow E-Invoice MCP server" />
</a>

## What's new in 1.1.0

| Area | Upgrade |
| --- | --- |
| **Endpoint** | New `POST /api/v1/batch/extract` — many invoices per request (`.xml`, `.pdf`, `.zip`), 20 MB total upload |
| **Python** | `batch_extract_files`, `batch_extract_zip`, `batch_extract_documents`, `MAX_BATCH_UPLOAD_BYTES` |
| **Node.js** | `batchExtractFiles`, `batchExtractZip`, `batchExtractDocuments` (native `FormData` + `Blob`), exported `MAX_BATCH_UPLOAD_BYTES` |
| **CLI** | `facturflow batch-extract invoices.zip --datev datev.csv --excel batch.xlsx` |
| **n8n** | New template: Batch ZIP Webhook -> ZIP base64 -> RapidAPI batch -> merged DATEV CSV **and** merged `.xlsx` responses |
| **Version** | User agents now `facturflow-python/1.1.0` and `facturflow-node/1.1.0` |

## Batch ZIP -> Merged DATEV EXTF CSV + Merged Excel

Send one archive (or a list of files, or inline documents) and the server validates, parses and exports every invoice, then merges the results into a single bookkeeping-ready pair of files:

* `merged_datev_csv` — one DATEV Buchungsstapel (EXTF format 700) for the whole batch
* `merged_excel_base64` — one `.xlsx` workbook (`merged_excel_filename`) with one row per exported invoice plus `totals_by_currency`

Response fields: `batch_id`, `version`, `plan`, `batch_limit`, `total_files`, `valid_count`, `invalid_count`, `exported_count`, `skipped_files`, `totals_by_currency`, `items`, `merged_datev_csv`, `merged_accounting_csv`, `merged_excel_filename`, `merged_excel_base64`, `upgrade_hint`.

Request shapes accepted by the server:

| Transport | Body |
| --- | --- |
| Multipart | field `files` (repeatable), `?include_excel=true&only_valid_in_exports=true` |
| JSON | `{"zip_base64": "...", "include_excel": true, "only_valid_in_exports": true}` |
| JSON | `{"documents": [{"filename": "a.xml", "xml": "..."}, {"filename": "b.pdf", "pdf_base64": "..."}], "include_excel": true, "only_valid_in_exports": true}` |

`only_valid_in_exports=false` also exports documents that failed validation (invalid ones are flagged per item). Upload limit for the batch endpoint is **20 MB total**.

### Python

```python
from facturflow import FacturFlowClient

ff = FacturFlowClient(rapidapi_key="YOUR_RAPIDAPI_KEY")

# 1) One ZIP with any number of .xml / .pdf invoices
batch = ff.batch_extract_zip("invoices-2026-05.zip")
print(batch["valid_count"], "/", batch["total_files"], "valid, exported", batch["exported_count"])
print(batch["totals_by_currency"])

open("merged_datev.csv", "w", encoding="utf-8", newline="").write(batch["merged_datev_csv"])
open("merged_batch.xlsx", "wb").write(ff.decode_base64(batch["merged_excel_base64"]))

# 2) Loose files (mixed .xml, .pdf, .zip)
ff.batch_extract_files(["a.xml", "b.pdf", "c.zip"], include_excel=True, only_valid_in_exports=True)

# 3) In-memory documents, no temp files
ff.batch_extract_documents([
    {"filename": "a.xml", "xml": open("a.xml", encoding="utf-8").read()},
    {"filename": "b.pdf", "pdf_base64": my_pdf_base64},
])
```

Client-side guards: unsupported extensions raise `FacturFlowError(0, ...)`, and a combined payload above `MAX_BATCH_UPLOAD_BYTES` (20 MB) raises `FacturFlowError(413, ...)` before anything is uploaded.

### Node.js

```js
import { writeFile } from 'node:fs/promises';
import { FacturFlowClient } from 'facturflow-einvoice';

const ff = new FacturFlowClient({ rapidapiKey: process.env.RAPIDAPI_KEY });

const batch = await ff.batchExtractZip('invoices-2026-05.zip');
console.log(batch.valid_count, '/', batch.total_files, 'valid; exported', batch.exported_count);

await writeFile('merged_datev.csv', batch.merged_datev_csv, 'utf8');
await writeFile('merged_batch.xlsx', Buffer.from(batch.merged_excel_base64, 'base64'));

await ff.batchExtractFiles(['a.xml', 'b.pdf']);
await ff.batchExtractDocuments([{ filename: 'a.xml', xml }], { onlyValidInExports: false });
```

### CLI

```bash
export RAPIDAPI_KEY=YOUR_RAPIDAPI_KEY

facturflow batch-extract invoices-2026-05.zip \
  --datev merged_datev.csv \
  --excel merged_batch.xlsx \
  --accounting merged_accounting.csv

# Summary line only, everything else untouched:
facturflow batch-extract a.xml b.pdf c.zip
# Batch 3f9c...: 3/3 valid, 0 invalid, 3 exported of limit 50
#   Totals: EUR 1425.60
```

Flags: `--datev <path>`, `--excel <path>`, `--accounting <path>`, `--include-invalid` (sets `only_valid_in_exports=False`), `--no-excel` (skip workbook generation server-side), `--json` (raw response).

### n8n

Import [`n8n/facturflow-batch-zip-to-datev-workflow.json`](n8n/facturflow-batch-zip-to-datev-workflow.json) and attach a **Header Auth** credential sending `X-RapidAPI-Key`:

`Batch ZIP Webhook` -> `Prepare ZIP JSON Payload (zip_base64)` -> `Batch Extract & Validate (RapidAPI)` -> `IF exported_count > 0`
-> True: `Build Merged DATEV CSV` -> `Respond Merged DATEV CSV` **and** `Build Merged Excel XLSX` -> `Respond Merged Excel XLSX`
-> False: `Build Error Markdown Report` -> `Respond Error Report`

POST the ZIP as multipart binary field `data` (or JSON `{"zip_base64": "..."}`) and receive `merged_datev.csv` and `merged_batch.xlsx`.

## What you get

| Capability | What the SDK calls | Formats |
| --- | --- | --- |
| **EN 16931 validation** | `POST /api/v1/validate` | CII (ZUGFeRD / Factur-X), UBL 2.1 (XRechnung), hybrid PDF/A-3 |
| **Compliance score + rule report** | same response | `rules_checked`, `rules_passed`, `errors[]`, `warnings[]` |
| **ZUGFeRD 2.3 / Factur-X generation** | `POST /api/v1/generate` | Hybrid PDF/A-3 with embedded `factur-x.xml` |
| **XRechnung 3.0 generation** | `POST /api/v1/generate` | UBL XML (`ubl_xml`) or CII XML (`cii_xml`) |
| **DATEV EXTF extraction** | `POST /api/v1/extract` | DATEV Buchungsstapel CSV, format 700, SKR03 |
| **Accounting exports** | `POST /api/v1/extract` / `generate` | Generic CSV, Excel `.xlsx` |
| **Batch extraction** | `POST /api/v1/batch/extract` | Merged DATEV EXTF CSV + merged `.xlsx` for a whole ZIP |
| **Sample invoices** | `GET /api/v1/samples/{de,fr}` | German ZUGFeRD, French Factur-X |

| Client | Methods |
| --- | --- |
| Python `FacturFlowClient` | `health`, `get_sample`, `validate_xml`, `validate_file`, `generate`, `extract_xml`, `extract_file`, `batch_extract_files`, `batch_extract_zip`, `batch_extract_documents`, `decode_base64` |
| Node.js `FacturFlowClient` | `health`, `getSample`, `validateXml`, `validateFile`, `generate`, `extractXml`, `extractFile`, `batchExtractFiles`, `batchExtractZip`, `batchExtractDocuments` |

## Why zero dependencies

| | Typical e-invoicing stack | FacturFlow SDK |
| --- | --- | --- |
| Runtime deps | 10 to 60 Python packages or an npm tree | **0** |
| Validator engine | Java `mustangproject` / KoSIT jars | Hosted API |
| Schema bundles | XSD/UBL ZIPs you must keep current | Hosted and versioned |
| Install size | Hundreds of MB | A few KB |
| Maintenance | Rule changes, Java upgrades, schema drift | Nothing to maintain |

Python uses only `urllib.request`, `json`, `base64`, `uuid`, `pathlib` and `argparse`. Node.js uses only built-in `fetch`, `FormData`, `Blob` and `fs/promises`. Batch uploads are hand-built multipart bodies (Python) or native `FormData` (Node), so no `requests` and no `form-data` package.

## 10-second quickstart

### cURL

```bash
curl -s https://einvoice.ii-x.com/api/v1/samples/de \
  | python -c "import sys,json; print(json.load(sys.stdin)['cii_xml'])" > invoice.xml

curl -s -X POST https://einvoice.ii-x.com/api/v1/validate \
  -H "Content-Type: application/json" \
  --data-binary "{\"xml\": $(python -c "import json;print(json.dumps(open('invoice.xml').read()))")}"
```

### Python (direct API key or anonymous free tier)

```bash
pip install facturflow-einvoice      # from sdk/python
```

```python
from facturflow import FacturFlowClient, FacturFlowError

ff = FacturFlowClient(api_key="YOUR_API_KEY", base_url="https://einvoice.ii-x.com")

try:
    xml = ff.get_sample("de")["cii_xml"]
    report = ff.validate_xml(xml)
    print(report["valid"], report["rules_passed"], "/", report["rules_checked"])

    pdf = ff.generate(ff.get_sample("de")["invoice"], fmt="pdfa3")   # bytes
    open("invoice.pdf", "wb").write(pdf)

    datev = ff.extract_file("invoice.pdf")["datev_csv"]               # "EXTF;700;21;..."
    open("buchungsstapel.csv", "w", encoding="utf-8").write(datev)
except FacturFlowError as exc:
    print(exc.status_code, exc.detail)
```

### Python via RapidAPI

```python
ff = FacturFlowClient(
    rapidapi_key="YOUR_RAPIDAPI_KEY",
    rapidapi_host="facturflow-zugferd-factur-x-api.p.rapidapi.com",
)
```

### Node.js (18+, ESM)

```js
import { FacturFlowClient } from 'facturflow-einvoice';

const ff = new FacturFlowClient({ rapidapiKey: process.env.RAPIDAPI_KEY });

const { cii_xml } = await ff.getSample('de');
const report = await ff.validateXml(cii_xml);
console.log(report.valid, report.rules_passed, '/', report.rules_checked);

const pdf = await ff.generate((await ff.getSample('de')).invoice, 'pdfa3');
const { datev_csv } = await ff.extractFile('invoice.pdf');
```

### CLI

```bash
facturflow sample de --out invoice.xml
facturflow validate invoice.xml
facturflow extract invoice.pdf --datev buchungsstapel.csv
facturflow generate invoice.json --format pdfa3 --out invoice.pdf
facturflow batch-extract invoices.zip --datev merged_datev.csv --excel merged_batch.xlsx
```

## Pricing (RapidAPI)

Batch extraction, merged DATEV EXTF CSV and merged Excel are designed for accounting teams running month-end close, so they live on the paid tiers.

| Plan | Price | Monthly Quota | Overages / Limit | Get it |
| --- | --- | --- | --- | --- |
| **Basic** | **$0 / mo** | 25 requests | Hard limit (5 req/s) | [Free key](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |
| **Pro** | **[$29 / mo](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing)** | 1,000 requests | $0.05 / extra req (20 req/s) | [Subscribe Pro](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |
| **Ultra** | **[$99 / mo](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing)** | 5,000 requests | $0.03 / extra req (50 req/s) | [Subscribe Ultra](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |
| **Mega** | **$299 / mo** | 25,000 requests | $0.02 / extra req (100 req/s) | [Subscribe](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |

Quotas per plan are listed on the [pricing page](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing). Free web preview allows up to 3 invoices per batch (exceeding it returns HTTP 429 with an upgrade hint); paid RapidAPI/API-key plans unlock up to 50 invoices per batch (exceeding 50 returns HTTP 422). Non-XML/PDF entries inside a ZIP are listed in `skipped_files`. Prepaid plans also remove the anonymous free daily generation limit.

## Privacy: zero storage of your invoices

**What the API does:** documents sent to `/api/v1/validate`, `/api/v1/extract` and `/api/v1/batch/extract` are parsed **in memory** for the duration of the request and returned to you. The server writes a telemetry row containing only counters and metadata (valid yes/no, detected standard, error count, byte size) and never the invoice content, customer names, addresses or IBANs. Generated artifacts, merged CSVs and merged workbooks are streamed back and not retained. Telemetry can be purged on request.

**What we cannot claim:** like any HTTPS service, standard reverse-proxy/access logs (IP, timestamp, path, status) may exist for abuse prevention, and your cloud provider's policies still apply. If you need contractual data-processing terms, get them in writing before production use.

## Security notes

* Use a dedicated key per environment; rotate keys on the RapidAPI dashboard.
* Set a timeout: `FacturFlowClient(timeout=30)` (Python seconds) / `new FacturFlowClient({ timeout: 30000 })` (Node ms). Batches take longer: allow 60 to 120 s for a large ZIP.
* Corporate proxy: `FacturFlowClient(proxy="http://proxy-host:8080")` (Python).
* Upload limits: 5 MB per document on the single-document endpoints, **20 MB total** on `/api/v1/batch/extract` (`MAX_BATCH_UPLOAD_BYTES`), enforced client-side before upload.

## Repository layout

```
sdk/
  LICENSE                                   MIT (c) 2026 FacturFlow
  README.md                                 this file
  python/
    pyproject.toml                          facturflow-einvoice v1.1.0, dependencies = []
    facturflow/__init__.py                  FacturFlowClient, FacturFlowError, __version__
    facturflow/client.py                    HTTP client (direct + RapidAPI + batch)
    facturflow/cli.py                       `facturflow` console script (incl. batch-extract)
    examples/validate_and_datev.py          end-to-end example
  nodejs/
    package.json                            ESM, node >= 18, zero deps, v1.1.0
    index.mjs                               FacturFlowClient (incl. batch methods)
    example.mjs                             end-to-end example
  n8n/facturflow-email-to-datev-workflow.json
  n8n/facturflow-batch-zip-to-datev-workflow.json
  verify_sdk.py                             full offline verification harness
```

## Verify it yourself

```bash
python -u sdk/verify_sdk.py
```

The harness boots the real FastAPI app on an ephemeral localhost port with a temporary SQLite database, then exercises the Python SDK, the Python CLI, and the Node.js SDK against that same server, validates the n8n workflow JSON, and scans every file for CJK characters. It prints `SDK_VERIFY: PASS` and exits 0 on success.

## FAQ

**Does it work offline?** The SDK talks to the hosted API. The validation engine is hosted, so there is nothing heavy to install locally.

**ZUGFeRD 2.3 vs Factur-X?** Both are the same CII syntax; Factur-X is the French hybrid profile. Use `get_sample("de")` and `get_sample("fr")` to compare.

**XRechnung 3.0?** Request `fmt="ubl_xml"` from `generate`, or validate any XRechnung UBL file with `validate_file`.

**DATEV?** `extract_file` returns `datev_csv`, a DATEV Buchungsstapel file starting with `EXTF;700;21;Buchungsstapel` (SKR03 accounts, one posting row per VAT rate plus a net revenue row). `batch_extract_zip` returns the same format merged across the whole archive as `merged_datev_csv`.

**What happens to invalid files in a batch?** They appear in `items` with `valid: false` and their error list, are counted in `invalid_count`, and are excluded from the merged exports unless you pass `only_valid_in_exports=False` / `--include-invalid`.

**Errors?** Every failure raises `FacturFlowError(status_code, detail)` (Python) or `FacturFlowError` with `.statusCode` / `.detail` (Node). `status_code == 0` means transport or local input error.

## License

MIT. See [LICENSE](LICENSE).

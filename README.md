<div align="center">

# FacturFlow SDK

**Zero-dependency Python &amp; Node.js SDK for European e-invoicing.**
Validate ZUGFeRD 2.3, Factur-X, XRechnung 3.0 and any EN 16931 document, generate hybrid PDF/A-3, and extract DATEV EXTF CSV. No XSD bundles, no Java, no Gradle, no 400 MB libraries. Just `pip install` or `npm install` and an HTTPS call.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB.svg)](#python)
[![Node.js](https://img.shields.io/badge/node-18%2B-339933.svg)](#nodejs)
[![Dependencies](https://img.shields.io/badge/runtime%20deps-0-brightgreen.svg)](#why-zero-dependencies)
[![EN 16931](https://img.shields.io/badge/EN%2016931-23%2F23%20rules-0b8.svg)](#what-you-get)

[Live demo](https://einvoice.ii-x.com) · [Interactive Swagger docs](https://einvoice.ii-x.com/docs) · [RapidAPI marketplace](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api) · [Pricing](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing)

</div>

---

## Why this SDK exists

German and French B2B e-invoicing (and EU-wide EN 16931) usually means wrestling with `mustangproject`, `koSIT` validator jars, XSD/UBL schema bundles, and a DATEV export nobody documents. FacturFlow wraps that into one JSON API, and this SDK wraps the API into four lines of code.

```python
from facturflow import FacturFlowClient

ff = FacturFlowClient(rapidapi_key="YOUR_RAPIDAPI_KEY")
print(ff.validate_xml(ff.get_sample("de")["cii_xml"])["valid"])   # True, 23/23 rules
```

## What you get

| Capability | What the SDK calls | Formats |
| --- | --- | --- |
| **EN 16931 validation** | `POST /api/v1/validate` | CII (ZUGFeRD / Factur-X), UBL 2.1 (XRechnung), hybrid PDF/A-3 |
| **Compliance score + rule report** | same response | `rules_checked`, `rules_passed`, `errors[]`, `warnings[]` |
| **ZUGFeRD 2.3 / Factur-X generation** | `POST /api/v1/generate` | Hybrid PDF/A-3 with embedded `factur-x.xml` |
| **XRechnung 3.0 generation** | `POST /api/v1/generate` | UBL XML (`ubl_xml`) or CII XML (`cii_xml`) |
| **DATEV EXTF extraction** | `POST /api/v1/extract` | DATEV Buchungsstapel CSV, format 700, SKR03 |
| **Accounting exports** | `POST /api/v1/extract` / `generate` | Generic CSV, Excel `.xlsx` |
| **Sample invoices** | `GET /api/v1/samples/{de,fr}` | German ZUGFeRD, French Factur-X |

| Client | Methods |
| --- | --- |
| Python `FacturFlowClient` | `health`, `get_sample`, `validate_xml`, `validate_file`, `generate`, `extract_xml`, `extract_file` |
| Node.js `FacturFlowClient` | `health`, `getSample`, `validateXml`, `validateFile`, `generate`, `extractXml`, `extractFile` |

## Why zero dependencies

| | Typical e-invoicing stack | FacturFlow SDK |
| --- | --- | --- |
| Runtime deps | 10 to 60 Python packages or an npm tree | **0** |
| Validator engine | Java `mustangproject` / KoSIT jars | Hosted API |
| Schema bundles | XSD/UBL ZIPs you must keep current | Hosted and versioned |
| Install size | Hundreds of MB | A few KB |
| Maintenance | Rule changes, Java upgrades, schema drift | Nothing to maintain |

Python uses only `urllib.request`, `json`, `base64`, `pathlib` and `argparse`. Node.js uses only built-in `fetch`, `FormData`, `Blob` and `fs/promises`.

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
```

### n8n (no code)

Import [`n8n/facturflow-email-to-datev-workflow.json`](n8n/facturflow-email-to-datev-workflow.json) into n8n, attach a **Header Auth** credential with `X-RapidAPI-Key`, and you get:

`Webhook / Email Trigger` -> `Normalize` -> `POST /api/v1/validate` -> `IF valid === true` -> `POST /api/v1/extract` -> `DATEV EXTF CSV` (downloadable binary). Invalid invoices branch to a Markdown error report instead.

## Pricing (RapidAPI)

| Plan | Price | Monthly Quota | Overages / Limit | Get it |
| --- | --- | --- | --- | --- |
| **Basic** | **$0 / mo** | 25 requests | Hard limit (5 req/s) | [Free key](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |
| **Pro** | **$29 / mo** | 1,000 requests | $0.05 / extra req (20 req/s) | [Subscribe](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |
| **Ultra** | **$99 / mo** | 5,000 requests | $0.03 / extra req (50 req/s) | [Subscribe](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |
| **Mega** | **$299 / mo** | 25,000 requests | $0.02 / extra req (100 req/s) | [Subscribe](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing) |

Quotas per plan are listed on the [pricing page](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing). Prepaid plans remove the anonymous free daily generation limit.

## Privacy: zero storage of your invoices

**What the API does:** documents sent to `/api/v1/validate` and `/api/v1/extract` are parsed **in memory** for the duration of the request and returned to you. The server writes a telemetry row containing only counters and metadata (valid yes/no, detected standard, error count, byte size) and never the invoice content, customer names, addresses or IBANs. Generated artifacts are streamed back and not retained. Telemetry can be purged on request.

**What we cannot claim:** like any HTTPS service, standard reverse-proxy/access logs (IP, timestamp, path, status) may exist for abuse prevention, and your cloud provider's policies still apply. If you need contractual data-processing terms, get them in writing before production use.

## Security notes

* Use a dedicated key per environment; rotate keys on the RapidAPI dashboard.
* Set a timeout: `FacturFlowClient(timeout=30)` (Python seconds) / `new FacturFlowClient({ timeout: 30000 })` (Node ms).
* Corporate proxy: `FacturFlowClient(proxy="http://proxy-host:8080")` (Python).
* Upload limit is 5 MB per document, matching the API.

## Repository layout

```
sdk/
  LICENSE                                   MIT (c) 2026 FacturFlow
  README.md                                 this file
  python/
    pyproject.toml                          facturflow-einvoice v1.0.0, dependencies = []
    facturflow/__init__.py                  FacturFlowClient, FacturFlowError, __version__
    facturflow/client.py                    HTTP client (direct + RapidAPI)
    facturflow/cli.py                       `facturflow` console script
    examples/validate_and_datev.py          end-to-end example
  nodejs/
    package.json                            ESM, node >= 18, zero deps
    index.mjs                               FacturFlowClient
    example.mjs                             end-to-end example
  n8n/facturflow-email-to-datev-workflow.json
  verify_sdk.py                             full offline verification harness
```

## Verify it yourself

```bash
python -u sdk/verify_sdk.py
```

The harness boots the real FastAPI app on an ephemeral localhost port with a temporary SQLite database, then exercises the Python SDK, the Python CLI, and the Node.js SDK against that same server, validates the n8n workflow JSON, and scans every file for CJK characters. It prints `SDK_VERIFY: PASS` and exits 0 on success.

## FAQ

**Does it work offline?** The SDK talks to the hosted API. The validation engine itself is hosted, so there is nothing heavy to install locally.

**ZUGFeRD 2.3 vs Factur-X?** Both are the same CII syntax; Factur-X is the French hybrid profile. Use `get_sample("de")` and `get_sample("fr")` to compare.

**XRechnung 3.0?** Request `fmt="ubl_xml"` from `generate`, or validate any XRechnung UBL file with `validate_file`.

**DATEV?** `extract_file` returns `datev_csv`, a DATEV Buchungsstapel file starting with `EXTF;700;21;Buchungsstapel` (SKR03 accounts, one posting row per VAT rate plus a net revenue row).

**Errors?** Every failure raises `FacturFlowError(status_code, detail)` (Python) or `FacturFlowError` with `.statusCode` / `.detail` (Node). `status_code == 0` means transport or local input error.

## License

MIT. See [LICENSE](LICENSE).

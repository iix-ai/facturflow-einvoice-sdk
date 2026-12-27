# FacturFlow MCP Server (Model Context Protocol)

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-iix-ai-facturflow-einvoice-sdk-ecb12039/badge.svg)](https://www.tensorblock.co/mcp/servers/github-iix-ai-facturflow-einvoice-sdk-ecb12039)

Zero-dependency stdio MCP server exposing **FacturFlow EN 16931** European B2B e-invoicing tools directly to **Claude Desktop, Cursor, Windsurf, Antigravity**, and any MCP-compatible AI agent.

- **Standards**: ZUGFeRD 2.3 (DE), Factur-X (FR), XRechnung 3.0 (UBL 2.1), UN/CEFACT CII, hybrid PDF/A-3, German DATEV EXTF Buchungsstapel CSV (SKR03), 5-sheet Excel (`.xlsx`).
- **Runtime dependencies**: **0** (Python 3.9+ standard library only).
- **Privacy**: Invoices are processed in memory and not stored on disk. This is a software compliance tool and does not constitute tax or legal advice.

## Quick Install

```bash
pip install "git+https://github.com/iix-ai/facturflow-einvoice-sdk.git#subdirectory=python"
```

After installation, the `facturflow-mcp` console script (or `python -m facturflow.mcp_server`) is ready to use.

## Claude Desktop / Cursor Configuration

Copy `claude_desktop_config.json` or `cursor_mcp.json`:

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

> Works out of the box without a key for single validation and free 3-invoice batch previews. Add `RAPIDAPI_KEY` ([get a free or Pro/Ultra key on RapidAPI](https://rapidapi.com/alanluu/api/facturflow-zugferd-factur-x-api/pricing)) to unlock up to **50 invoices per batch** (Pro $29/mo, Ultra $99/mo, Mega $299/mo).

## Exposed MCP Tools

| Tool | Purpose |
|---|---|
| `facturflow_validate_invoice` | Validate XML or hybrid PDF/A-3 against 23-24 deterministic EN 16931 / XRechnung rules |
| `facturflow_extract_datev` | Extract normalized JSON, accounting CSV, and German DATEV EXTF CSV (optional `save_datev_path`) |
| `facturflow_batch_extract` | Batch-process up to 50 `.xml`/`.pdf`/`.zip` invoices -> merged DATEV EXTF CSV + 5-sheet `.xlsx` (`save_datev_path`, `save_excel_path`) |
| `facturflow_generate_einvoice` | Generate hybrid PDF/A-3 (`pdfa3`), `cii_xml`, `ubl_xml`, `xlsx`, `datev_csv`, or `csv` |
| `facturflow_get_sample` | Fetch realistic German (`de`) ZUGFeRD 2.3 or French (`fr`) Factur-X sample invoices |

## Exposed MCP Resources

- `facturflow://guides/eu-mandates-2026-2027` — Germany Jan 1, 2027 (>800,000 EUR) & France 2026-2027 B2B e-invoice mandate timeline.
- `facturflow://pricing/rapidapi` — Live RapidAPI plans ($0 Basic / $29 Pro / $99 Ultra / $299 Mega).

## Verify Locally

```bash
python -u verify_mcp.py
```

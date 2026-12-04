"""``facturflow`` command line interface.

Examples::

    facturflow health
    facturflow sample de --out invoice.xml
    facturflow validate invoice.xml
    facturflow extract invoice.pdf --datev out.csv
    facturflow generate invoice.json --format pdfa3 --out invoice.pdf

Authentication: pass ``--api-key`` (direct) or ``--rapidapi-key`` (marketplace),
or set ``FACTURFLOW_API_KEY`` / ``RAPIDAPI_KEY``. Anonymous mode also works for
validation and extraction, subject to the free daily generation limit.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .client import FORMATS, FacturFlowClient, FacturFlowError

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_ERROR = 2


def _client(args: argparse.Namespace) -> FacturFlowClient:
    return FacturFlowClient(
        api_key=getattr(args, "api_key", None),
        rapidapi_key=getattr(args, "rapidapi_key", None),
        base_url=getattr(args, "base_url", None),
        timeout=getattr(args, "timeout", 60.0),
        proxy=getattr(args, "proxy", None),
    )


def _print_json(data: Any) -> None:
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _report_validation(result: Dict[str, Any], as_json: bool) -> int:
    if as_json:
        _print_json(result)
    else:
        checked = result.get("rules_checked", 0)
        passed = result.get("rules_passed", 0)
        state = "VALID" if result.get("valid") else "INVALID"
        print(f"{state}  {result.get('standard_detected', '?')} "
              f"profile={result.get('profile', '-') or '-'}  "
              f"rules={passed}/{checked}  score={result.get('score', 0)}")
        for err in result.get("errors") or []:
            if isinstance(err, dict):
                print(f"  ERROR {err.get('code', '?')} [{err.get('field', '')}] {err.get('message', '')}")
        for warn in result.get("warnings") or []:
            if isinstance(warn, dict):
                print(f"  WARN  {warn.get('code', '?')} {warn.get('message', '')}")
    return EXIT_OK if result.get("valid") else EXIT_INVALID


def cmd_health(args: argparse.Namespace) -> int:
    _print_json(_client(args).health())
    return EXIT_OK


def cmd_sample(args: argparse.Namespace) -> int:
    client = _client(args)
    data = client.get_sample(args.country)
    xml = data.get("cii_xml", "")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(xml, encoding="utf-8")
        print(f"Wrote {out} ({len(xml)} chars, {args.country.upper()} sample)")
    else:
        sys.stdout.write(xml + ("\n" if not xml.endswith("\n") else ""))
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    result = _client(args).validate_file(args.file)
    return _report_validation(result, args.json)


def cmd_extract(args: argparse.Namespace) -> int:
    client = _client(args)
    result = client.extract_file(args.file)
    datev = result.get("datev_csv") or ""
    accounting = result.get("accounting_csv") or ""
    if args.datev:
        out = Path(args.datev)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(datev, encoding="utf-8", newline="")
        print(f"Wrote DATEV EXTF CSV: {out} ({len(datev)} chars)")
    if args.accounting:
        out = Path(args.accounting)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(accounting, encoding="utf-8", newline="")
        print(f"Wrote accounting CSV: {out} ({len(accounting)} chars)")
    if args.json:
        _print_json(result)
    elif not (args.datev or args.accounting):
        sys.stdout.write(datev or accounting or json.dumps(result.get("parsed_invoice"), indent=2) + "\n")
    return EXIT_OK


def cmd_generate(args: argparse.Namespace) -> int:
    src = Path(args.invoice)
    try:
        payload = json.loads(src.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FacturFlowError(0, f"Cannot read {src}: {exc}") from None
    except ValueError as exc:
        raise FacturFlowError(0, f"{src} is not valid JSON: {exc}") from None
    invoice = payload.get("invoice", payload) if isinstance(payload, dict) else None
    if not isinstance(invoice, dict):
        raise FacturFlowError(0, "invoice JSON must be an object (or {\"invoice\": {...}})")

    client = _client(args)
    if args.base64:
        data = client.generate(invoice, fmt=args.format, return_base64=True)
        assert isinstance(data, dict)
        blob = client.decode_base64(data["data_base64"])
        filename = data.get("filename", "invoice")
    else:
        blob = client.generate(invoice, fmt=args.format)
        assert isinstance(blob, bytes)
        filename = "invoice"

    out = Path(args.out or filename)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Wrote {out} ({len(blob)} bytes, format={args.format})")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--api-key", default=None, help="Direct API key (or FACTURFLOW_API_KEY)")
    common.add_argument("--rapidapi-key", default=None, help="RapidAPI key (or RAPIDAPI_KEY)")
    common.add_argument("--base-url", default=None, help="Override base URL (default https://einvoice.ii-x.com)")
    common.add_argument("--timeout", type=float, default=60.0, help="Request timeout in seconds")
    common.add_argument("--proxy", default=None, help="HTTP(S) proxy URL")

    parser = argparse.ArgumentParser(
        prog="facturflow",
        description="FacturFlow e-invoice CLI: ZUGFeRD, Factur-X, XRechnung, EN 16931, DATEV EXTF.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("health", parents=[common], help="Check API status")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("sample", parents=[common], help="Print a sample invoice (de or fr)")
    p.add_argument("country", nargs="?", default="de", choices=["de", "fr"])
    p.add_argument("--out", default=None, help="Write CII XML to this file")
    p.set_defaults(func=cmd_sample)

    p = sub.add_parser("validate", parents=[common], help="Validate an XML or PDF/A-3 file")
    p.add_argument("file")
    p.add_argument("--json", action="store_true", help="Print the full JSON result")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("extract", parents=[common], help="Extract JSON / DATEV from an invoice")
    p.add_argument("file")
    p.add_argument("--datev", default=None, help="Write DATEV EXTF CSV to this path")
    p.add_argument("--accounting", default=None, help="Write generic accounting CSV to this path")
    p.add_argument("--json", action="store_true", help="Print the full JSON result")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("generate", parents=[common], help="Generate a document from invoice JSON")
    p.add_argument("invoice", help="Path to invoice JSON (bare object or {\"invoice\": {...}})")
    p.add_argument("--format", default="pdfa3", choices=list(FORMATS))
    p.add_argument("--out", default=None, help="Output path (default: invoice.<ext>)")
    p.add_argument("--base64", action="store_true", help="Use the JSON base64 response path")
    p.set_defaults(func=cmd_generate)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FacturFlowError as exc:
        sys.stderr.write(f"facturflow: {exc}\n")
        return EXIT_ERROR
    except KeyboardInterrupt:  # pragma: no cover
        sys.stderr.write("facturflow: interrupted\n")
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

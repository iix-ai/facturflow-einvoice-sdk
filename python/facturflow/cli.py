"""``facturflow`` command line interface.

Examples::

    facturflow health
    facturflow sample de --out invoice.xml
    facturflow validate invoice.xml
    facturflow extract invoice.pdf --datev out.csv
    facturflow batch-extract invoices.zip --datev datev.csv --excel batch.xlsx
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
    if getattr(args, "local", False):
        src = Path(args.file)
        try:
            raw = src.read_bytes()
        except OSError as exc:
            raise FacturFlowError(0, f"Cannot read {src}: {exc}") from None
        from .validator import validate_document

        result = validate_document(raw, filename=src.name)
        return _report_validation(result, args.json)
    result = _client(args).validate_file(args.file)
    return _report_validation(result, args.json)


def cmd_serve(args: argparse.Namespace) -> int:
    from .local_server import serve

    return serve(host=args.host, port=args.port)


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


def cmd_batch_extract(args: argparse.Namespace) -> int:
    client = _client(args)
    paths = [Path(p) for p in args.files]
    result = client.batch_extract_files(
        paths,
        include_excel=not args.no_excel,
        only_valid_in_exports=not args.include_invalid,
    )
    datev = result.get("merged_datev_csv") or ""
    accounting = result.get("merged_accounting_csv") or ""
    if args.datev:
        out = Path(args.datev)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(datev, encoding="utf-8", newline="")
        print(f"Wrote merged DATEV EXTF CSV: {out} ({len(datev)} chars)")
    if args.accounting:
        out = Path(args.accounting)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(accounting, encoding="utf-8", newline="")
        print(f"Wrote merged accounting CSV: {out} ({len(accounting)} chars)")
    excel_b64 = result.get("merged_excel_base64") or ""
    if args.excel and excel_b64:
        blob = FacturFlowClient.decode_base64(excel_b64)
        out = Path(args.excel)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(blob)
        print(f"Wrote merged Excel: {out} ({len(blob)} bytes)")
    if args.json:
        _print_json(result)
    elif not (args.datev or args.accounting or args.excel):
        total = int(result.get("total_files") or 0)
        valid = int(result.get("valid_count") or 0)
        invalid = int(result.get("invalid_count") or 0)
        exported = int(result.get("exported_count") or 0)
        totals = result.get("totals_by_currency") or {}
        money_parts = []
        for code, bucket in sorted(totals.items()):
            if isinstance(bucket, dict):
                gross = bucket.get("gross_total") or bucket.get("tax_inclusive_total") or "0.00"
                net = bucket.get("net_total") or bucket.get("tax_basis_total") or "0.00"
                money_parts.append(f"{code} gross={gross} (net={net})")
            else:
                money_parts.append(f"{code} {float(bucket or 0):.2f}")
        money = ", ".join(money_parts)
        skipped = result.get("skipped_files") or []
        print(f"Batch {result.get('batch_id', '-')}: {valid}/{total} valid, {invalid} invalid, "
              f"{exported} exported of limit {result.get('batch_limit', '-')}")
        if money:
            print(f"  Totals: {money}")
        if skipped:
            print(f"  Skipped: {len(skipped)} file(s)")
        for item in result.get("items") or []:
            if isinstance(item, dict) and item.get("valid") is False:
                name = item.get("filename") or item.get("file") or "?"
                errs = item.get("errors") or []
                first = errs[0].get("message", "") if errs and isinstance(errs[0], dict) else ""
                print(f"  INVALID {name}: {first[:120]}")
        hint = result.get("upgrade_hint")
        if hint and exported >= int(result.get("batch_limit") or 0):
            msg = hint.get("message") if isinstance(hint, dict) else str(hint)
            print(f"  Hint: {msg}")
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
    p.add_argument("--local", action="store_true",
                   help="Run the MIT EN 16931 validator 100% locally offline (zero network calls)")
    p.add_argument("--json", action="store_true", help="Print the full JSON result")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("serve", help="Run the self-hosted MIT EN 16931 validation HTTP server locally")
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=8090, help="Bind port (default 8090)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("extract", parents=[common], help="Extract JSON / DATEV from an invoice")
    p.add_argument("file")
    p.add_argument("--datev", default=None, help="Write DATEV EXTF CSV to this path")
    p.add_argument("--accounting", default=None, help="Write generic accounting CSV to this path")
    p.add_argument("--json", action="store_true", help="Print the full JSON result")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("batch-extract", parents=[common],
                       help="Batch extract many XML/PDF/ZIP files into merged DATEV CSV + Excel")
    p.add_argument("files", nargs="+", help="One or more .xml, .pdf or .zip paths")
    p.add_argument("--datev", default=None, help="Write merged DATEV EXTF CSV to this path")
    p.add_argument("--excel", default=None, help="Write merged Excel .xlsx to this path")
    p.add_argument("--accounting", default=None, help="Write merged accounting CSV to this path")
    p.add_argument("--include-invalid", action="store_true",
                   help="Also export invalid documents (only_valid_in_exports=False)")
    p.add_argument("--no-excel", action="store_true", help="Skip merged Excel generation server-side")
    p.add_argument("--json", action="store_true", help="Print the full JSON batch result")
    p.set_defaults(func=cmd_batch_extract)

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

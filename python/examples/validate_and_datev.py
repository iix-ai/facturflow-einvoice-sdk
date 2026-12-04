"""End-to-end FacturFlow example: sample -> validate -> generate -> extract -> DATEV.

Run::

    python examples/validate_and_datev.py
    python examples/validate_and_datev.py --rapidapi-key "$RAPIDAPI_KEY"
    python examples/validate_and_datev.py --api-key "$FACTURFLOW_API_KEY" --out-dir ./output

Standard library only. Requires Python 3.9+.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from facturflow import FacturFlowClient, FacturFlowError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="FacturFlow end-to-end demo")
    parser.add_argument("--api-key", default=os.environ.get("FACTURFLOW_API_KEY"))
    parser.add_argument("--rapidapi-key", default=os.environ.get("RAPIDAPI_KEY"))
    parser.add_argument("--base-url", default=os.environ.get("FACTURFLOW_BASE_URL"))
    parser.add_argument("--out-dir", default=None, help="Directory for generated artifacts")
    args = parser.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else Path(tempfile.mkdtemp(prefix="facturflow-demo-"))
    out_dir.mkdir(parents=True, exist_ok=True)

    client = FacturFlowClient(
        api_key=args.api_key if not args.rapidapi_key else None,
        rapidapi_key=args.rapidapi_key,
        base_url=args.base_url,
    )
    print(f"[1/5] client mode={client.mode} base_url={client.base_url}")

    health = client.health()
    print(f"[2/5] health: status={health.get('status')} version={health.get('version')}")

    sample = client.get_sample("de")
    xml = sample["cii_xml"]
    sample_path = out_dir / "sample_de.xml"
    sample_path.write_text(xml, encoding="utf-8")
    print(f"      DE ZUGFeRD sample: invoice={sample['invoice'].get('invoice_number')} "
          f"({len(xml)} chars)")

    validation = client.validate_xml(xml)
    checked = validation.get("rules_checked", 0)
    passed = validation.get("rules_passed", 0)
    print(f"[3/5] validate: valid={validation.get('valid')} rules={passed}/{checked} "
          f"standard={validation.get('standard_detected')}")
    for err in validation.get("errors") or []:
        print(f"      ERROR {err.get('code')}: {err.get('message')}")

    pdf = client.generate(sample["invoice"], fmt="pdfa3")
    pdf_path = out_dir / "invoice.pdf"
    pdf_path.write_bytes(pdf)
    is_hybrid = pdf.startswith(b"%PDF-") and b"factur-x.xml" in pdf
    print(f"[4/5] generate pdfa3: {len(pdf)} bytes, hybrid_xml_embedded={is_hybrid}")

    extraction = client.extract_file(pdf_path)
    datev = extraction.get("datev_csv", "")
    datev_path = out_dir / "datev_buchungsstapel.csv"
    datev_path.write_text(datev, encoding="utf-8", newline="")
    first_line = datev.splitlines()[0] if datev else ""
    print(f"[5/5] extract: standard={extraction.get('standard_detected')} "
          f"datev_header={first_line[:16]!r} rows={len(datev.splitlines())}")
    print(f"      DATEV EXTF CSV -> {datev_path}")

    summary = {
        "valid": validation.get("valid"),
        "rules_passed": passed,
        "rules_checked": checked,
        "pdf_bytes": len(pdf),
        "datev_extf": first_line.startswith("EXTF;700"),
        "artifacts": [str(p) for p in (sample_path, pdf_path, datev_path)],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["valid"] and summary["datev_extf"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except FacturFlowError as exc:
        print(f"FacturFlowError: {exc}", file=sys.stderr)
        raise SystemExit(2) from None

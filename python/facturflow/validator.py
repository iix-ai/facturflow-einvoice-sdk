"""FacturFlow —EN 16931 / ZUGFeRD 2.3 / Factur-X / XRechnung 3.0 / UBL 2.1 validator.

Standalone module: zero intra-package imports required. Optional PDF hybrid
support uses a self-contained byte scanner and only lazily falls back to
``src.pdfa3.extract_embedded_xml`` when the built-in scanner finds nothing.

Security model
--------------
* Hard 5 MB input cap (before any parsing).
* XXE guard: any ``<!DOCTYPE`` / ``<!ENTITY`` -> rejected before XML parsing.
* ``xml.etree.ElementTree`` (no external entity resolution by default).

All monetary arithmetic uses :class:`decimal.Decimal` with a 0.01 tolerance.
"""

from __future__ import annotations

import html
import re
import unicodedata
import zlib
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "validate_document",
    "render_invoice_html",
    "extract_embedded_xml",
    "MAX_INPUT_BYTES",
    "RULES_TOTAL",
]

MAX_INPUT_BYTES = 5 * 1024 * 1024
TOL = Decimal("0.01")
ZERO = Decimal("0")

# --------------------------------------------------------------------------- #
# Reference data
# --------------------------------------------------------------------------- #

ISO_4217 = {
    "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
    "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BOV",
    "BRL", "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHE", "CHF",
    "CHW", "CLF", "CLP", "CNY", "COP", "COU", "CRC", "CUC", "CUP", "CVE",
    "CZK", "DJF", "DKK", "DOP", "DZD", "EGP", "ERN", "ETB", "EUR", "FJD",
    "FKP", "GBP", "GEL", "GHS", "GIP", "GMD", "GNF", "GTQ", "GYD", "HKD",
    "HNL", "HRK", "HTG", "HUF", "IDR", "ILS", "INR", "IQD", "IRR", "ISK",
    "JMD", "JOD", "JPY", "KES", "KGS", "KHR", "KMF", "KPW", "KRW", "KWD",
    "KYD", "KZT", "LAK", "LBP", "LKR", "LRD", "LSL", "LYD", "MAD", "MDL",
    "MGA", "MKD", "MMK", "MNT", "MOP", "MRU", "MUR", "MVR", "MWK", "MXN",
    "MXV", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR", "NZD", "OMR",
    "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG", "QAR", "RON", "RSD",
    "RUB", "RWF", "SAR", "SBD", "SCR", "SDG", "SEK", "SGD", "SHP", "SLE",
    "SLL", "SOS", "SRD", "SSP", "STN", "SVC", "SYP", "SZL", "THB", "TJS",
    "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH", "UGX", "USD",
    "USN", "UYI", "UYU", "UYW", "UZS", "VED", "VES", "VND", "VUV", "WST",
    "XAF", "XAG", "XAU", "XBA", "XBB", "XBC", "XBD", "XCD", "XDR", "XOF",
    "XPD", "XPF", "XPT", "XSU", "XTS", "XUA", "XXX", "YER", "ZAR", "ZMW",
    "ZWL",
}

ISO_3166_ALPHA2 = {
    "AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT",
    "AU", "AW", "AX", "AZ", "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI",
    "BJ", "BL", "BM", "BN", "BO", "BQ", "BR", "BS", "BT", "BV", "BW", "BY",
    "BZ", "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK", "CL", "CM", "CN",
    "CO", "CR", "CU", "CV", "CW", "CX", "CY", "CZ", "DE", "DJ", "DK", "DM",
    "DO", "DZ", "EC", "EE", "EG", "EH", "ER", "ES", "ET", "FI", "FJ", "FK",
    "FM", "FO", "FR", "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL",
    "GM", "GN", "GP", "GQ", "GR", "GS", "GT", "GU", "GW", "GY", "HK", "HM",
    "HN", "HR", "HT", "HU", "ID", "IE", "IL", "IM", "IN", "IO", "IQ", "IR",
    "IS", "IT", "JE", "JM", "JO", "JP", "KE", "KG", "KH", "KI", "KM", "KN",
    "KP", "KR", "KW", "KY", "KZ", "LA", "LB", "LC", "LI", "LK", "LR", "LS",
    "LT", "LU", "LV", "LY", "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK",
    "ML", "MM", "MN", "MO", "MP", "MQ", "MR", "MS", "MT", "MU", "MV", "MW",
    "MX", "MY", "MZ", "NA", "NC", "NE", "NF", "NG", "NI", "NL", "NO", "NP",
    "NR", "NU", "NZ", "OM", "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PM",
    "PN", "PR", "PS", "PT", "PW", "PY", "QA", "RE", "RO", "RS", "RU", "RW",
    "SA", "SB", "SC", "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM",
    "SN", "SO", "SR", "SS", "ST", "SV", "SX", "SY", "SZ", "TC", "TD", "TF",
    "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR", "TT", "TV", "TW",
    "TZ", "UA", "UG", "UM", "US", "UY", "UZ", "VA", "VC", "VE", "VG", "VI",
    "VN", "VU", "WF", "WS", "YE", "YT", "ZA", "ZM", "ZW",
}

TYPE_CODES = {"380", "381", "384", "389", "751"}

VAT_ID_SYNTAX = re.compile(r"^[A-Z]{2}[0-9A-Za-z\-\+\.]{2,18}$")
IBAN_CHARS = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{10,30}$")
XH_RECHNUNG_URN = re.compile(r"xrechnung", re.I)
FACTURX_URNS = ("factur-x", "zugferd", "ferd", "facturx")

CII_ROOT_NS = "CrossIndustryInvoice"
UBL_ROOT_NS = "Invoice-2"


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def _local(tag: str) -> str:
    """Strip ``{namespace}`` from an ElementTree tag."""
    if not isinstance(tag, str):
        return ""
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def _ns_of(tag: str) -> str:
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _clean(s: Any) -> str:
    """Collapse whitespace, strip control chars, keep display-safe text."""
    if s is None:
        return ""
    out = "".join(
        c for c in str(s)
        if unicodedata.category(c)[0] != "C" or c in "\t\n\r"
    )
    return re.sub(r"\s+", " ", out).strip()


def _dec(value: Any) -> Optional[Decimal]:
    """Parse a decimal string/number defensively. Returns None when invalid."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    s = _text(value).replace("\u00a0", "").replace(" ", "")
    if not s:
        return None
    # Normalise European decimal comma when there is no dot.
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?([eE][+-]?\d+)?", s):
        return None
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return d


def _money(d: Optional[Decimal]) -> Optional[float]:
    """Round half-up to 2dp and return a JSON-safe float."""
    if d is None or not d.is_finite():
        return None
    return float(d.quantize(Decimal("0.01")))


def _quant(d: Optional[Decimal]) -> Optional[Decimal]:
    if d is None:
        return None
    return d.quantize(Decimal("0.01"))


def _eq(a: Optional[Decimal], b: Optional[Decimal], tol: Decimal = TOL) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= tol


# --------------------------------------------------------------------------- #
# IBAN
# --------------------------------------------------------------------------- #

def iban_valid(iban: str) -> bool:
    """ISO 13616 IBAN validation: charset, length table, Mod-97 == 1."""
    s = re.sub(r"[\s\-]", "", (iban or "")).upper()
    if not IBAN_CHARS.match(s):
        return False
    lengths = {
        "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16,
        "BG": 22, "BH": 22, "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28,
        "CZ": 24, "DE": 22, "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24,
        "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18,
        "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23,
        "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32,
        "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22,
        "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24,
        "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24,
        "SC": 31, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "ST": 25, "SV": 28,
        "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
    }
    exp = lengths.get(s[:2])
    if exp is not None and len(s) != exp:
        return False
    if len(s) < 15 or len(s) > 34:
        return False
    rearranged = s[4:] + s[:4]
    digits = []
    for ch in rearranged:
        if ch.isdigit():
            digits.append(ch)
        elif "A" <= ch <= "Z":
            digits.append(str(ord(ch) - 55))
        else:
            return False
    remainder = 0
    for d in "".join(digits):
        remainder = (remainder * 10 + int(d)) % 97
    return remainder == 1


# --------------------------------------------------------------------------- #
# PDF handling (self-contained, no external dependency)
# --------------------------------------------------------------------------- #

_EMBED_NAMES = (b"factur-x.xml", b"zugferd-invoice.xml", b"xrechnung.xml",
                b"ZUGFeRD-invoice.xml", b"cii.xml", b"ubl.xml")


def _pdf_extract_builtin(data: bytes) -> Tuple[Optional[bytes], str]:
    """Scan a hybrid PDF for an embedded XML invoice (FlateDecode aware).

    Returns ``(xml_bytes, filename)`` —``(None, '')`` when nothing is found.
    This is a best-effort byte scanner: it does not require a PDF library.
    """
    xml: Optional[bytes] = None
    name = ""
    for cand in _EMBED_NAMES:
        if cand in data:
            name = cand.decode("ascii", "replace")
            break
    # 1) Uncompressed stream directly preceded by an XML declaration.
    for m in re.finditer(rb"(\<\?xml[^>]{0,200}\?>)", data):
        start = m.start()
        end = data.find(b"</rsm:CrossIndustryInvoice>", start)
        end2 = data.find(b"</Invoice>", start)
        end3 = data.find(b"</rsm:CrossIndustryInvoice", start)
        tail = None
        for e, ln in ((end, len(b"</rsm:CrossIndustryInvoice>")),
                      (end2, len(b"</Invoice>"))):
            if e != -1 and (tail is None or e < tail[0]):
                tail = (e, ln)
        if end3 != -1 and (tail is None or end3 < tail[0]):
            gt = data.find(b">", end3)
            if gt != -1:
                tail = (end3, gt - end3 + 1)
        if tail is not None:
            chunk = data[start:tail[0] + tail[1]]
            if b"<!DOCTYPE" not in chunk and b"<!ENTITY" not in chunk:
                return chunk, name
    # 2) FlateDecode streams.
    for m in re.finditer(rb"stream\r?\n", data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end == -1:
            continue
        raw = data[start:end]
        try:
            dec = zlib.decompress(raw)
        except Exception:
            try:
                dec = zlib.decompressobj().decompress(raw)
            except Exception:
                continue
        s = dec.find(b"<?xml")
        if s == -1:
            continue
        e1 = dec.rfind(b"</rsm:CrossIndustryInvoice>")
        e2 = dec.rfind(b"</Invoice>")
        e = max(e1 + 27 if e1 != -1 else -1, e2 + 10 if e2 != -1 else -1)
        if e == -1:
            continue
        chunk = dec[s:e]
        if b"<!DOCTYPE" not in chunk and b"<!ENTITY" not in chunk:
            return chunk, name
    return None, ""


def extract_embedded_xml(data: bytes) -> Tuple[Optional[bytes], str]:
    """Extract the embedded e-invoice XML from a hybrid PDF/A-3 file.

    Tries the built-in scanner first, then falls back to
    ``src.pdfa3.extract_embedded_xml`` if that module is importable.
    """
    xml, name = _pdf_extract_builtin(data)
    if xml:
        return xml, name
    try:  # pragma: no cover - optional dependency
        from .pdfa3 import extract_embedded_xml as _p3  # type: ignore
    except Exception:
        try:
            from pdfa3 import extract_embedded_xml as _p3  # type: ignore
        except Exception:
            return None, ""
    try:
        res = _p3(data)
        if isinstance(res, tuple):
            cand = res[0]
            fname = res[1] if len(res) > 1 else ""
        else:
            cand, fname = res, ""
        if isinstance(cand, str):
            cand = cand.encode("utf-8")
        return (cand or None), (fname or "")
    except Exception:
        return None, ""


# --------------------------------------------------------------------------- #
# Invoice parsing (CII + UBL -> normalised dict)
# --------------------------------------------------------------------------- #

class _NoDefault:
    pass


def _find(elem, *path):
    """Walk a chain of local names, returning the first match (namespace-blind)."""
    if elem is None:
        return None
    cur = elem
    for name in path:
        if cur is None:
            return None
        nxt = None
        for child in list(cur):
            if _local(child.tag) == name:
                nxt = child
                break
        if nxt is None:
            # Tolerate a single optional ``ram:PostalTradeParty`` wrapper
            # (CII) so ``SellerTradeParty/PostalTradeAddress`` resolves too.
            for child in list(cur):
                if _local(child.tag) == "PostalTradeParty":
                    for grand in list(child):
                        if _local(grand.tag) == name:
                            nxt = grand
                            break
                if nxt is not None:
                    break
        if nxt is None:
            return None
        cur = nxt
    return cur


def _find_all(elem, *path):
    """Like :func:`_find` but returns every match of the last segment."""
    if not path:
        return []
    parent = _find(elem, *path[:-1]) if len(path) > 1 else elem
    if parent is None:
        return []
    return [c for c in list(parent) if _local(c.tag) == path[-1]]


def _val(elem, *path) -> str:
    node = _find(elem, *path)
    if node is None:
        return ""
    return _clean(node.text)


def _iter_local(root, name):
    for el in root.iter():
        if _local(el.tag) == name:
            yield el


def _party_address(p) -> Dict[str, str]:
    addr = {}
    if p is None:
        return addr
    # CII (EN 16931 standard: ram:PostalTradeAddress)
    post = _find(p, "PostalTradeAddress")
    if post is None:
        post = _find(p, "PostalTradeParty", "PostalStructuredAddress")
    if post is None:
        post = _find(p, "PostalTradeParty", "PostalAddress")
    cand = [post, p]
    if post is None and p is not None:
        # UBL 2.1 / generic: PostalAddress is a direct child of the party.
        direct = _find(p, "PostalAddress")
        if direct is not None:
            cand.insert(0, direct)
    for node in cand:
        if node is None:
            continue
        street_parts = [_clean(x.text) for x in _find_all(node, "LineOne")
                        + _find_all(node, "LineTwo")
                        + _find_all(node, "LineThree")
                        + _find_all(node, "StreetName")]
        street = ", ".join(x for x in street_parts if x)
        if not street:
            street = _val(node, "StreetName") or _val(node, "LineOne")
        city = _val(node, "CityName") or _val(node, "City")
        pc = _val(node, "PostcodeCode") or _val(node, "PostalZone")
        country = (_val(node, "CountryID")
                   or _val(node, "Country", "IdentificationCode"))
        addr = {
            "street": street,
            "city": city,
            "postal_code": pc,
            "country": country.upper(),
        }
        if any(addr.values()):
            break
    return addr


def _party_vat(p) -> str:
    if p is None:
        return ""
    vat = _val(p, "SpecifiedTaxRegistration", "ID")
    if not vat:
        for sr in _iter_local(p, "SpecifiedTaxRegistration"):
            scheme = ""
            idn = _find(sr, "ID")
            if idn is not None:
                scheme = (idn.get("schemeID") or "").upper()
                if scheme in ("VA", "VAT", "UID", "FC"):
                    vat = _clean(idn.text)
                    break
    if not vat:
        vat = (_val(p, "PartyTaxScheme", "CompanyID")
               or _val(p, "PartyTaxScheme", "TaxScheme", "ID"))
    return vat


def _party_name(p) -> str:
    if p is None:
        return ""
    name = _val(p, "Name")
    if not name:
        name = _val(p, "PartyName", "Name")
    if not name:
        name = _val(p, "PartyLegalEntity", "RegistrationName")
    return name


def parse_cii(root) -> Dict[str, Any]:
    doc = _find(root, "SupplyChainTradeTransaction")
    inv = {}

    def g(*path):
        return _val(root, *path) if doc is not None else _val(root, *path)

    hdr = _find(root, "ExchangedDocument")
    num = _val(hdr, "ID") if hdr is not None else ""
    type_code = ""
    if hdr is not None:
        for tc in _iter_local(hdr, "TypeCode"):
            type_code = _clean(tc.text)
            break
    issue_date = ""
    if hdr is not None:
        issue_date = (_val(hdr, "IssueDateTime", "DateTimeString")
                      or _val(hdr, "IssueDateTime"))
    if not issue_date:
        for node in _iter_local(doc if doc is not None else root,
                                "IssueDateTime"):
            ds = _find(node, "DateTimeString")
            if ds is not None and _clean(ds.text):
                issue_date = _clean(ds.text)
                break

    ctx = _find(doc, "ApplicableHeaderTradeSettlement") if doc is not None else None
    agreement = _find(doc, "ApplicableHeaderTradeAgreement") if doc is not None else None
    delivery = _find(doc, "ApplicableHeaderTradeDelivery") if doc is not None else None

    currency = _val(ctx, "InvoiceCurrencyCode")
    buyer_ref = _val(agreement, "BuyerReference")
    seller = _find(agreement, "SellerTradeParty")
    buyer = _find(agreement, "BuyerTradeParty")
    is_credit = type_code in ("381", "389", "384")
    due = ""
    prepaid = None
    for pm in (_find_all(ctx, "SpecifiedTradePaymentTerms") if ctx is not None else []):
        d = _val(pm, "DueDateDateTime", "DateTimeString") or _val(pm, "DueDateDateTime")
        if d and not due:
            due = d
        p = _dec(_val(pm, "TotalPrepaidAmount"))
        if p is not None:
            prepaid = (prepaid or ZERO) + p
    if prepaid is None:
        p = _dec(_val(ctx, "TotalPrepaidAmount"))
        prepaid = p if p is not None else ZERO

    iban = _val(ctx, "PayeePartyCreditorFinancialAccount", "IBANID")
    if not iban:
        iban = _val(ctx, "PayeeSpecifiedCreditorFinancialInstitution",
                    "BICID") and "" or ""
    if not iban:
        for node in _iter_local(ctx if ctx is not None else root, "IBANID"):
            iban = _clean(node.text)
            if iban:
                break

    lines = []
    if doc is not None:
        for idx, li in enumerate(_find_all(doc, "IncludedSupplyChainTradeLineItem"), 1):
            product = _find(li, "SpecifiedTradeProduct")
            name = _val(product, "Name")
            if not name:
                for nm in _iter_local(product if product is not None else li, "Name"):
                    name = _clean(nm.text)
                    if name:
                        break
            lid = _val(li, "AssociatedDocumentLineDocument", "LineID") or str(idx)
            qty = _dec(_val(li, "SpecifiedLineTradeDelivery", "BilledQuantity"))
            price_node = _find(li, "SpecifiedLineTradeAgreement", "NetPriceProductTradePrice")
            price = _dec(_val(price_node, "ChargeAmount")) if price_node is not None else None
            gross = _dec(_val(li, "SpecifiedLineTradeAgreement",
                              "GrossPriceProductTradePrice", "ChargeAmount")) \
                if li is not None else None
            basis_qty = _dec(_val(price_node, "BasisQuantity")) if price_node is not None else None
            if basis_qty and basis_qty != ZERO and price is not None:
                price = price / basis_qty
            settle = _find(li, "SpecifiedLineTradeSettlement")
            rate = _dec(_val(settle, "ApplicableTradeTax", "RateApplicablePercent"))
            # EN 16931 CII: BT-131 lives at
            # SpecifiedLineTradeSettlement/SpecifiedTradeSettlementLineMonetarySummation/LineTotalAmount
            total = _dec(_val(settle, "SpecifiedTradeSettlementLineMonetarySummation",
                              "LineTotalAmount"))
            if total is None:
                total = _dec(_val(settle, "LineTotalAmount"))
            line_allow = ZERO
            line_charge = ZERO
            if settle is not None:
                for ac in _find_all(settle, "SpecifiedTradeAllowanceCharge"):
                    amt = _dec(_val(ac, "ActualAmount"))
                    if amt is None:
                        continue
                    ind = _val(ac, "ChargeIndicator", "Indicator").lower()
                    if ind == "true":
                        line_charge += amt
                    else:
                        line_allow += amt
            lines.append({
                "id": _clean(lid),
                "name": name,
                "quantity": _money(qty) if qty is not None else None,
                "unit_price": _money(price) if price is not None else None,
                "gross_price": _money(gross) if gross is not None else None,
                "tax_rate": _money(rate) if rate is not None else None,
                "line_total": _money(total),
                "_qty": qty, "_price": price, "_rate": rate, "_total": total,
                "_allowance": line_allow, "_charge": line_charge,
            })

    tax_breakdown = []
    if ctx is not None:
        for tr in _find_all(ctx, "ApplicableTradeTax"):
            cat = _val(tr, "CategoryCode")
            if not cat:
                continue
            tax_breakdown.append({
                "category": cat.upper(),
                "rate": _money(_dec(_val(tr, "RateApplicablePercent"))),
                "basis": _money(_dec(_val(tr, "BasisAmount"))),
                "amount": _money(_dec(_val(tr, "CalculatedAmount"))),
                "_basis": _dec(_val(tr, "BasisAmount")),
                "_amount": _dec(_val(tr, "CalculatedAmount")),
                "_rate": _dec(_val(tr, "RateApplicablePercent")),
            })

    summ = _find(ctx, "SpecifiedTradeSettlementHeaderMonetarySummation") if ctx is not None else None

    def s(key):
        return _dec(_val(summ, key)) if summ is not None else None

    line_total = s("LineTotalAmount")
    allowance = s("AllowanceTotalAmount") or ZERO
    charge = s("ChargeTotalAmount") or ZERO
    tax_basis = s("TaxBasisTotalAmount")
    tax_total = s("TaxTotalAmount")
    grand = s("GrandTotalAmount")
    summ_prepaid = s("TotalPrepaidAmount")
    if summ_prepaid is not None:
        prepaid = summ_prepaid
    rounding = s("RoundingAmount") or ZERO
    due_payable = s("DuePayableAmount")
    if due_payable is None:
        due_payable = s("TotalAmountWithoutVAT")

    inv.update({
        "invoice_number": _clean(num),
        "issue_date": _clean(issue_date),
        "due_date": _clean(due),
        "type_code": _clean(type_code),
        "currency": _clean(currency).upper(),
        "buyer_reference": _clean(buyer_ref),
        "seller": dict(_party_address(seller), name=_party_name(seller),
                       vat_id=_party_vat(seller)),
        "buyer": dict(_party_address(buyer), name=_party_name(buyer),
                      vat_id=_party_vat(buyer)),
        "iban": _clean(iban).replace(" ", "").upper(),
        "line_items": lines,
        "tax_breakdown": tax_breakdown,
        "totals": {
            "line_total": _money(line_total),
            "allowance_total": _money(allowance),
            "charge_total": _money(charge),
            "tax_basis": _money(tax_basis),
            "tax_total": _money(tax_total),
            "grand_total": _money(grand),
            "prepaid": _money(prepaid),
            "rounding": _money(rounding),
            "due_payable": _money(due_payable),
            "_line_total": line_total,
            "_allowance": allowance,
            "_charge": charge,
            "_tax_basis": tax_basis,
            "_tax_total": tax_total,
            "_grand": grand,
            "_prepaid": prepaid,
            "_rounding": rounding,
            "_due": due_payable,
        },
    })
    return inv


def parse_ubl(root) -> Dict[str, Any]:
    inv = {}
    # UBL uses different local names than CII; build small lookup helpers.
    def first(parent, name):
        if parent is None:
            return None
        for c in list(parent):
            if _local(c.tag) == name:
                return c
        return None

    hdr = root
    inv["invoice_number"] = _val(hdr, "ID")
    inv["issue_date"] = _val(hdr, "IssueDate")
    inv["due_date"] = _val(hdr, "DueDate")
    type_code = _val(hdr, "InvoiceTypeCode")
    inv["type_code"] = type_code
    inv["currency"] = _val(hdr, "DocumentCurrencyCode").upper()
    inv["buyer_reference"] = _val(hdr, "BuyerReference")
    pns = root
    seller_el = first(pns, "AccountingSupplierParty")
    buyer_el = first(pns, "AccountingCustomerParty")

    def ubl_party(container):
        p = first(container, "Party") if container is not None else None
        if p is None:
            return {"name": "", "vat_id": "", "country": "", "city": "",
                    "street": "", "postal_code": ""}
        name = (_val(p, "PartyName", "Name") or _val(p, "Name")
                or _val(p, "PartyLegalEntity", "RegistrationName"))
        addr = first(p, "PostalAddress")
        street = _val(addr, "StreetName")
        extra = _val(addr, "AdditionalStreetName")
        if extra:
            street = (street + ", " + extra).strip(", ")
        if not street:
            street = _val(addr, "AddressLine", "Line")
        vat = ""
        for ts in [c for c in list(p) if _local(c.tag) == "PartyTaxScheme"]:
            comp = _val(ts, "CompanyID")
            scheme = _val(ts, "TaxScheme", "ID").upper()
            if comp and scheme in ("VAT", "VA", ""):
                vat = comp
                break
        return {
            "name": _clean(name),
            "vat_id": _clean(vat),
            "country": _val(addr, "Country", "IdentificationCode").upper(),
            "city": _val(addr, "CityName"),
            "street": _clean(street),
            "postal_code": _val(addr, "PostalZone"),
        }

    inv["seller"] = ubl_party(seller_el)
    inv["buyer"] = ubl_party(buyer_el)

    iban = ""
    for pm in _iter_local(root, "PaymentMeans"):
        idn = _find(pm, "PayeeFinancialAccount", "ID")
        if idn is not None and _clean(idn.text):
            iban = _clean(idn.text)
            break
    inv["iban"] = iban.replace(" ", "").upper()

    is_credit = type_code in ("381", "389", "384")
    lines = []
    for idx, li in enumerate([c for c in list(root) if _local(c.tag) == "InvoiceLine"], 1):
        lid = _val(li, "ID") or str(idx)
        name = _val(li, "Item", "Name")
        qty = _dec(_val(li, "InvoicedQuantity"))
        price_node = _find(li, "Price")
        price = _dec(_val(price_node, "PriceAmount")) if price_node is not None else None
        basis_qty = _dec(_val(price_node, "BaseQuantity")) if price_node is not None else None
        gross = _dec(_val(price_node, "AllowanceCharge", "BaseAmount")) \
            if price_node is not None else None
        if basis_qty and basis_qty != ZERO and price is not None:
            price = price / basis_qty
        rate = None
        item = first(li, "Item")
        if item is not None:
            for cls in [c for c in list(item) if _local(c.tag) == "ClassifiedTaxCategory"]:
                rate = _dec(_val(cls, "Percent"))
                if rate is not None:
                    break
        total = _dec(_val(li, "LineExtensionAmount"))
        line_allow = ZERO
        line_charge = ZERO
        for ac in [c for c in list(li) if _local(c.tag) == "AllowanceCharge"]:
            amt = _dec(_val(ac, "Amount"))
            if amt is None:
                continue
            ind = _val(ac, "ChargeIndicator").lower()
            if ind == "true":
                line_charge += amt
            else:
                line_allow += amt
        lines.append({
            "id": _clean(lid),
            "name": _clean(name),
            "quantity": _money(qty),
            "unit_price": _money(price),
            "gross_price": _money(gross),
            "tax_rate": _money(rate),
            "line_total": _money(total),
            "_qty": qty, "_price": price, "_rate": rate, "_total": total,
            "_allowance": line_allow, "_charge": line_charge,
        })
    inv["line_items"] = lines

    tax_breakdown = []
    for tt in [c for c in list(root) if _local(c.tag) == "TaxTotal"]:
        for sub in [c for c in list(tt) if _local(c.tag) == "TaxSubtotal"]:
            cat = _val(sub, "TaxCategory", "ID").upper()
            if not cat:
                continue
            tax_breakdown.append({
                "category": cat,
                "rate": _money(_dec(_val(sub, "TaxCategory", "Percent"))),
                "basis": _money(_dec(_val(sub, "TaxableAmount"))),
                "amount": _money(_dec(_val(sub, "TaxAmount"))),
                "_basis": _dec(_val(sub, "TaxableAmount")),
                "_amount": _dec(_val(sub, "TaxAmount")),
                "_rate": _dec(_val(sub, "TaxCategory", "Percent")),
            })
    inv["tax_breakdown"] = tax_breakdown

    legal = first(root, "LegalMonetaryTotal")
    line_total = _dec(_val(legal, "LineExtensionAmount")) if legal is not None else None
    allowance = (_dec(_val(legal, "AllowanceTotalAmount")) if legal is not None else None) or ZERO
    charge = (_dec(_val(legal, "ChargeTotalAmount")) if legal is not None else None) or ZERO
    tax_basis = _dec(_val(legal, "TaxExclusiveAmount")) if legal is not None else None
    grand = _dec(_val(legal, "TaxInclusiveAmount")) if legal is not None else None
    prepaid = (_dec(_val(legal, "PrepaidAmount")) if legal is not None else None) or ZERO
    rounding = (_dec(_val(legal, "PayableRoundingAmount")) if legal is not None else None) or ZERO
    due_payable = _dec(_val(legal, "PayableAmount")) if legal is not None else None
    tax_total = None
    tt0 = first(root, "TaxTotal")
    if tt0 is not None:
        tax_total = _dec(_val(tt0, "TaxAmount"))
    if tax_total is None and tax_breakdown:
        vals = [t["_amount"] for t in tax_breakdown if t["_amount"] is not None]
        if vals:
            tax_total = sum(vals, ZERO)

    inv["totals"] = {
        "line_total": _money(line_total),
        "allowance_total": _money(allowance),
        "charge_total": _money(charge),
        "tax_basis": _money(tax_basis),
        "tax_total": _money(tax_total),
        "grand_total": _money(grand),
        "prepaid": _money(prepaid),
        "rounding": _money(rounding),
        "due_payable": _money(due_payable),
        "_line_total": line_total,
        "_allowance": allowance,
        "_charge": charge,
        "_tax_basis": tax_basis,
        "_tax_total": tax_total,
        "_grand": grand,
        "_prepaid": prepaid,
        "_rounding": rounding,
        "_due": due_payable,
    }
    return inv


# --------------------------------------------------------------------------- #
# Rule engine
# --------------------------------------------------------------------------- #

class _Rules:
    def __init__(self) -> None:
        self.errors: List[Dict[str, str]] = []
        self.warnings: List[Dict[str, str]] = []
        self.checked = 0
        self.passed = 0

    def check(self, code: str, ok: bool, field: str, message: str,
              severity: str = "error") -> bool:
        self.checked += 1
        if ok:
            self.passed += 1
            return True
        rec = {"code": code, "severity": severity, "field": field, "message": message}
        (self.errors if severity == "error" else self.warnings).append(rec)
        return False

    def warn(self, code: str, field: str, message: str) -> None:
        self.warnings.append({"code": code, "severity": "warning",
                              "field": field, "message": message})


_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{8})$")


def _date_ok(value: str) -> bool:
    if not _DATE_RE.match(value or ""):
        return False
    s = value.replace("-", "")
    if len(s) != 8 or not s.isdigit():
        return False
    y, m, d = int(s[0:4]), int(s[4:6]), int(s[6:8])
    if not (1900 <= y <= 2999 and 1 <= m <= 12 and 1 <= d <= 31):
        return False
    import datetime
    try:
        datetime.date(y, m, d)
    except ValueError:
        return False
    return True


def _apply_rules(inv: Dict[str, Any], r: _Rules, spec_id: str,
                 profile: str, standard: str) -> None:
    seller = inv.get("seller") or {}
    buyer = inv.get("buyer") or {}
    totals = inv.get("totals") or {}
    lines = inv.get("line_items") or []
    breakdown = inv.get("tax_breakdown") or []

    # ---- BR-01 / BR-02 / BR-03 / BR-04 / BR-05 -----------------------------
    r.check("BR-01", bool(spec_id),
            "BT-24 CustomizationID",
            "Specification/Customization identifier (BT-24) is missing —EN 16931 requires it.")
    r.check("BR-02", bool(inv.get("invoice_number")),
            "BT-1 Invoice number",
            "Invoice number (BT-1) is missing.")
    r.check("BR-03", _date_ok(inv.get("issue_date", "")),
            "BT-2 Issue date",
            f"Invoice issue date (BT-2) '{inv.get('issue_date', '')}' is missing or not YYYY-MM-DD / YYYYMMDD.")
    r.check("BR-04", inv.get("type_code", "") in TYPE_CODES,
            "BT-3 Invoice type code",
            f"Invoice type code (BT-3) '{inv.get('type_code', '')}' is not one of 380/381/384/389/751.")
    r.check("BR-05", inv.get("currency", "") in ISO_4217,
            "BT-5 Invoice currency code",
            f"Invoice currency (BT-5) '{inv.get('currency', '')}' is not a valid ISO 4217 code.")

    # ---- BR-06 .. BR-11 ----------------------------------------------------
    r.check("BR-06", bool(seller.get("name")),
            "BT-27 Seller name",
            "Seller trading name (BT-27) is missing.")
    r.check("BR-07", bool(buyer.get("name")),
            "BT-44 Buyer name",
            "Buyer trading name (BT-44) is missing.")
    r.check("BR-08", bool(seller.get("city")) and bool(seller.get("postal_code"))
            and bool(seller.get("street")),
            "BT-35/37/38 Seller address",
            "Seller postal address (BT-35 street, BT-37 city, BT-38 postcode) is incomplete.")
    r.check("BR-09", seller.get("country", "") in ISO_3166_ALPHA2,
            "BT-40 Seller country",
            f"Seller country code (BT-40) '{seller.get('country', '')}' is not a valid ISO 3166-1 alpha-2 code.")
    r.check("BR-10", bool(buyer.get("city")) and bool(buyer.get("postal_code"))
            and bool(buyer.get("street")),
            "BT-50/52/53 Buyer address",
            "Buyer postal address (BT-50 street, BT-52 city, BT-53 postcode) is incomplete.")
    r.check("BR-11", buyer.get("country", "") in ISO_3166_ALPHA2,
            "BT-55 Buyer country",
            f"Buyer country code (BT-55) '{buyer.get('country', '')}' is not a valid ISO 3166-1 alpha-2 code.")

    # ---- BR-12 tax breakdown -----------------------------------------------
    has_tax = bool(breakdown) and all(t.get("_amount") is not None for t in breakdown)
    r.check("BR-12", has_tax,
            "BG-23 VAT breakdown",
            "VAT breakdown (BG-23) is missing or lacks a tax category amount (BT-117).")

    # ---- BR-16 line items --------------------------------------------------
    r.check("BR-16", len(lines) >= 1,
            "BG-25 Invoice line",
            "At least one invoice line (BG-25) is required.")

    # ---- BR-25 line name, BR-27 non-negative price -------------------------
    if lines:
        unnamed = [str(li.get("id") or i) for i, li in enumerate(lines, 1) if not li.get("name")]
        r.check("BR-25", not unnamed,
                "BT-153 Item name",
                "Invoice line(s) " + ", ".join(unnamed[:5]) + " have no item name (BT-153).")
        negative = [str(li.get("id") or i) for i, li in enumerate(lines, 1)
                    if li.get("_price") is not None and li["_price"] < ZERO]
        r.check("BR-27", not negative,
                "BT-146 Item net price",
                "Invoice line(s) " + ", ".join(negative[:5])
                + " carry a negative item net price (BT-146) —use a credit-note type code instead.")
    else:
        r.warn("BR-25", "BT-153 Item name", "No invoice lines: BR-25 / BR-LINE-MATH not applicable.")
        r.warn("BR-27", "BT-146 Item net price", "No invoice lines: BR-27 not applicable.")

    # ---- BR-S-02 seller VAT id --------------------------------------------
    vat = (seller.get("vat_id") or "").replace(" ", "").upper()
    if not vat:
        r.warn("BR-S-02", "BT-31 Seller VAT identifier",
               "Seller VAT/tax identifier (BT-31) is missing —required for standard-rated (S) invoices.")
    else:
        r.check("BR-S-02", bool(VAT_ID_SYNTAX.match(vat)),
                "BT-31 Seller VAT identifier",
                f"Seller VAT identifier (BT-31) '{vat}' does not match the ISO 6523 / EU VAT syntax.")

    # ---- IBAN-01 -----------------------------------------------------------
    iban = (inv.get("iban") or "").replace(" ", "")
    if iban:
        r.check("IBAN-01", iban_valid(iban),
                "BT-84 Payment account identifier",
                f"IBAN '{iban}' fails the ISO 13616 Mod-97 checksum —the payment account is invalid.")
    else:
        r.warn("IBAN-01", "BT-84 Payment account identifier",
               "No IBAN (BT-84) supplied: payment account could not be checksum-verified.")

    # ---- XR-BT-10 ----------------------------------------------------------
    is_xr = "xrechnung" in spec_id.lower() or XH_RECHNUNG_URN.search(spec_id or "")
    if is_xr:
        if not (inv.get("buyer_reference") or "").strip():
            r.check("XR-BT-10", False,
                    "BT-10 Buyer reference",
                    "XRechnung URN detected but Buyer reference / Leitweg-ID (BT-10) is missing.")
        else:
            if not re.match(r"^[0-9A-Za-z\-\.\/\:]{1,46}$", inv["buyer_reference"]):
                r.warn("XR-BT-10", "BT-10 Buyer reference",
                       "Buyer reference (BT-10) contains unusual characters for a Leitweg-ID.")
            r.check("XR-BT-10", True, "BT-10 Buyer reference", "Leitweg-ID present.")
    else:
        r.warn("XR-BT-10", "BT-10 Buyer reference", "Not an XRechnung document —Leitweg-ID check skipped.")

    # ---- Arithmetic: BR-LINE-MATH, BR-CO-10..16 ---------------------------
    bad_lines = []
    for i, li in enumerate(lines, 1):
        q, p, t = li.get("_qty"), li.get("_price"), li.get("_total")
        if q is None or p is None or t is None:
            bad_lines.append(str(li.get("id") or i))
            continue
        expected_line = (q * p) - (li.get("_allowance") or ZERO) + (li.get("_charge") or ZERO)
        if not _eq(_quant(expected_line), _quant(t)):
            bad_lines.append(str(li.get("id") or i))
    if lines:
        r.check("BR-LINE-MATH", not bad_lines,
                "BT-131 Line net amount",
                "Line(s) " + ", ".join(bad_lines[:5])
                + ": quantity x net unit price != line net amount (BT-131).")

        computed = sum((li["_total"] for li in lines if li.get("_total") is not None), ZERO)
        r.check("BR-CO-10", _eq(computed, totals.get("_line_total")),
                "BT-106 Sum of invoice line net amounts",
                f"Sum of line net amounts {_fmt(computed)} != BT-106 {_fmt(totals.get('_line_total'))}.")

    # BR-CO-13: tax basis = line total - allowances + charges
    expect_basis = None
    if totals.get("_line_total") is not None:
        expect_basis = (totals["_line_total"]
                        - (totals.get("_allowance") or ZERO)
                        + (totals.get("_charge") or ZERO))
        r.check("BR-CO-13", _eq(expect_basis, totals.get("_tax_basis")),
                "BT-109 Invoice total without VAT",
                f"Tax basis BT-109 {_fmt(totals.get('_tax_basis'))} != line total - allowances + charges "
                f"({_fmt(expect_basis)}).")

    # BR-CO-14: tax total = sum of breakdown amounts
    if breakdown and all(t.get("_amount") is not None for t in breakdown):
        sum_tax = sum((t["_amount"] for t in breakdown), ZERO)
        r.check("BR-CO-14", _eq(sum_tax, totals.get("_tax_total")),
                "BT-110 Invoice total VAT amount",
                f"Sum of VAT category amounts {_fmt(sum_tax)} != BT-110 {_fmt(totals.get('_tax_total'))}.")
        # Per-category rate check (BR-S-08 style): basis * rate == amount
        for t in breakdown:
            if t.get("_basis") is None or t.get("_rate") is None or t.get("_amount") is None:
                continue
            if t["category"] in ("S", "Z", "AE", "K", "G", "L", "M", "E"):
                rate = t["_rate"] / Decimal(100)
                calc = (t["_basis"] * rate).quantize(Decimal("0.01"))
                if t["category"] == "S" or t["_amount"] != ZERO:
                    if not _eq(calc, t["_amount"], Decimal("0.02")):
                        r.warn("BR-CO-14", f"BT-117 VAT category {t['category']}",
                               f"VAT category {t['category']} @ {_fmt(t['_rate'])}%: "
                               f"basis x rate = {_fmt(calc)} but stated amount is {_fmt(t['_amount'])}.")
        # Category coverage of lines
        line_cats = {str(li.get("tax_rate")) for li in lines if li.get("tax_rate") is not None}
        br_cats = {str(t.get("rate")) for t in breakdown}
        missing = line_cats - br_cats
        if missing:
            r.warn("BR-CO-14", "BG-23 VAT breakdown",
                   "VAT rate(s) " + ", ".join(sorted(missing)) + " used on lines but missing from the VAT breakdown.")

    # BR-CO-15: grand total = tax basis + tax total
    if totals.get("_tax_basis") is not None and totals.get("_tax_total") is not None:
        expect_grand = totals["_tax_basis"] + totals["_tax_total"]
        r.check("BR-CO-15", _eq(expect_grand, totals.get("_grand")),
                "BT-112 Invoice total with VAT",
                f"Grand total BT-112 {_fmt(totals.get('_grand'))} != base {_fmt(totals.get('_tax_basis'))} "
                f"+ VAT {_fmt(totals.get('_tax_total'))} = {_fmt(expect_grand)}.")

    # BR-CO-16: due payable = grand total - prepaid + rounding
    if totals.get("_grand") is not None:
        prepaid = totals.get("_prepaid") or ZERO
        rounding = totals.get("_rounding") or ZERO
        expect_due = totals["_grand"] - prepaid + rounding
        r.check("BR-CO-16", _eq(expect_due, totals.get("_due")),
                "BT-115 Amount due for payment",
                f"Amount due BT-115 {_fmt(totals.get('_due'))} != grand total {_fmt(totals.get('_grand'))} "
                f"- prepaid {_fmt(prepaid)} + rounding {_fmt(rounding)} = {_fmt(expect_due)}.")

    inv["_is_credit"] = inv.get("type_code") in ("381", "389", "384")
    inv["_standard"] = standard
    inv["_profile"] = profile


def _fmt(d: Optional[Decimal]) -> str:
    if d is None:
        return "n/a"
    return str(d.quantize(Decimal("0.01")))


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def _detect_standard(root) -> Tuple[str, str]:
    """Return (standard, profile) from the root element."""
    tag = root.tag if isinstance(root.tag, str) else ""
    local = _local(tag)
    ns = _ns_of(tag)
    if local == CII_ROOT_NS or "crossindustryinvoice" in ns.lower():
        spec = ""
        for node in _iter_local(root, "GuidelineID"):
            spec = _clean(node.text)
            if spec:
                break
        low = spec.lower()
        if "xrechnung" in low:
            return "CII (ZUGFeRD/Factur-X)", "XRechnung CII"
        if "comfort" in low:
            return "CII (ZUGFeRD/Factur-X)", "Factur-X COMFORT"
        if "extended" in low:
            return "CII (ZUGFeRD/Factur-X)", "Factur-X EXTENDED"
        if "basic-wl" in low or "basicwl" in low:
            return "CII (ZUGFeRD/Factur-X)", "Factur-X BASIC WL"
        if "basic" in low:
            return "CII (ZUGFeRD/Factur-X)", "Factur-X BASIC"
        if "minimum" in low:
            return "CII (ZUGFeRD/Factur-X)", "Factur-X MINIMUM"
        return "CII (ZUGFeRD/Factur-X)", "EN 16931 CII"
    if local == UBL_ROOT_NS or "oasis:names:specification:ubl" in ns.lower():
        spec = ""
        for node in _iter_local(root, "CustomizationID"):
            spec = _clean(node.text)
            if spec:
                break
        low = spec.lower()
        if "xrechnung" in low:
            return "UBL 2.1 (XRechnung/Peppol)", "XRechnung 3.0 UBL"
        if "peppol" in low:
            return "UBL 2.1 (XRechnung/Peppol)", "Peppol BIS Billing 3.0"
        return "UBL 2.1 (XRechnung/Peppol)", "UBL 2.1 / EN 16931"
    return "Unknown", "Unknown"


def _err_result(code: str, field: str, message: str, standard: str = "Unknown",
                **extra) -> Dict[str, Any]:
    return {
        "valid": False,
        "score": 0,
        "standard_detected": standard,
        "profile": "Unknown",
        "rules_checked": 1,
        "rules_passed": 0,
        "errors": [{"code": code, "severity": "error", "field": field,
                    "message": message}],
        "warnings": [],
        "parsed_invoice": None,
        "preview_html": "",
        **extra,
    }


def _public_view(inv: Dict[str, Any]) -> Dict[str, Any]:
    """Strip internal helpers (keys starting with '_') for JSON output."""
    lines = []
    for li in inv.get("line_items", []):
        lines.append({k: v for k, v in li.items() if not k.startswith("_")})
    tax = [{k: v for k, v in t.items() if not k.startswith("_")}
           for t in inv.get("tax_breakdown", [])]
    totals = {k: v for k, v in (inv.get("totals") or {}).items() if not k.startswith("_")}
    return {
        "invoice_number": inv.get("invoice_number", ""),
        "issue_date": inv.get("issue_date", ""),
        "due_date": inv.get("due_date", ""),
        "type_code": inv.get("type_code", ""),
        "currency": inv.get("currency", ""),
        "buyer_reference": inv.get("buyer_reference", ""),
        "seller": inv.get("seller", {}),
        "buyer": inv.get("buyer", {}),
        "iban": inv.get("iban", ""),
        "line_items": lines,
        "tax_breakdown": tax,
        "totals": totals,
    }


def validate_document(data: bytes, filename: str = "") -> Dict[str, Any]:
    """Validate a CII / UBL e-invoice XML or a hybrid PDF/A-3 containing one.

    Never raises for malformed input: the problem is reported in ``errors``.
    """
    # --- Security gate 1: size -------------------------------------------
    if data is None or not isinstance(data, (bytes, bytearray)):
        return _err_result("SEC-01", "input", "Input must be raw bytes.")
    raw = bytes(data)
    if len(raw) > MAX_INPUT_BYTES:
        return _err_result(
            "SEC-01", "input",
            f"Payload of {len(raw)} bytes exceeds the {MAX_INPUT_BYTES} byte (5 MB) limit.")
    if not raw.strip():
        return _err_result("SEC-02", "input", "Empty input: no XML or PDF content found.")

    embedded_name = ""

    # --- PDF branch -------------------------------------------------------
    if raw[:5] == b"%PDF-" or raw[:1024].lstrip().startswith(b"%PDF-"):
        try:
            xml_bytes, embedded_name = extract_embedded_xml(raw)
        except Exception as exc:  # pragma: no cover
            return _err_result("FX-PDF-01", "pdf",
                               f"Failed to extract embedded XML from PDF: {exc}")
        if not xml_bytes:
            return _err_result(
                "FX-PDF-01", "pdf",
                "Plain PDF without embedded EN 16931 XML —non-compliant for German/French B2B e-invoicing",
                standard="Plain PDF")
        raw_xml = xml_bytes
        source = "PDF/A-3 hybrid" + (f" ({embedded_name})" if embedded_name else "")
    else:
        raw_xml = raw
        source = filename or "XML"

    # --- Security gate 2: XXE ---------------------------------------------
    probe = raw_xml.lstrip(b"\xef\xbb\xbf \t\r\n")
    upper = probe[:8192].upper()
    if b"<!DOCTYPE" in probe.upper() or b"<!ENTITY" in probe.upper():
        return _err_result(
            "SEC-XXE", "xml",
            "Rejected: the XML contains a DOCTYPE or ENTITY declaration "
            "(XML external entity / XXE attack vector).",
            **({"source": source}))

    # --- Parse -------------------------------------------------------------
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(probe)
    except ET.ParseError as exc:
        return _err_result("SEC-03", "xml", f"XML is not well-formed: {exc}")
    except Exception as exc:  # pragma: no cover
        return _err_result("SEC-03", "xml", f"XML parsing failed: {exc}")

    standard, profile = _detect_standard(root)
    if standard == "Unknown":
        return _err_result(
            "SEC-04", "root",
            f"Unrecognised root element '{_local(root.tag)}' —expected "
            "rsm:CrossIndustryInvoice (CII) or Invoice (UBL 2.1).",
            **({"source": source}))

    try:
        if "CII" in standard:
            inv = parse_cii(root)
        else:
            inv = parse_ubl(root)
    except Exception as exc:  # pragma: no cover
        return _err_result("SEC-05", "invoice", f"Failed to interpret invoice data: {exc}",
                           standard=standard)

    # Specification identifier (BR-01)
    spec_id = ""
    want = ("CustomizationID",) if "UBL" in standard else ("GuidelineID",)
    for node in _iter_local(root, want[0]):
        spec_id = _clean(node.text)
        if spec_id:
            break
    if not spec_id and "CII" in standard:
        for node in _iter_local(root, "CustomizationID"):
            spec_id = _clean(node.text)
            if spec_id:
                break
    if not spec_id and "CII" in standard:
        # EN 16931 CII: BT-24 is ExchangedDocumentContext/
        # GuidelineSpecifiedDocumentContextParameter/ID
        for node in _iter_local(root, "GuidelineSpecifiedDocumentContextParameter"):
            spec_id = _clean(_val(node, "ID"))
            if spec_id:
                break
    if spec_id and "CII" in standard:
        low = spec_id.lower()
        if "xrechnung" in low:
            profile = "XRechnung CII"
        elif "extended" in low:
            profile = "Factur-X EXTENDED"
        elif "comfort" in low:
            profile = "Factur-X COMFORT"
    if spec_id and "UBL" in standard:
        low = spec_id.lower()
        if "xrechnung" in low:
            profile = "XRechnung 3.0 UBL"
        elif "peppol" in low:
            profile = "Peppol BIS Billing 3.0"

    rules = _Rules()
    _apply_rules(inv, rules, spec_id, profile, standard)
    inv["customization_id"] = spec_id
    inv["source"] = source

    public = _public_view(inv)
    try:
        preview = render_invoice_html(public)
    except Exception:  # pragma: no cover - preview must never break validation
        preview = ""

    score = 0
    if rules.checked:
        raw_score = 100.0 * rules.passed / rules.checked
        penalty = 12.0 * min(len(rules.warnings), 3)
        score = int(max(0, min(100, round(raw_score - penalty))))
    valid = not rules.errors

    return {
        "valid": valid,
        "score": score,
        "standard_detected": standard,
        "profile": profile,
        "customization_id": spec_id,
        "source": source,
        "rules_checked": rules.checked,
        "rules_passed": rules.passed,
        "errors": rules.errors,
        "warnings": rules.warnings,
        "parsed_invoice": public,
        "preview_html": preview,
    }


# --------------------------------------------------------------------------- #
# HTML preview
# --------------------------------------------------------------------------- #

def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _fmt_money(v: Any, currency: str = "") -> str:
    d = _dec(v) if not isinstance(v, Decimal) else v
    if d is None:
        return "—"
    cur = _e(currency)
    return f"{cur} {_fmt(d)}".strip()


def _party_html(p: Dict[str, Any]) -> str:
    p = p or {}
    bits = [
        f"<strong>{_e(p.get('name') or '—')}</strong>",
        _e(p.get("street") or ""),
        " ".join(x for x in (_e(p.get("postal_code") or ""), _e(p.get("city") or "")) if x),
        _e(p.get("country") or ""),
        (f"VAT: {_e(p.get('vat_id'))}" if p.get("vat_id") else ""),
    ]
    return "<br>".join(b for b in bits if b)


def render_invoice_html(parsed: Dict[str, Any]) -> str:
    """Render an XSS-safe HTML preview of a normalised invoice dict."""
    if not isinstance(parsed, dict):
        return '<div class="ff-invoice ff-empty">No invoice data.</div>'
    currency = parsed.get("currency") or ""
    totals = parsed.get("totals") or {}
    rows = []
    for li in parsed.get("line_items") or []:
        rate = li.get("tax_rate")
        rows.append(
            "<tr>"
            f"<td>{_e(li.get('id'))}</td>"
            f"<td>{_e(li.get('name'))}</td>"
            f"<td class=\"num\">{_e(li.get('quantity'))}</td>"
            f"<td class=\"num\">{_fmt_money(li.get('unit_price'), currency)}</td>"
            f"<td class=\"num\">{_e(rate) + '%' if rate is not None else '—'}</td>"
            f"<td class=\"num\">{_fmt_money(li.get('line_total'), currency)}</td>"
            "</tr>"
        )
    if not rows:
        rows.append('<tr><td colspan="6" class="ff-empty">No line items</td></tr>')

    tax_rows = []
    for t in parsed.get("tax_breakdown") or []:
        tax_rows.append(
            "<tr>"
            f"<td>{_e(t.get('category'))}</td>"
            f"<td class=\"num\">{_e(t.get('rate')) + '%' if t.get('rate') is not None else '—'}</td>"
            f"<td class=\"num\">{_fmt_money(t.get('basis'), currency)}</td>"
            f"<td class=\"num\">{_fmt_money(t.get('amount'), currency)}</td>"
            "</tr>"
        )

    summary = [
        ("Line total (BT-106)", totals.get("line_total")),
        ("Allowances (BT-107)", totals.get("allowance_total")),
        ("Charges (BT-108)", totals.get("charge_total")),
        ("Total without VAT (BT-109)", totals.get("tax_basis")),
        ("Total VAT (BT-110)", totals.get("tax_total")),
        ("Total with VAT (BT-112)", totals.get("grand_total")),
        ("Prepaid (BT-113)", totals.get("prepaid")),
        ("Amount due (BT-115)", totals.get("due_payable")),
    ]
    sum_rows = "".join(
        f"<tr><th>{_e(label)}</th><td class=\"num\">{_fmt_money(val, currency)}</td></tr>"
        for label, val in summary
    )

    return f"""<div class="ff-invoice">
  <div class="ff-head">
    <div class="ff-from">{_party_html(parsed.get('seller'))}</div>
    <div class="ff-meta">
      <div class="ff-title">INVOICE {_e(parsed.get('invoice_number'))}</div>
      <div>Type: {_e(parsed.get('type_code'))} &nbsp;|&nbsp; Date: {_e(parsed.get('issue_date'))}</div>
      <div>Due: {_e(parsed.get('due_date') or '—')} &nbsp;|&nbsp; Currency: {_e(currency)}</div>
      {f"<div>Buyer reference: {_e(parsed.get('buyer_reference'))}</div>" if parsed.get('buyer_reference') else ""}
    </div>
  </div>
  <div class="ff-billto"><span class="ff-label">Bill to</span>{_party_html(parsed.get('buyer'))}</div>
  <table class="ff-lines">
    <thead><tr><th>#</th><th>Description</th><th class="num">Qty</th>
      <th class="num">Unit price</th><th class="num">VAT %</th><th class="num">Amount</th></tr></thead>
    <tbody>{''.join(rows)}</tbody>
  </table>
  {('<table class="ff-tax"><thead><tr><th>VAT cat.</th><th class="num">Rate</th>'
    '<th class="num">Basis</th><th class="num">VAT</th></tr></thead><tbody>'
    + ''.join(tax_rows) + '</tbody></table>') if tax_rows else ''}
  <table class="ff-totals"><tbody>{sum_rows}</tbody></table>
  {f'<div class="ff-pay">Payment: IBAN {_e(parsed.get("iban"))}</div>' if parsed.get('iban') else ''}
</div>"""


RULES_TOTAL = 24


# --------------------------------------------------------------------------- #
# Self-test
# --------------------------------------------------------------------------- #

if __name__ == "__main__":  # pragma: no cover
    _smoke = """<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
 xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
 xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
 <rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter>
  <ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter>
 </rsm:ExchangedDocumentContext>
 <rsm:ExchangedDocument><ram:ID>INV-1</ram:ID><ram:TypeCode>380</ram:TypeCode>
  <ram:IssueDateTime><udt:DateTimeString format="102">20260115</udt:DateTimeString></ram:IssueDateTime>
 </rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction>
  <ram:IncludedSupplyChainTradeLineItem>
   <ram:AssociatedDocumentLineDocument><ram:LineID>1</ram:LineID></ram:AssociatedDocumentLineDocument>
   <ram:SpecifiedTradeProduct><ram:Name>Widget</ram:Name></ram:SpecifiedTradeProduct>
   <ram:SpecifiedLineTradeAgreement><ram:NetPriceProductTradePrice>
     <ram:ChargeAmount>100.00</ram:ChargeAmount></ram:NetPriceProductTradePrice></ram:SpecifiedLineTradeAgreement>
   <ram:SpecifiedLineTradeDelivery><ram:BilledQuantity unitCode="C62">2</ram:BilledQuantity></ram:SpecifiedLineTradeDelivery>
   <ram:SpecifiedLineTradeSettlement>
    <ram:ApplicableTradeTax><ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>19</ram:RateApplicablePercent></ram:ApplicableTradeTax>
    <ram:SpecifiedTradeSettlementLineMonetarySummation><ram:LineTotalAmount>200.00</ram:LineTotalAmount></ram:SpecifiedTradeSettlementLineMonetarySummation>
   </ram:SpecifiedLineTradeSettlement>
  </ram:IncludedSupplyChainTradeLineItem>
  <ram:ApplicableHeaderTradeAgreement>
   <ram:SellerTradeParty><ram:Name>Seller GmbH</ram:Name>
    <ram:PostalTradeParty><ram:PostalStructuredAddress><ram:LineOne>Main St 1</ram:LineOne>
     <ram:PostcodeCode>10115</ram:PostcodeCode><ram:CityName>Berlin</ram:CityName>
     <ram:CountryID>DE</ram:CountryID></ram:PostalStructuredAddress></ram:PostalTradeParty>
    <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">DE123456789</ram:ID></ram:SpecifiedTaxRegistration>
   </ram:SellerTradeParty>
   <ram:BuyerTradeParty><ram:Name>Buyer SARL</ram:Name>
    <ram:PostalTradeParty><ram:PostalStructuredAddress><ram:LineOne>Rue 2</ram:LineOne>
     <ram:PostcodeCode>75001</ram:PostcodeCode><ram:CityName>Paris</ram:CityName>
     <ram:CountryID>FR</ram:CountryID></ram:PostalStructuredAddress></ram:PostalTradeParty>
   </ram:BuyerTradeParty>
  </ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeSettlement>
   <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
   <ram:PayeePartyCreditorFinancialAccount><ram:IBANID>DE89370400440532013000</ram:IBANID></ram:PayeePartyCreditorFinancialAccount>
   <ram:ApplicableTradeTax><ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode>
    <ram:RateApplicablePercent>19</ram:RateApplicablePercent><ram:BasisAmount>200.00</ram:BasisAmount>
    <ram:CalculatedAmount>38.00</ram:CalculatedAmount></ram:ApplicableTradeTax>
   <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    <ram:LineTotalAmount>200.00</ram:LineTotalAmount><ram:TaxBasisTotalAmount>200.00</ram:TaxBasisTotalAmount>
    <ram:TaxTotalAmount currencyID="EUR">38.00</ram:TaxTotalAmount>
    <ram:GrandTotalAmount>238.00</ram:GrandTotalAmount><ram:DuePayableAmount>238.00</ram:DuePayableAmount>
   </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
  </ram:ApplicableHeaderTradeSettlement>
 </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""
    res = validate_document(_smoke.encode("utf-8"), "smoke.xml")
    print("valid:", res["valid"], "errors:", len(res["errors"]),
          "rules:", res["rules_checked"], "score:", res["score"],
          "standard:", res["standard_detected"])
    print("xxe:", validate_document(b"<!DOCTYPE x [<!ENTITY a 'b'>]><a/>")["errors"][0]["code"])
    print("plain pdf:", validate_document(b"%PDF-1.4\n%%EOF\n")["errors"][0]["code"])

"""FacturFlow HTTP client. Standard library only (Python 3.9+).

Two transport modes:

* Direct   -- ``FacturFlowClient(api_key="YOUR_API_KEY")`` against https://einvoice.ii-x.com
* RapidAPI -- ``FacturFlowClient(rapidapi_key="YOUR_RAPIDAPI_KEY")`` through the RapidAPI gateway

Endpoints used (all JSON unless noted):

    GET  /health                     -> {"status": "ok", "version": ...}
    GET  /api/v1/samples/{name}      -> {"invoice": {...}, "cii_xml": "...", "ubl_xml": "..."}
    POST /api/v1/validate            -> {"valid": bool, "rules_checked": int, "errors": [...]}
    POST /api/v1/generate            -> binary artifact, or {"data_base64": "..."}
    POST /api/v1/extract             -> {"parsed_invoice": {...}, "datev_csv": "EXTF;700;..."}
    POST /api/v1/batch/extract       -> {"batch_id": ..., "items": [...], "merged_datev_csv": ...}
                                        (multipart field "files", or JSON zip_base64 / documents)
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

__all__ = [
    "FacturFlowClient",
    "FacturFlowError",
    "DEFAULT_BASE_URL",
    "DEFAULT_RAPIDAPI_HOST",
    "MAX_UPLOAD_BYTES",
    "MAX_BATCH_UPLOAD_BYTES",
]

DEFAULT_BASE_URL = "https://einvoice.ii-x.com"
DEFAULT_RAPIDAPI_HOST = "facturflow-zugferd-factur-x-api.p.rapidapi.com"
DEFAULT_TIMEOUT = 60.0
FORMATS = ("pdfa3", "cii_xml", "ubl_xml", "xlsx", "datev_csv", "csv")
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_BATCH_UPLOAD_BYTES = 20 * 1024 * 1024
BATCH_EXTENSIONS = (".xml", ".pdf", ".zip")

PathLike = Union[str, "os.PathLike[str]", Path]


class FacturFlowError(Exception):
    """Raised for any non-2xx API response, transport failure or bad input.

    Attributes:
        status_code: HTTP status code, or 0 for transport / client-side errors.
        detail: Human readable explanation (server ``detail`` when available).
        payload: Parsed JSON error body when the server returned one.
    """

    def __init__(self, status_code: int, detail: str, payload: Optional[Any] = None) -> None:
        self.status_code = int(status_code)
        self.detail = str(detail)
        self.payload = payload
        super().__init__(f"HTTP {self.status_code}: {self.detail}" if self.status_code else self.detail)

    def to_dict(self) -> Dict[str, Any]:
        return {"status_code": self.status_code, "detail": self.detail}


def _multipart(field: str, filename: str, content: bytes) -> "tuple[bytes, str]":
    boundary = "----facturflow" + uuid.uuid4().hex
    safe_name = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{safe_name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + content + tail, f"multipart/form-data; boundary={boundary}"


def _multipart_many(field: str, files: List[Tuple[str, bytes]]) -> "tuple[bytes, str]":
    """Build a multipart/form-data body with several files under the same field name."""
    if not files:
        raise FacturFlowError(0, "No documents to send")
    boundary = "----facturflow" + uuid.uuid4().hex
    chunks: List[bytes] = []
    for filename, content in files:
        safe_name = str(filename or "document.bin").replace('"', "_").replace("\r", "_").replace("\n", "_")
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field}"; filename="{safe_name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _batch_query(include_excel: bool, only_valid_in_exports: bool) -> str:
    return "?" + urllib.parse.urlencode(
        {
            "include_excel": "true" if include_excel else "false",
            "only_valid_in_exports": "true" if only_valid_in_exports else "false",
        }
    )


def _is_xml_payload(data: bytes) -> bool:
    head = data.lstrip(b"\xef\xbb\xbf \t\r\n")[:5].lower()
    return head.startswith(b"<?xml") or head.startswith(b"<rsm") or head.startswith(b"<inv")


class FacturFlowClient:
    """Thin, dependency-free client for the FacturFlow e-invoice API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        rapidapi_key: Optional[str] = None,
        rapidapi_host: str = DEFAULT_RAPIDAPI_HOST,
        timeout: float = DEFAULT_TIMEOUT,
        proxy: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        api_key = api_key if api_key is not None else os.environ.get("FACTURFLOW_API_KEY")
        rapidapi_key = rapidapi_key if rapidapi_key is not None else os.environ.get("RAPIDAPI_KEY")
        rapidapi_host = rapidapi_host or DEFAULT_RAPIDAPI_HOST

        if api_key and rapidapi_key:
            raise ValueError("Pass either api_key (direct) or rapidapi_key (marketplace), not both")

        self.api_key = api_key or None
        self.rapidapi_key = rapidapi_key or None
        self.rapidapi_host = rapidapi_host
        self.mode = "rapidapi" if self.rapidapi_key else "direct"
        if self.mode == "rapidapi":
            default = base_url or f"https://{self.rapidapi_host}"
        else:
            default = base_url or os.environ.get("FACTURFLOW_BASE_URL") or DEFAULT_BASE_URL
        self.base_url = default.rstrip("/")
        self.timeout = float(timeout)
        self.user_agent = user_agent or "facturflow-python/1.1.0"

        handlers: List[Any] = []
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        self._opener = urllib.request.build_opener(*handlers)

    # ------------------------------------------------------------------ core
    def __repr__(self) -> str:
        return f"FacturFlowClient(mode={self.mode!r}, base_url={self.base_url!r})"

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        if self.rapidapi_key:
            headers["X-RapidAPI-Key"] = self.rapidapi_key
            headers["X-RapidAPI-Host"] = self.rapidapi_host
        elif self.api_key:
            headers["X-API-Key"] = self.api_key
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[bytes] = None,
        content_type: Optional[str] = None,
        raw: bool = False,
    ) -> Any:
        url = self.base_url + path
        headers = self._headers({"Content-Type": content_type} if content_type else None)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                status = resp.status
                payload = resp.read()
                resp_headers = dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            payload = exc.read() if hasattr(exc, "read") else b""
            raise self._error_from_body(exc.code, payload) from None
        except urllib.error.URLError as exc:
            raise FacturFlowError(0, f"Cannot reach {url}: {exc.reason}") from None
        except (TimeoutError, OSError) as exc:
            raise FacturFlowError(0, f"Network error calling {url}: {exc}") from None

        if raw:
            return {"status": status, "content": payload, "headers": resp_headers}
        if not payload:
            return {}
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise FacturFlowError(status, "Server returned a non-JSON body") from None

    @staticmethod
    def _error_from_body(status: int, payload: bytes) -> FacturFlowError:
        detail: Any = payload[:400].decode("utf-8", "replace")
        parsed: Any = None
        try:
            parsed = json.loads(payload.decode("utf-8"))
            if isinstance(parsed, dict):
                detail = parsed.get("detail") or parsed.get("message") or detail
                if not isinstance(detail, str):
                    detail = json.dumps(detail)
        except (UnicodeDecodeError, ValueError):
            pass
        return FacturFlowError(status, str(detail), parsed)

    def _upload(self, path: str, data: bytes, filename: str) -> Dict[str, Any]:
        if not data:
            raise FacturFlowError(0, "Empty document: nothing to send")
        if len(data) > MAX_UPLOAD_BYTES:
            raise FacturFlowError(413, f"Payload of {len(data)} bytes exceeds the 5 MB limit")
        body, ctype = _multipart("file", filename, data)
        return self._request("POST", path, body, ctype)

    def _send_document(self, path: str, data: bytes, filename: str) -> Dict[str, Any]:
        """Send XML as JSON ``{"xml": ...}`` and PDFs as multipart (both are accepted)."""
        if _is_xml_payload(data):
            return self._request("POST", path, json.dumps({"xml": data.decode("utf-8")}).encode("utf-8"),
                                 "application/json")
        return self._upload(path, data, filename or "invoice.pdf")

    # ------------------------------------------------------------------- API
    def health(self) -> Dict[str, Any]:
        """Return service status: ``{"status": "ok", "version": "1.0.0", ...}``."""
        return self._request("GET", "/health")

    def get_sample(self, country: str = "de") -> Dict[str, Any]:
        """Fetch a ready-to-validate sample invoice (``de`` ZUGFeRD or ``fr`` Factur-X)."""
        key = (country or "de").strip().lower()
        return self._request("GET", "/api/v1/samples/" + urllib.parse.quote(key, safe=""))

    def validate_xml(self, xml_str: str) -> Dict[str, Any]:
        """Validate an XML string (CII / ZUGFeRD / Factur-X / UBL / XRechnung)."""
        if not isinstance(xml_str, str) or not xml_str.strip():
            raise FacturFlowError(0, "xml_str must be a non-empty string")
        body = json.dumps({"xml": xml_str}).encode("utf-8")
        return self._request("POST", "/api/v1/validate", body, "application/json")

    def validate_file(self, path: PathLike) -> Dict[str, Any]:
        """Validate an XML or hybrid PDF/A-3 file on disk."""
        p = Path(path)
        try:
            data = p.read_bytes()
        except OSError as exc:
            raise FacturFlowError(0, f"Cannot read {p}: {exc}") from None
        return self._send_document("/api/v1/validate", data, p.name)

    def generate(
        self,
        invoice_dict: Dict[str, Any],
        fmt: str = "pdfa3",
        return_base64: bool = False,
    ) -> Union[Dict[str, Any], bytes]:
        """Generate an artifact from invoice JSON.

        ``fmt`` is one of ``pdfa3``, ``cii_xml``, ``ubl_xml``, ``xlsx``, ``datev_csv``, ``csv``.

        Returns raw ``bytes`` when ``return_base64`` is False (default), otherwise a dict
        ``{"filename", "content_type", "data_base64"}``.
        """
        fmt = (fmt or "pdfa3").strip().lower()
        if fmt not in FORMATS:
            raise FacturFlowError(422, f"Unsupported format {fmt!r}; use one of {', '.join(FORMATS)}")
        if not isinstance(invoice_dict, dict):
            raise FacturFlowError(0, "invoice_dict must be a dict")
        payload = {"invoice": invoice_dict, "format": fmt, "return_base64": bool(return_base64)}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if return_base64:
            return self._request("POST", "/api/v1/generate", body, "application/json")
        result = self._request("POST", "/api/v1/generate", body, "application/json", raw=True)
        return result["content"]

    def extract_xml(self, xml_str: str) -> Dict[str, Any]:
        """Extract normalized JSON, accounting CSV and DATEV EXTF CSV from XML."""
        if not isinstance(xml_str, str) or not xml_str.strip():
            raise FacturFlowError(0, "xml_str must be a non-empty string")
        body = json.dumps({"xml": xml_str}).encode("utf-8")
        return self._request("POST", "/api/v1/extract", body, "application/json")

    def extract_file(self, path: PathLike) -> Dict[str, Any]:
        """Extract from an XML or hybrid PDF/A-3 file on disk."""
        p = Path(path)
        try:
            data = p.read_bytes()
        except OSError as exc:
            raise FacturFlowError(0, f"Cannot read {p}: {exc}") from None
        return self._send_document("/api/v1/extract", data, p.name)

    # ---------------------------------------------------------------- batch
    def batch_extract_files(
        self,
        paths: Sequence[PathLike],
        *,
        include_excel: bool = True,
        only_valid_in_exports: bool = True,
    ) -> Dict[str, Any]:
        """Extract many invoices in one request (``.xml``, ``.pdf`` or ``.zip``).

        Uploads every file as multipart field ``"files"`` to ``POST /api/v1/batch/extract``
        with ``?include_excel=...&only_valid_in_exports=...``. The combined payload must stay
        within ``MAX_BATCH_UPLOAD_BYTES`` (20 MB).

        Returns the batch response: ``batch_id``, ``total_files``, ``valid_count``,
        ``invalid_count``, ``exported_count``, ``skipped_files``, ``totals_by_currency``,
        ``items``, ``merged_datev_csv``, ``merged_accounting_csv``, ``merged_excel_filename``
        and ``merged_excel_base64``.
        """
        if isinstance(paths, (str, os.PathLike)):
            paths = [paths]
        files: List[Tuple[str, bytes]] = []
        total = 0
        for raw in paths or []:
            p = Path(raw)
            if p.suffix.lower() not in BATCH_EXTENSIONS:
                raise FacturFlowError(0, f"Unsupported batch file {p.name!r}; use .xml, .pdf or .zip")
            try:
                data = p.read_bytes()
            except OSError as exc:
                raise FacturFlowError(0, f"Cannot read {p}: {exc}") from None
            if not data:
                raise FacturFlowError(0, f"Empty document: {p.name}")
            total += len(data)
            files.append((p.name, data))
        if not files:
            raise FacturFlowError(0, "Provide at least one .xml, .pdf or .zip file")
        if total > MAX_BATCH_UPLOAD_BYTES:
            raise FacturFlowError(
                413,
                f"Batch payload of {total} bytes exceeds the 20 MB limit ({MAX_BATCH_UPLOAD_BYTES} bytes)",
            )
        body, ctype = _multipart_many("files", files)
        query = _batch_query(include_excel, only_valid_in_exports)
        return self._request("POST", "/api/v1/batch/extract" + query, body, ctype)

    def batch_extract_zip(
        self,
        zip_path: PathLike,
        *,
        include_excel: bool = True,
        only_valid_in_exports: bool = True,
    ) -> Dict[str, Any]:
        """Extract every invoice inside a ZIP archive (one multipart upload)."""
        p = Path(zip_path)
        if p.suffix.lower() != ".zip":
            raise FacturFlowError(0, f"{p.name!r} is not a .zip archive")
        return self.batch_extract_files(
            [p], include_excel=include_excel, only_valid_in_exports=only_valid_in_exports
        )

    def batch_extract_documents(
        self,
        documents: List[Dict[str, Any]],
        *,
        include_excel: bool = True,
        only_valid_in_exports: bool = True,
    ) -> Dict[str, Any]:
        """Extract in-memory documents via JSON.

        Each entry is ``{"filename": "a.xml", "xml": "..."}`` or
        ``{"filename": "b.pdf", "pdf_base64": "..."}``. Also accepts a single
        ``{"zip_base64": "..."}`` payload.
        """
        if isinstance(documents, dict):
            documents = [documents]
        if not isinstance(documents, list) or not documents:
            raise FacturFlowError(0, "documents must be a non-empty list of objects")
        cleaned: List[Dict[str, Any]] = []
        for idx, doc in enumerate(documents):
            if not isinstance(doc, dict):
                raise FacturFlowError(0, f"documents[{idx}] must be an object")
            if "zip_base64" in doc:
                cleaned.append(doc)
            elif isinstance(doc.get("xml"), str) and doc["xml"].strip():
                cleaned.append(doc)
            elif isinstance(doc.get("pdf_base64"), str) and doc["pdf_base64"].strip():
                cleaned.append(doc)
            else:
                raise FacturFlowError(0, f"documents[{idx}] needs an 'xml' or 'pdf_base64' string")
        if len(cleaned) == 1 and "zip_base64" in cleaned[0]:
            payload = dict(cleaned[0])
        else:
            payload = {"documents": cleaned}
        payload["include_excel"] = bool(include_excel)
        payload["only_valid_in_exports"] = bool(only_valid_in_exports)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return self._request("POST", "/api/v1/batch/extract", body, "application/json")

    # -------------------------------------------------------------- helpers
    @staticmethod
    def decode_base64(data_base64: str) -> bytes:
        """Decode a ``data_base64`` value, tolerating ``data:`` URL prefixes."""
        raw = data_base64.split(",", 1)[-1] if data_base64.startswith("data:") else data_base64
        try:
            return base64.b64decode(raw, validate=False)
        except (binascii.Error, ValueError) as exc:
            raise FacturFlowError(0, f"Invalid base64 payload: {exc}") from None

    def save_generated(self, invoice_dict: Dict[str, Any], fmt: str, path: PathLike) -> Path:
        """Generate ``fmt`` and write the artifact to ``path``; returns the path."""
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(self.generate(invoice_dict, fmt=fmt))  # type: ignore[arg-type]
        return out

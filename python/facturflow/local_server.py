"""Self-hosted zero-dependency HTTP server for the MIT EN 16931 validation engine.

Run directly::

    facturflow serve --host 127.0.0.1 --port 8090
    python -m facturflow.local_server --host 127.0.0.1 --port 8090

Endpoints:
  * ``GET  /health``          -> engine status, version, MIT license metadata
  * ``POST /api/v1/validate`` -> validate EN 16931 / ZUGFeRD 2.3 / Factur-X /
                                 XRechnung 3.0 XML or hybrid PDF/A-3 strictly
                                 in memory with zero external network calls.

Accepts ``application/json`` (``{"xml": "..."}``, ``{"content": "..."}``, or
``{"pdf_base64": "..."}``), ``multipart/form-data`` (field ``file``), or raw
XML / PDF bytes. Enforces a 5 MB input cap before parsing.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from . import __version__
from .validator import MAX_INPUT_BYTES, validate_document


def _parse_multipart_file(body: bytes, content_type: str) -> Tuple[Optional[bytes], str]:
    """Minimal RFC 7578 multipart/form-data parser (zero external deps)."""
    m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type, re.I)
    if not m:
        return None, ""
    boundary = (m.group(1) or m.group(2)).encode("latin-1")
    delim = b"--" + boundary
    parts = body.split(delim)
    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        elif part.startswith(b"\n"):
            part = part[1:]
        sep = b"\r\n\r\n"
        idx = part.find(sep)
        if idx == -1:
            sep = b"\n\n"
            idx = part.find(sep)
        if idx == -1:
            continue
        raw_headers = part[:idx].decode("utf-8", "replace")
        content = part[idx + len(sep):]
        if content.endswith(b"\r\n"):
            content = content[:-2]
        elif content.endswith(b"\n"):
            content = content[:-1]
        if 'name="file"' in raw_headers or "filename=" in raw_headers:
            fn_m = re.search(r'filename="([^"]*)"', raw_headers)
            fname = fn_m.group(1) if fn_m else "upload.bin"
            return content, fname
    return None, ""


def _extract_payload(body: bytes, content_type: str) -> Tuple[Optional[bytes], str, Optional[str]]:
    """Return ``(doc_bytes, filename, error_detail)`` from an HTTP request body."""
    ctype = (content_type or "").lower()
    if not body:
        return None, "", "Request body is empty."
    if len(body) > MAX_INPUT_BYTES:
        return None, "", f"Payload exceeds {MAX_INPUT_BYTES} byte limit."

    if "multipart/form-data" in ctype:
        data, fname = _parse_multipart_file(body, content_type)
        if data is None:
            return None, "", "Multipart form-data must include a 'file' field."
        return data, fname, None

    if "application/json" in ctype or body.lstrip().startswith(b"{"):
        try:
            obj = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            return None, "", f"Invalid JSON body: {exc}"
        if not isinstance(obj, dict):
            return None, "", "JSON body must be an object."
        fname = str(obj.get("filename") or "invoice.xml")
        if obj.get("pdf_base64"):
            try:
                raw = base64.b64decode(str(obj["pdf_base64"]), validate=True)
            except Exception as exc:  # noqa: BLE001
                return None, "", f"Invalid pdf_base64: {exc}"
            return raw, (fname if fname.lower().endswith(".pdf") else "invoice.pdf"), None
        xml_text = obj.get("xml") if obj.get("xml") is not None else obj.get("content")
        if xml_text is not None:
            return str(xml_text).encode("utf-8"), fname, None
        return None, "", "JSON body must provide 'xml', 'content', or 'pdf_base64'."

    # Raw XML or PDF bytes
    if body.lstrip().startswith(b"%PDF-"):
        return body, "invoice.pdf", None
    return body, "invoice.xml", None


class FacturFlowLocalHandler(BaseHTTPRequestHandler):
    """HTTP handler for the self-hosted MIT FacturFlow validation engine."""

    server_version = f"FacturFlowOpenCore/{__version__}"

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover
        sys.stderr.write(f"[facturflow-serve] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-FacturFlow-Mode", "self-hosted-mit")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path in ("/", "/health"):
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "engine": "facturflow-open-core",
                    "version": __version__,
                    "license": "MIT",
                    "mode": "self-hosted",
                    "network_calls": False,
                    "endpoints": ["/health", "/api/v1/validate"],
                },
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"detail": f"Not found: {path}"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/")
        if path not in ("/api/v1/validate", "/validate"):
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": f"Not found: {path}"})
            return

        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len) if raw_len is not None else 0
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid Content-Length header."})
            return
        if length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Request body is empty."})
            return
        # Allow small multipart/JSON overhead above the 5 MB raw document limit.
        if length > MAX_INPUT_BYTES + 2 * 1024 * 1024:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"detail": f"Payload exceeds maximum allowed size ({MAX_INPUT_BYTES} bytes)."},
            )
            return

        body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type") or ""
        doc_bytes, fname, err = _extract_payload(body, content_type)
        if err or doc_bytes is None:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"detail": err or "Invalid payload."})
            return

        result = validate_document(doc_bytes, filename=fname)
        self._send_json(HTTPStatus.OK, result)


def create_server(host: str = "127.0.0.1", port: int = 8090) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer instance."""
    return ThreadingHTTPServer((host, port), FacturFlowLocalHandler)


def serve(host: str = "127.0.0.1", port: int = 8090) -> int:
    """Run the self-hosted MIT EN 16931 validation server until interrupted."""
    httpd = create_server(host=host, port=port)
    bind_host, bind_port = httpd.server_address[:2]
    sys.stderr.write(
        f"FacturFlow Open-Core Validator v{__version__} (MIT, self-hosted, zero external calls) "
        f"listening on http://{bind_host}:{bind_port}\n"
    )
    sys.stderr.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="facturflow-serve",
        description="Run the MIT-licensed self-hosted FacturFlow EN 16931 validation HTTP server.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8090, help="Bind port (default 8090)")
    args = parser.parse_args(argv)
    return serve(host=args.host, port=args.port)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

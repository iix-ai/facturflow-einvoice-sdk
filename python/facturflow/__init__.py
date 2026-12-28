"""FacturFlow e-invoice SDK: EN 16931, ZUGFeRD 2.3, Factur-X, XRechnung 3.0, DATEV EXTF.

Zero runtime dependencies. Python 3.9+ standard library only.

Quick start::

    from facturflow import FacturFlowClient

    ff = FacturFlowClient(api_key="YOUR_API_KEY")         # direct API
    ff = FacturFlowClient(rapidapi_key="YOUR_RAPIDAPI_KEY")  # RapidAPI marketplace
    print(ff.health())
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

__version__ = "1.3.0"
__all__ = [
    "FacturFlowClient",
    "FacturFlowError",
    "validate_document",
    "render_invoice_html",
    "extract_embedded_xml",
    "__version__",
]

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .client import FacturFlowClient, FacturFlowError
    from .validator import extract_embedded_xml, render_invoice_html, validate_document


def __getattr__(name: str) -> Any:
    """Lazily resolve public names so ``import facturflow`` stays cheap."""
    if name in ("FacturFlowClient", "FacturFlowError"):
        from . import client as _client

        return getattr(_client, name)
    if name in ("validate_document", "render_invoice_html", "extract_embedded_xml"):
        from . import validator as _validator

        return getattr(_validator, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

"""Office document conversion (PPTX -> PDF) behind a small interface."""

from app.convert.base import (
    UNAVAILABLE_MESSAGE,
    ConversionError,
    ConversionFailed,
    ConversionUnavailable,
    Converter,
    get_converter,
    register_converter,
    unregister_converter,
)
from app.convert.soffice import SofficeConverter

register_converter("soffice", SofficeConverter.from_settings)

__all__ = [
    "UNAVAILABLE_MESSAGE",
    "ConversionError",
    "ConversionFailed",
    "ConversionUnavailable",
    "Converter",
    "SofficeConverter",
    "get_converter",
    "register_converter",
    "unregister_converter",
]

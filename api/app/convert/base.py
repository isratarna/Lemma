"""Converter interface and registry.

A converter turns one office file into a PDF. ``get_converter(settings)`` picks one by
``PPTX_CONVERTER`` (default ``soffice``). Tests register fakes with ``register_converter``.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from app.config import Settings

UNAVAILABLE_MESSAGE = "PPTX conversion unavailable on this server"


class ConversionFailed(Exception):
    """Base class: the file could not be turned into a PDF. Retrying won't help."""


class ConversionUnavailable(ConversionFailed):
    """No converter on this machine (e.g. LibreOffice is not installed)."""


class ConversionError(ConversionFailed):
    """The converter ran but produced no usable PDF (corrupt file, timeout, crash)."""


class Converter(Protocol):
    name: str

    def convert_to_pdf(self, source: Path, out_dir: Path, *, timeout: float) -> Path:
        """Write a PDF of ``source`` into ``out_dir`` and return its path.

        Raises ``ConversionUnavailable`` or ``ConversionError``.
        """
        ...


ConverterFactory = Callable[[Settings], Converter]
_REGISTRY: dict[str, ConverterFactory] = {}


def register_converter(name: str, factory: ConverterFactory) -> None:
    _REGISTRY[name] = factory


def unregister_converter(name: str) -> None:
    _REGISTRY.pop(name, None)


def get_converter(settings: Settings) -> Converter:
    factory = _REGISTRY.get(settings.pptx_converter)
    if factory is None:
        raise ConversionUnavailable(
            f"{UNAVAILABLE_MESSAGE} (unknown PPTX_CONVERTER {settings.pptx_converter!r})"
        )
    return factory(settings)

from typing import Dict

from ..engine import ParserEngine
from .base import BaseExtractor
from .go import GoExtractor
from .python import PythonExtractor
from .typescript import TypeScriptExtractor


def build_extractors(engine: ParserEngine) -> Dict[str, BaseExtractor]:
    ts = TypeScriptExtractor(engine)
    return {
        "python": PythonExtractor(engine),
        "typescript": ts,
        "tsx": ts,
        "javascript": ts,
        "go": GoExtractor(engine),
    }


__all__ = ["BaseExtractor", "GoExtractor", "PythonExtractor", "TypeScriptExtractor", "build_extractors"]

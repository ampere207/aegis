"""Tree-sitter parsing and the semantic entity model shared by every extractor."""
import hashlib
import os
from typing import Any, Dict, List, Optional

import tree_sitter_go as tsgo
import tree_sitter_javascript as tsjavascript
import tree_sitter_python as tspython
import tree_sitter_typescript as tstypescript
from pydantic import BaseModel, Field
from tree_sitter import Language, Parser

# Bump whenever extractor output changes so cached file snapshots are re-extracted.
EXTRACTOR_VERSION = "2"


class EntityType:
    API_ROUTE = "api_route"
    FUNCTION = "function"
    CLASS = "class"
    SERVICE_CALL = "service_call"
    DATABASE_OPERATION = "database_operation"
    SENSITIVE_OPERATION = "sensitive_operation"
    SECURITY_CONTROL = "security_control"
    SECURITY_ISSUE = "security_issue"
    SECRET = "secret"
    LOGIC_BLOCK = "logic_block"

    # Entities that represent a single call site inside a function or route.
    CALL_SITES = {SERVICE_CALL, DATABASE_OPERATION, SENSITIVE_OPERATION, SECURITY_CONTROL, SECURITY_ISSUE}
    # Entities that can contain call sites.
    CONTAINERS = {API_ROUTE, FUNCTION}
    SINKS = {DATABASE_OPERATION, SENSITIVE_OPERATION}


def make_entity_id(file_path: str, type_: str, name: str, line_start: int, line_end: int) -> str:
    raw = f"{file_path}|{type_}|{name}|{line_start}|{line_end}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:16]


class SemanticEntity(BaseModel):
    id: str = ""
    name: str
    type: str
    file_path: str
    line_start: int
    line_end: int
    metadata: Dict[str, Any] = Field(default_factory=dict)

    def model_post_init(self, __context: Any) -> None:
        if not self.id:
            self.id = make_entity_id(self.file_path, self.type, self.name, self.line_start, self.line_end)


class CallSite(BaseModel):
    """A call expression, used to build the call graph (`callee` is the full callee text)."""
    file_path: str
    line: int
    callee: str


class ExtractionResult(BaseModel):
    entities: List[SemanticEntity] = Field(default_factory=list)
    calls: List[CallSite] = Field(default_factory=list)


_EXTENSIONS = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
}


class ParserEngine:
    def __init__(self):
        self.languages = {
            "python": Language(tspython.language()),
            "javascript": Language(tsjavascript.language()),
            "typescript": Language(tstypescript.language_typescript()),
            "tsx": Language(tstypescript.language_tsx()),
            "go": Language(tsgo.language()),
        }
        self._parsers: Dict[str, Parser] = {}

    @staticmethod
    def get_language(file_extension: str) -> Optional[str]:
        return _EXTENSIONS.get(file_extension.lower())

    def language_for_path(self, file_path: str) -> Optional[str]:
        if file_path.endswith(".d.ts"):
            return None
        return self.get_language(os.path.splitext(file_path)[1])

    def _parser(self, lang_name: str) -> Parser:
        parser = self._parsers.get(lang_name)
        if parser is None:
            parser = Parser()
            parser.language = self.languages[lang_name]
            self._parsers[lang_name] = parser
        return parser

    def parse_bytes(self, content: bytes, lang_name: str) -> Optional[Any]:
        if lang_name not in self.languages:
            return None
        return self._parser(lang_name).parse(content)

    def parse_file(self, file_path: str) -> Optional[Any]:
        lang_name = self.language_for_path(file_path)
        if not lang_name:
            return None
        try:
            with open(file_path, "rb") as f:
                return self.parse_bytes(f.read(), lang_name)
        except OSError:
            return None

    def query(self, tree: Any, query_str: str, lang_name: str) -> Dict[str, List[Any]]:
        """Run a Tree-sitter query. Returns {capture_name: [nodes]} (py-tree-sitter >= 0.23 API)."""
        lang = self.languages.get(lang_name)
        if not lang:
            return {}
        return lang.query(query_str).captures(tree.root_node)

"""Shared machinery for language extractors.

Extractors walk the Tree-sitter syntax tree once and emit:
  * SemanticEntity objects (routes, functions, classes, sinks, controls, secrets, ...)
  * CallSite records used later to build the call graph.

Each language subclass supplies node-type handlers and a table of call classification rules.
"""
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Pattern, Set, Tuple

from ..engine import CallSite, EntityType, ExtractionResult, ParserEngine, SemanticEntity
from ..patterns import (
    AUTH_RE,
    NO_AUTH_RE,
    TOKEN_PATTERNS,
    WRITE_DB_OPS,
    compact,
    is_secret_name,
    looks_like_secret_value,
    mask_secret,
    short_name,
)

MAX_CALL_SITES_PER_FILE = 2000


@dataclass
class CallRule:
    """Classifies a call expression by its callee text."""
    entity_type: str
    pattern: Pattern[str]
    category: str
    severity: str = "medium"
    # Optional extra predicate over (callee, call_node) -> bool
    when: Optional[Callable[[str, Any], bool]] = None


@dataclass
class PendingRoute:
    entity: SemanticEntity
    explicit_auth: Optional[bool] = None
    evidence: List[str] = field(default_factory=list)


def node_text(node: Any) -> str:
    if node is None:
        return ""
    try:
        return node.text.decode("utf-8", "replace")
    except Exception:
        return ""


def walk(node: Any) -> Iterator[Any]:
    """Iterative pre-order traversal."""
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def lines_of(node: Any) -> Tuple[int, int]:
    return node.start_point[0] + 1, node.end_point[0] + 1


class BaseExtractor(ABC):
    language: str = ""
    call_rules: List[CallRule] = []
    # Node types considered for the low-signal fallback.
    generic_block_types: Set[str] = set()

    def __init__(self, engine: ParserEngine):
        self.engine = engine

    # ------------------------------------------------------------------ API
    @abstractmethod
    def extract(self, file_path: str, tree: Any) -> ExtractionResult:
        """Return entities and call sites for one parsed file."""

    # -------------------------------------------------------------- helpers
    @staticmethod
    def text(node: Any) -> str:
        return node_text(node)

    def new_entity(self, type_: str, name: str, file_path: str, node: Any, **metadata: Any) -> SemanticEntity:
        start, end = lines_of(node)
        metadata.setdefault("language", self.language)
        return SemanticEntity(
            name=compact(name, 200),
            type=type_,
            file_path=file_path,
            line_start=start,
            line_end=end,
            metadata={k: v for k, v in metadata.items() if v is not None},
        )

    # ---------------------------------------------------------- call rules
    def classify_call(self, callee: str, call_node: Any, file_path: str) -> Optional[SemanticEntity]:
        for rule in self.call_rules:
            if not rule.pattern.search(callee):
                continue
            if rule.when is not None and not rule.when(callee, call_node):
                continue
            meta: Dict[str, Any] = {"callee": compact(callee, 120), "category": rule.category, "severity_hint": rule.severity}
            if rule.entity_type == EntityType.DATABASE_OPERATION:
                op = short_name(callee)
                meta["operation"] = op
                meta["write"] = bool(WRITE_DB_OPS.search(op))
                dynamic, sql_text = self.analyze_query_argument(call_node)
                meta["dynamic_query"] = dynamic
                if sql_text:
                    meta["query_preview"] = compact(sql_text, 120)
                    if re.match(r"\s*(insert|update|delete|drop|alter|create|truncate|replace|merge)\b", sql_text, re.I):
                        meta["write"] = True
                    elif re.match(r"\s*select\b", sql_text, re.I):
                        meta["write"] = False
            return self.new_entity(rule.entity_type, callee, file_path, call_node, **meta)
        return None

    def analyze_query_argument(self, call_node: Any) -> Tuple[bool, Optional[str]]:
        """Return (built_dynamically, literal_sql_preview) for the first argument of a call."""
        return False, None

    # ------------------------------------------------------------- secrets
    def check_assignment_secret(
        self, name: str, value_node: Any, value: Optional[str], file_path: str, out: List[SemanticEntity], seen: Set[int]
    ) -> None:
        if value is None or not is_secret_name(name) or not looks_like_secret_value(value):
            return
        line = value_node.start_point[0] + 1
        if line in seen:
            return
        seen.add(line)
        out.append(
            self.new_entity(
                EntityType.SECRET, name, file_path, value_node,
                kind="hardcoded_credential", preview=mask_secret(value), severity_hint="high",
            )
        )

    def check_token_literal(self, value: str, node: Any, file_path: str, out: List[SemanticEntity], seen: Set[int]) -> None:
        if not value or len(value) < 16:
            return
        for kind, pattern, severity in TOKEN_PATTERNS:
            m = pattern.search(value)
            if m:
                line = node.start_point[0] + 1
                if line in seen:
                    return
                seen.add(line)
                out.append(
                    self.new_entity(
                        EntityType.SECRET, kind, file_path, node,
                        kind=kind, preview=mask_secret(m.group(0)), severity_hint=severity,
                    )
                )
                return

    # ---------------------------------------------------------------- auth
    @staticmethod
    def auth_evidence(texts: List[str]) -> Tuple[Optional[bool], List[str]]:
        """Inspect decorator / middleware / argument texts for auth signals.

        Returns (True, evidence) for auth, (False, evidence) for explicit opt-out, (None, []) otherwise.
        """
        evidence: List[str] = []
        for t in texts:
            if NO_AUTH_RE.search(t):
                return False, [compact(t, 80)]
            if AUTH_RE.search(t):
                evidence.append(compact(t, 80))
        return (True, evidence) if evidence else (None, [])

    @staticmethod
    def finalize_routes(routes: List[PendingRoute], calls: List[CallSite], file_level_auth: Optional[str] = None) -> None:
        """Decide `auth_required` for each route using explicit evidence, file-level middleware,
        or auth-looking calls inside the handler body."""
        for pr in routes:
            meta = pr.entity.metadata
            if pr.explicit_auth is False:
                meta["auth_required"] = False
                meta["auth_evidence"] = "explicitly public: " + "; ".join(pr.evidence)
                continue
            if pr.explicit_auth:
                meta["auth_required"] = True
                meta["auth_evidence"] = "; ".join(pr.evidence[:3])
                continue
            if file_level_auth:
                meta["auth_required"] = True
                meta["auth_evidence"] = file_level_auth
                continue
            body_calls = [
                c.callee for c in calls
                if pr.entity.line_start <= c.line <= pr.entity.line_end and AUTH_RE.search(short_name(c.callee))
            ]
            if body_calls:
                meta["auth_required"] = True
                meta["auth_evidence"] = "calls " + ", ".join(sorted(set(short_name(c) for c in body_calls))[:3])
            else:
                meta["auth_required"] = False
                meta["auth_evidence"] = "no authentication check detected"

    # ------------------------------------------------------------ fallback
    def extract_generic_blocks(self, file_path: str, root: Any, out: List[SemanticEntity], max_blocks: int = 40) -> None:
        """Capture significant top-level logic blocks for script-style files with little structure."""
        def visit(node: Any, depth: int) -> None:
            if len(out) >= max_blocks or depth > 5:
                return
            if node.type in self.generic_block_types and (node.end_point[0] - node.start_point[0]) > 2:
                out.append(
                    self.new_entity(
                        EntityType.LOGIC_BLOCK, f"logic_block_{node.start_point[0] + 1}", file_path, node,
                        node_type=node.type,
                    )
                )
                return
            for child in node.children:
                visit(child, depth + 1)

        visit(root, 0)

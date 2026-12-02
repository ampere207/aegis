"""In-memory security graph built from extraction results.

The same graph is persisted to Neo4j (for interactive queries and the UI) and analysed in-process by
the rules engine, so deterministic findings never depend on the graph database being reachable.
"""
import os
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from ..parser.engine import CallSite, EntityType, ExtractionResult, SemanticEntity
from ..parser.patterns import short_name

CALLS = "CALLS"
USES = "USES"
ALLOWED_RELATIONSHIPS = {CALLS, USES}


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    type: str = CALLS
    reason: str = ""


@dataclass
class SecurityGraph:
    entities: Dict[str, SemanticEntity] = field(default_factory=dict)
    edges: List[Edge] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._out: Dict[str, List[Edge]] = defaultdict(list)
        self._in: Dict[str, List[Edge]] = defaultdict(list)
        for e in self.edges:
            self._out[e.source].append(e)
            self._in[e.target].append(e)

    def successors(self, entity_id: str, rel_types: Iterable[str] = (CALLS,)) -> List[str]:
        types = set(rel_types)
        return [e.target for e in self._out.get(entity_id, []) if e.type in types]

    def predecessors(self, entity_id: str, rel_types: Iterable[str] = (CALLS,)) -> List[str]:
        types = set(rel_types)
        return [e.source for e in self._in.get(entity_id, []) if e.type in types]

    def of_type(self, *types: str) -> List[SemanticEntity]:
        wanted = set(types)
        return [e for e in self.entities.values() if e.type in wanted]

    def reachable(self, start: str, max_depth: int = 12, rel_types: Iterable[str] = (CALLS,)) -> Dict[str, Optional[str]]:
        """BFS from `start`. Returns {reached_id: parent_id} (start maps to None)."""
        parents: Dict[str, Optional[str]] = {start: None}
        frontier = [start]
        for _ in range(max_depth):
            nxt = []
            for node in frontier:
                for succ in self.successors(node, rel_types):
                    if succ not in parents:
                        parents[succ] = node
                        nxt.append(succ)
            if not nxt:
                break
            frontier = nxt
        return parents

    @staticmethod
    def path_to(parents: Dict[str, Optional[str]], target: str) -> List[str]:
        path, cur = [], target
        while cur is not None:
            path.append(cur)
            cur = parents.get(cur)
        return list(reversed(path))

    def neighborhood(self, ids: Iterable[str], hops: int = 1) -> Set[str]:
        seen = set(ids)
        frontier = set(ids)
        for _ in range(hops):
            nxt = set()
            for n in frontier:
                nxt.update(self.successors(n, ALLOWED_RELATIONSHIPS))
                nxt.update(self.predecessors(n, ALLOWED_RELATIONSHIPS))
            nxt -= seen
            seen |= nxt
            frontier = nxt
        return seen


def _span(e: SemanticEntity) -> int:
    return e.line_end - e.line_start


def build_security_graph(results: Dict[str, ExtractionResult]) -> SecurityGraph:
    """Link entities into a call graph.

    Edges:
      * container -> call-site entity (CALLS, or USES for security controls) by line containment
      * route -> handler function (CALLS) by handler name
      * function/route -> function (CALLS) by resolving call-site callee names
    """
    entities: Dict[str, SemanticEntity] = {}
    by_short: Dict[str, List[SemanticEntity]] = defaultdict(list)
    containers_by_file: Dict[str, List[SemanticEntity]] = defaultdict(list)
    all_calls: List[CallSite] = []

    for path, res in results.items():
        for e in res.entities:
            entities[e.id] = e
            if e.type == EntityType.FUNCTION:
                by_short[e.metadata.get("short_name") or short_name(e.name)].append(e)
            if e.type in EntityType.CONTAINERS:
                containers_by_file[e.file_path].append(e)
        all_calls.extend(res.calls)

    for lst in containers_by_file.values():
        # Smallest span first; functions before routes on ties so bodies attach to the function.
        lst.sort(key=lambda e: (_span(e), 0 if e.type == EntityType.FUNCTION else 1))

    def innermost(file_path: str, line: int) -> Optional[SemanticEntity]:
        for c in containers_by_file.get(file_path, ()):
            if c.line_start <= line <= c.line_end:
                return c
        return None

    edges: Set[Edge] = set()

    def resolve(name: str, file_path: str, container: Optional[SemanticEntity], prefer_class: Optional[str]) -> List[SemanticEntity]:
        candidates = [c for c in by_short.get(name, []) if container is None or c.id != container.id]
        if not candidates:
            return []
        if prefer_class:
            same_class = [c for c in candidates if c.metadata.get("class_name") == prefer_class]
            if same_class:
                return same_class[:1]
        same_file = [c for c in candidates if c.file_path == file_path]
        if same_file:
            return same_file[:1]
        return candidates if len(candidates) <= 3 else []

    # 1. call-site entities attach to their enclosing container
    for e in entities.values():
        if e.type in EntityType.CALL_SITES:
            c = innermost(e.file_path, e.line_start)
            if c is not None:
                rel = USES if e.type == EntityType.SECURITY_CONTROL else CALLS
                edges.add(Edge(c.id, e.id, rel, "contains_call"))

    # 2. route -> handler(s)
    for route in (e for e in entities.values() if e.type == EntityType.API_ROUTE):
        names = list(route.metadata.get("handlers") or [])
        if route.metadata.get("handler") and route.metadata["handler"] not in names:
            names.append(route.metadata["handler"])
        for name in names:
            # Prefer a function physically inside the route (decorated handler), else resolve by name.
            inside = [
                f for f in by_short.get(name, [])
                if f.file_path == route.file_path and route.line_start <= f.line_start and f.line_end <= route.line_end
            ]
            targets = inside[:1] or resolve(name, route.file_path, None, None)
            for t in targets:
                if t.id != route.id:
                    edges.add(Edge(route.id, t.id, CALLS, "handler"))

    # 3. function-to-function calls
    classified = {(e.file_path, e.line_start, e.metadata.get("callee")) for e in entities.values() if e.type in EntityType.CALL_SITES}
    for call in all_calls:
        container = innermost(call.file_path, call.line)
        if container is None:
            continue
        callee = call.callee
        if (call.file_path, call.line, callee[:120]) in classified:
            continue  # already modelled as a sink / control; don't guess a user function
        receiver = callee.rsplit(".", 1)[0] if "." in callee else ""
        self_call = receiver in ("self", "this", "cls") or receiver.startswith(("self.", "this."))
        prefer_class = container.metadata.get("class_name") if self_call else None
        targets = resolve(short_name(callee), call.file_path, container, prefer_class)
        if receiver and not self_call:
            # obj.method(): only methods, or module-level functions of a module named like the receiver.
            recv = receiver.split(".")[-1].lower()
            targets = [
                t for t in targets
                if t.metadata.get("class_name")
                or os.path.splitext(os.path.basename(t.file_path))[0].lower() == recv
                or os.path.basename(os.path.dirname(t.file_path)).lower() == recv
            ]
            # A method on an arbitrary object must at least be unambiguous.
            if len(targets) > 1:
                targets = []
        for target in targets:
            edges.add(Edge(container.id, target.id, CALLS, "call"))

    return SecurityGraph(entities=entities, edges=sorted(edges, key=lambda e: (e.source, e.target, e.type)))

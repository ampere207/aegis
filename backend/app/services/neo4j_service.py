"""Neo4j security knowledge graph.

Schema
  (:Repository {id, name, owner})-[:CONTAINS]->(:SecurityEntity {id, repo_id, entity_id, name, type, file_path, ...})
  (:SecurityEntity)-[:CALLS|USES]->(:SecurityEntity)

Node ids are `<repo_id>:<entity_id>` so identical code in two repositories never collides.
"""
import json
import logging
from typing import Any, Dict, List, Optional

from neo4j import AsyncDriver

from ..core.config import settings
from ..intelligence.graph.model import ALLOWED_RELATIONSHIPS, SecurityGraph
from ..intelligence.parser.engine import EntityType

logger = logging.getLogger(__name__)

_BATCH = 500
_SCALAR_TYPES = (str, int, float, bool)


def graph_node_id(repo_id: int, entity_id: str) -> str:
    return f"{repo_id}:{entity_id}"


def _flatten_metadata(meta: Dict[str, Any]) -> Dict[str, Any]:
    """Neo4j properties must be primitives or homogeneous primitive lists."""
    out: Dict[str, Any] = {}
    for k, v in meta.items():
        if isinstance(v, _SCALAR_TYPES):
            out[k] = v
        elif isinstance(v, list) and all(isinstance(i, str) for i in v):
            out[k] = v
    out["meta_json"] = json.dumps(meta, default=str)[:4000]
    return out


def _node_dict(node: Any) -> Dict[str, Any]:
    props = dict(node)
    meta = {}
    if props.get("meta_json"):
        try:
            meta = json.loads(props["meta_json"])
        except ValueError:
            meta = {}
    return {
        "id": props.get("id"),
        "entity_id": props.get("entity_id"),
        "label": props.get("name", "Unknown"),
        "type": props.get("type", "entity"),
        "file_path": props.get("file_path", ""),
        "line_start": props.get("line_start"),
        "line_end": props.get("line_end"),
        "metadata": meta,
    }


class Neo4jService:
    _driver: AsyncDriver | None = None

    # ------------------------------------------------------------ lifecycle
    @classmethod
    async def initialize(cls) -> None:
        if not settings.NEO4J_URI:
            logger.warning("NEO4J_URI not set; graph features are disabled")
            return
        from neo4j import AsyncGraphDatabase

        driver = AsyncGraphDatabase.driver(settings.NEO4J_URI, auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD))
        try:
            await driver.verify_connectivity()
        except Exception:
            await driver.close()
            raise
        cls._driver = driver
        for stmt in (
            "CREATE CONSTRAINT security_entity_id IF NOT EXISTS FOR (e:SecurityEntity) REQUIRE e.id IS UNIQUE",
            "CREATE CONSTRAINT repository_id IF NOT EXISTS FOR (r:Repository) REQUIRE r.id IS UNIQUE",
            "CREATE INDEX security_entity_repo IF NOT EXISTS FOR (e:SecurityEntity) ON (e.repo_id)",
        ):
            try:
                await cls.write(stmt)
            except Exception as e:  # pragma: no cover - older servers / pre-existing duplicates
                logger.warning(f"Neo4j schema statement skipped: {e}")
        logger.info("Neo4j connected")

    @classmethod
    async def close(cls) -> None:
        if cls._driver:
            await cls._driver.close()
            cls._driver = None

    @classmethod
    def available(cls) -> bool:
        return cls._driver is not None

    # ---------------------------------------------------------------- core
    @classmethod
    async def read(cls, query: str, params: Optional[dict] = None) -> List[Dict[str, Any]]:
        if not cls._driver:
            return []
        async with cls._driver.session() as session:
            result = await session.run(query, params or {})
            return [record async for record in result]

    @classmethod
    async def write(cls, query: str, params: Optional[dict] = None) -> None:
        if not cls._driver:
            return
        async with cls._driver.session() as session:
            result = await session.run(query, params or {})
            await result.consume()

    # Backwards-compatible name used by older call sites.
    @classmethod
    async def execute_query(cls, query: str, params: Optional[dict] = None) -> list:
        try:
            return await cls.read(query, params)
        except Exception as e:
            logger.error(f"Neo4j query failed: {e}")
            return []

    # -------------------------------------------------------------- writes
    @classmethod
    async def create_repository_node(cls, repo_id: int, full_name: str, owner: str) -> None:
        await cls.write(
            "MERGE (r:Repository {id: $id}) SET r.name = $name, r.owner = $owner",
            {"id": repo_id, "name": full_name, "owner": owner},
        )

    @classmethod
    async def delete_repository(cls, repo_id: int) -> None:
        await cls.write("MATCH (e:SecurityEntity {repo_id: $repo_id}) DETACH DELETE e", {"repo_id": repo_id})
        await cls.write("MATCH (r:Repository {id: $repo_id}) DETACH DELETE r", {"repo_id": repo_id})

    @classmethod
    async def replace_repository_graph(cls, repo_id: int, full_name: str, owner: str, graph: SecurityGraph) -> None:
        """Atomically-enough replace a repository's graph with a freshly built one."""
        if not cls._driver:
            return
        await cls.create_repository_node(repo_id, full_name, owner)
        await cls.write("MATCH (e:SecurityEntity {repo_id: $repo_id}) DETACH DELETE e", {"repo_id": repo_id})

        nodes = []
        for e in graph.entities.values():
            if e.type == EntityType.LOGIC_BLOCK:
                continue
            props = _flatten_metadata(e.metadata)
            props.update({
                "entity_id": e.id, "name": e.name, "type": e.type, "file_path": e.file_path,
                "line_start": e.line_start, "line_end": e.line_end,
            })
            nodes.append({"id": graph_node_id(repo_id, e.id), "props": props})
        for i in range(0, len(nodes), _BATCH):
            await cls.write(
                """
                MATCH (r:Repository {id: $repo_id})
                UNWIND $nodes AS n
                MERGE (e:SecurityEntity {id: n.id})
                SET e = n.props, e.id = n.id, e.repo_id = $repo_id
                MERGE (r)-[:CONTAINS]->(e)
                """,
                {"repo_id": repo_id, "nodes": nodes[i:i + _BATCH]},
            )

        by_type: Dict[str, List[Dict[str, str]]] = {}
        for edge in graph.edges:
            if edge.type not in ALLOWED_RELATIONSHIPS:
                continue
            by_type.setdefault(edge.type, []).append({
                "from": graph_node_id(repo_id, edge.source), "to": graph_node_id(repo_id, edge.target), "reason": edge.reason,
            })
        for rel_type, rels in by_type.items():
            # rel_type comes from a fixed allow-list, so interpolating it is safe.
            for i in range(0, len(rels), _BATCH):
                await cls.write(
                    f"""
                    UNWIND $rels AS rel
                    MATCH (a:SecurityEntity {{id: rel.from}})
                    MATCH (b:SecurityEntity {{id: rel.to}})
                    MERGE (a)-[r:{rel_type}]->(b)
                    SET r.reason = rel.reason
                    """,
                    {"rels": rels[i:i + _BATCH]},
                )

    @classmethod
    async def create_relationship(cls, from_id: str, to_id: str, rel_type: str, metadata: dict | None = None) -> None:
        if rel_type not in ALLOWED_RELATIONSHIPS:
            raise ValueError(f"Unsupported relationship type: {rel_type}")
        await cls.write(
            f"MATCH (a:SecurityEntity {{id: $from_id}}) MATCH (b:SecurityEntity {{id: $to_id}}) MERGE (a)-[r:{rel_type}]->(b) SET r += $metadata",
            {"from_id": from_id, "to_id": to_id, "metadata": metadata or {}},
        )

    # --------------------------------------------------------------- reads
    @classmethod
    async def get_repository_graph(cls, repo_id: int, include_functions: bool = True, limit: int = 1500) -> dict:
        types = [t for t in (
            EntityType.API_ROUTE, EntityType.FUNCTION, EntityType.CLASS, EntityType.SERVICE_CALL,
            EntityType.DATABASE_OPERATION, EntityType.SENSITIVE_OPERATION, EntityType.SECURITY_CONTROL,
            EntityType.SECURITY_ISSUE, EntityType.SECRET,
        ) if include_functions or t not in (EntityType.FUNCTION, EntityType.CLASS)]
        node_records = await cls.read(
            "MATCH (e:SecurityEntity {repo_id: $repo_id}) WHERE e.type IN $types RETURN e LIMIT $limit",
            {"repo_id": repo_id, "types": types, "limit": limit},
        )
        nodes = {}
        for rec in node_records:
            n = _node_dict(rec["e"])
            nodes[n["id"]] = n
        edge_records = await cls.read(
            """
            MATCH (a:SecurityEntity {repo_id: $repo_id})-[r]->(b:SecurityEntity {repo_id: $repo_id})
            WHERE a.id IN $ids AND b.id IN $ids
            RETURN a.id AS source, b.id AS target, type(r) AS type, r.reason AS reason
            """,
            {"repo_id": repo_id, "ids": list(nodes.keys())},
        )
        edges = [
            {"id": f"e_{r['source']}_{r['target']}_{r['type']}", "source": r["source"], "target": r["target"], "label": r["type"], "reason": r["reason"]}
            for r in edge_records
        ]
        return {"nodes": list(nodes.values()), "edges": edges}

    @classmethod
    async def get_blast_radius(cls, repo_id: int, entity_id: str, depth: int = 3, direction: str = "downstream") -> list:
        """Entities reachable from (downstream) or able to reach (upstream) the given entity."""
        depth = max(1, min(int(depth), 8))  # bounded integer: safe to inline (Cypher can't parameterize lengths)
        node_id = entity_id if entity_id.startswith(f"{repo_id}:") else graph_node_id(repo_id, entity_id)
        pattern = f"(e)-[:CALLS|USES*1..{depth}]->(other)" if direction == "downstream" else f"(other)-[:CALLS|USES*1..{depth}]->(e)"
        records = await cls.read(
            f"""
            MATCH (e:SecurityEntity {{id: $id, repo_id: $repo_id}})
            MATCH p = {pattern}
            WHERE other.repo_id = $repo_id
            RETURN other, min(length(p)) AS distance
            ORDER BY distance LIMIT 300
            """,
            {"id": node_id, "repo_id": repo_id},
        )
        return [{**_node_dict(r["other"]), "distance": r["distance"]} for r in records]

    @classmethod
    async def get_attack_paths(cls, repo_id: int, limit: int = 100) -> list:
        """Shortest CALLS paths from unauthenticated routes to dangerous sinks."""
        records = await cls.read(
            """
            MATCH (src:SecurityEntity {repo_id: $repo_id, type: 'api_route'})
            WHERE coalesce(src.auth_required, false) = false
            MATCH (sink:SecurityEntity {repo_id: $repo_id})
            WHERE sink.type IN ['database_operation', 'sensitive_operation']
            MATCH p = shortestPath((src)-[:CALLS*1..12]->(sink))
            RETURN src, sink, nodes(p) AS path
            LIMIT $limit
            """,
            {"repo_id": repo_id, "limit": limit},
        )
        return [
            {"source": _node_dict(r["src"]), "sink": _node_dict(r["sink"]), "path": [_node_dict(n) for n in r["path"]]}
            for r in records
        ]

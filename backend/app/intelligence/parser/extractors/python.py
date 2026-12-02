import re
from typing import Any, Dict, List, Optional, Set, Tuple

from ..engine import CallSite, EntityType, ExtractionResult, SemanticEntity
from ..patterns import AUTH_RE, HTTP_METHODS, SECURITY_LIBS, compact, short_name
from .base import MAX_CALL_SITES_PER_FILE, BaseExtractor, CallRule, PendingRoute, lines_of

_STRING_RE = re.compile(r"^[rRbBuUfF]{0,2}(\"\"\"|'''|\"|')(.*)\1$", re.S)

ROUTE_DECORATOR_ATTRS = HTTP_METHODS | {"route", "api_route", "websocket"}


def _first_positional_arg(call_node: Any) -> Optional[Any]:
    args = call_node.child_by_field_name("arguments")
    if args is None:
        return None
    for child in args.named_children:
        if child.type not in ("keyword_argument", "comment", "list_splat", "dictionary_splat"):
            return child
    return None


def _keyword_args(call_node: Any) -> Dict[str, Any]:
    args = call_node.child_by_field_name("arguments")
    out: Dict[str, Any] = {}
    if args is None:
        return out
    for child in args.named_children:
        if child.type == "keyword_argument":
            name = child.child_by_field_name("name")
            value = child.child_by_field_name("value")
            if name is not None and value is not None:
                out[name.text.decode("utf-8", "replace")] = value
    return out


def _args_text(call_node: Any) -> str:
    args = call_node.child_by_field_name("arguments")
    return args.text.decode("utf-8", "replace") if args is not None else ""


def _yaml_unsafe(callee: str, node: Any) -> bool:
    text = _args_text(node)
    return "SafeLoader" not in text and "CSafeLoader" not in text and "safe_load" not in callee


def _tls_disabled(callee: str, node: Any) -> bool:
    return bool(re.search(r"verify\s*=\s*False", _args_text(node)))


def _jwt_unverified(callee: str, node: Any) -> bool:
    text = _args_text(node)
    return bool(re.search(r"verify\s*=\s*False|[\"']verify_signature[\"']\s*:\s*False|algorithms\s*=\s*\[\s*[\"']none[\"']", text, re.I))


def _first_arg_is_url(callee: str, node: Any) -> bool:
    first = _first_positional_arg(node)
    return first is not None and first.type == "string" and bool(re.match(r"^[rbuf]*[\"'](https?:)?//", first.text.decode("utf-8", "replace"), re.I))


_DB_OBJECTS = r"(cursor|cur|conn|connection|session|db_session|db|database|engine|collection|tx|txn|pool|executor|mongo|coll)"
_DB_OPS = (
    r"(execute|executemany|executescript|exec_driver_sql|raw|query|scalars|scalar|add|add_all|delete|merge|commit|"
    r"insert_one|insert_many|find|find_one|update_one|update_many|delete_one|delete_many|replace_one|aggregate|bulk_write|fetch|fetchrow|fetchval)"
)


class PythonExtractor(BaseExtractor):
    language = "python"
    generic_block_types = {"expression_statement", "if_statement", "for_statement", "while_statement", "with_statement", "try_statement"}

    call_rules = [
        # --- sensitive sinks
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(subprocess\.(run|call|Popen|check_output|check_call|getoutput|getstatusoutput)|os\.(system|popen|exec\w*|spawn\w*)|commands\.getoutput)$"), "command_execution", "critical"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(eval|exec|compile|__import__|builtins\.eval)$"), "code_execution", "critical"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(pickle|cPickle|_pickle|dill|marshal|shelve|jsonpickle)\.(loads?|Unpickler|open|decode)$"), "insecure_deserialization", "high"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^yaml\.(load|load_all|unsafe_load|full_load)$"), "insecure_deserialization", "high", when=_yaml_unsafe),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"(^|\.)render_template_string$|^(jinja2\.)?Template$"), "template_injection", "high"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(os\.(remove|unlink|rmdir|removedirs|chmod|chown)|shutil\.(rmtree|move|copy\w*))$"), "filesystem_mutation", "medium"),
        # --- weak / misused security primitives
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^hashlib\.(md5|sha1)$"), "weak_hash", "medium"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(DES|DES3|ARC4|ARC2|Blowfish)\.new$|(^|\.)modes\.ECB$"), "weak_cipher", "high"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(jwt|jose\.jwt)\.decode$"), "jwt_verification_disabled", "high", when=_jwt_unverified),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(requests|httpx|session|client)\.(get|post|put|patch|delete|head|request|Client|AsyncClient)$|^httpx\.(Client|AsyncClient)$"), "tls_verification_disabled", "high", when=_tls_disabled),
        # --- data stores
        CallRule(EntityType.DATABASE_OPERATION, re.compile(rf"(^|\.){_DB_OBJECTS}\.{_DB_OPS}$"), "database"),
        CallRule(EntityType.DATABASE_OPERATION, re.compile(r"\.objects\.(raw|filter|get|create|update|delete|all|exclude|bulk_create|bulk_update|extra|get_or_create|update_or_create)$"), "orm"),
        # --- outbound network
        CallRule(EntityType.SERVICE_CALL, re.compile(r"^(requests|httpx|aiohttp|urllib3|http_client|httpx_client|async_client)\.(get|post|put|patch|delete|head|options|request|stream|send)$|^(urllib\.request\.)?urlopen$|^(socket\.)?create_connection$"), "http"),
        CallRule(EntityType.SERVICE_CALL, re.compile(r"\.(get|post|put|patch|delete|request|fetch)$"), "http", when=_first_arg_is_url),
        # --- security controls in use
        CallRule(EntityType.SECURITY_CONTROL, re.compile(r"^(jwt\.(encode|decode)|bcrypt\.\w+|hmac\.(new|compare_digest)|secrets\.compare_digest|pwd_context\.(hash|verify)|argon2\.\w+|check_password_hash|generate_password_hash)$"), "crypto_usage", "info"),
    ]

    # ----------------------------------------------------------------- main
    def extract(self, file_path: str, tree: Any) -> ExtractionResult:
        entities: List[SemanticEntity] = []
        calls: List[CallSite] = []
        routes: List[PendingRoute] = []
        secret_lines: Set[int] = set()
        authed_routers: Set[str] = set()
        file_level_auth: Optional[str] = None

        # Stack of (node, class_name)
        stack: List[Tuple[Any, Optional[str]]] = [(tree.root_node, None)]
        while stack:
            node, class_name = stack.pop()
            t = node.type

            if t == "class_definition":
                name_node = node.child_by_field_name("name")
                cname = self.text(name_node) or "UnknownClass"
                qualified = f"{class_name}.{cname}" if class_name else cname
                bases = node.child_by_field_name("superclasses")
                entities.append(self.new_entity(EntityType.CLASS, qualified, file_path, node, bases=compact(self.text(bases), 120) or None))
                stack.extend((c, qualified) for c in reversed(node.children))
                continue

            if t == "function_definition":
                entities.append(self._function_entity(node, class_name, file_path))
                stack.extend((c, class_name) for c in reversed(node.children))
                continue

            if t == "decorated_definition":
                route, before_request_auth = self._decorated(node, class_name, file_path, authed_routers)
                if route is not None:
                    entities.append(route.entity)
                    routes.append(route)
                if before_request_auth:
                    file_level_auth = before_request_auth
                stack.extend((c, class_name) for c in reversed(node.children))
                continue

            if t == "call":
                func = node.child_by_field_name("function")
                callee = self.text(func)
                if callee and len(calls) < MAX_CALL_SITES_PER_FILE:
                    calls.append(CallSite(file_path=file_path, line=node.start_point[0] + 1, callee=compact(callee, 200)))
                    entity = self.classify_call(callee, node, file_path)
                    if entity is not None:
                        entities.append(entity)

            elif t in ("import_statement", "import_from_statement"):
                self._imports(node, file_path, entities)

            elif t == "assignment":
                self._assignment(node, file_path, entities, secret_lines, authed_routers)

            elif t == "keyword_argument":
                name = self.text(node.child_by_field_name("name"))
                value = node.child_by_field_name("value")
                if value is not None and value.type == "string":
                    self.check_assignment_secret(name, value, self._string_value(value), file_path, entities, secret_lines)

            elif t == "string":
                value = self._string_value(node)
                if value:
                    self.check_token_literal(value, node, file_path, entities, secret_lines)

            stack.extend((c, class_name) for c in reversed(node.children))

        self.finalize_routes(routes, calls, file_level_auth)

        if len(entities) < 3:
            self.extract_generic_blocks(file_path, tree.root_node, entities)
        return ExtractionResult(entities=entities, calls=calls)

    # ------------------------------------------------------------ handlers
    def _function_entity(self, node: Any, class_name: Optional[str], file_path: str) -> SemanticEntity:
        name = self.text(node.child_by_field_name("name")) or "UnknownFunc"
        qualified = f"{class_name}.{name}" if class_name else name
        params = node.child_by_field_name("parameters")
        is_async = any(c.type == "async" for c in node.children)
        return self.new_entity(
            EntityType.FUNCTION, qualified, file_path, node,
            short_name=name, class_name=class_name, is_async=is_async,
            params=compact(self.text(params), 160),
        )

    def _decorated(
        self, node: Any, class_name: Optional[str], file_path: str, authed_routers: Set[str]
    ) -> Tuple[Optional[PendingRoute], Optional[str]]:
        definition = node.child_by_field_name("definition")
        if definition is None or definition.type != "function_definition":
            return None, None
        decorators = [c for c in node.children if c.type == "decorator"]
        handler = self.text(definition.child_by_field_name("name")) or "handler"
        params_text = self.text(definition.child_by_field_name("parameters"))

        route_info = None
        other_texts: List[str] = []
        before_request = False
        for dec in decorators:
            expr = next((c for c in dec.named_children), None)
            if expr is None:
                continue
            info = self._route_from_decorator(expr)
            if info is not None and route_info is None:
                route_info = info
                continue
            dec_text = self.text(expr)
            if re.search(r"\.before_(app_)?request$", dec_text):
                before_request = True
            other_texts.append(dec_text)

        before_request_auth = None
        if before_request and AUTH_RE.search(handler + " " + self.text(definition.child_by_field_name("body"))[:2000]):
            before_request_auth = f"before_request hook `{handler}` performs authentication"

        if route_info is None:
            return None, before_request_auth

        method, path, router_obj, framework, kwargs_texts = route_info
        start, end = lines_of(node)
        entity = self.new_entity(
            EntityType.API_ROUTE, f"{method} {path}", file_path, node,
            method=method, path=path, framework=framework, router=router_obj,
            handler=handler, handler_qualified=f"{class_name}.{handler}" if class_name else handler,
        )
        evidence_texts = other_texts + kwargs_texts
        # FastAPI dependency injection in the signature, e.g. `user = Depends(get_current_user)`
        evidence_texts += re.findall(r"(?:Depends|Security)\([^)]*\)", params_text)
        explicit, evidence = self.auth_evidence(evidence_texts)
        if explicit is None and router_obj in authed_routers:
            explicit, evidence = True, [f"router `{router_obj}` declares auth dependencies"]
        return PendingRoute(entity=entity, explicit_auth=explicit, evidence=evidence), before_request_auth

    def _route_from_decorator(self, expr: Any) -> Optional[Tuple[str, str, str, str, List[str]]]:
        if expr.type != "call":
            return None
        func = expr.child_by_field_name("function")
        if func is None or func.type != "attribute":
            return None
        attr = self.text(func.child_by_field_name("attribute"))
        obj = self.text(func.child_by_field_name("object"))
        if attr.lower() not in ROUTE_DECORATOR_ATTRS:
            return None
        first = _first_positional_arg(expr)
        kwargs = _keyword_args(expr)
        path_node = first if first is not None else kwargs.get("path") or kwargs.get("rule")
        if path_node is None or path_node.type != "string":
            return None
        path = self._string_value(path_node)
        if path is None or not (path == "" or path.startswith("/")):
            return None
        if attr in ("route", "api_route"):
            methods_node = kwargs.get("methods")
            methods = re.findall(r"[\"'](\w+)[\"']", self.text(methods_node)) if methods_node is not None else []
            method = "|".join(m.upper() for m in methods) or "GET"
            framework = "flask" if attr == "route" else "fastapi"
        elif attr == "websocket":
            method, framework = "WS", "fastapi"
        else:
            method, framework = attr.upper(), "fastapi"
        kwargs_texts = [self.text(v) for k, v in kwargs.items() if k in ("dependencies", "permission_classes", "security")]
        return method, path or "/", obj, framework, kwargs_texts

    def _imports(self, node: Any, file_path: str, entities: List[SemanticEntity]) -> None:
        if node.type == "import_from_statement":
            module = self.text(node.child_by_field_name("module_name"))
            modules = [module] if module else []
        else:
            modules = [self.text(n.child_by_field_name("name") or n) for n in node.named_children]
        lib_re = SECURITY_LIBS["python"]
        for mod in modules:
            mod = mod.split(" as ")[0].strip()
            if lib_re.match(mod):
                entities.append(self.new_entity(EntityType.SECURITY_CONTROL, f"import {mod}", file_path, node, category="security_library", module=mod, severity_hint="info"))

    def _assignment(self, node: Any, file_path: str, entities: List[SemanticEntity], seen: Set[int], authed_routers: Set[str]) -> None:
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        if left is None or right is None:
            return
        name = self.text(left)
        if right.type == "string":
            self.check_assignment_secret(short_name(name) or name, right, self._string_value(right), file_path, entities, seen)
        elif right.type == "call":
            # router = APIRouter(dependencies=[Depends(require_user)])
            callee = self.text(right.child_by_field_name("function"))
            if re.search(r"(APIRouter|FastAPI|Blueprint)$", callee):
                deps = _keyword_args(right).get("dependencies")
                if deps is not None and AUTH_RE.search(self.text(deps)):
                    authed_routers.add(name)

    # ------------------------------------------------------------ strings
    def _string_value(self, node: Any) -> Optional[str]:
        if node is None or node.type != "string":
            return None
        if any(c.type == "interpolation" for c in node.children):
            return None
        m = _STRING_RE.match(self.text(node))
        return m.group(2) if m else None

    def analyze_query_argument(self, call_node: Any) -> Tuple[bool, Optional[str]]:
        first = _first_positional_arg(call_node)
        if first is None:
            return False, None
        if first.type == "call":
            # sqlalchemy text("...") wrapper
            inner_callee = self.text(first.child_by_field_name("function"))
            if inner_callee.endswith(".format"):
                return True, None
            if inner_callee in ("text", "sa.text", "sqlalchemy.text"):
                first = _first_positional_arg(first) or first
        if first.type == "string":
            if any(c.type == "interpolation" for c in first.children):
                return True, self.text(first)
            return False, self._string_value(first)
        if first.type == "binary_operator":
            has_string = any(n.type == "string" for n in first.children)
            return has_string, self.text(first) if has_string else None
        if first.type == "call" and self.text(first.child_by_field_name("function")).endswith(".format"):
            return True, None
        return False, None

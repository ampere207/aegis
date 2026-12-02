"""Go extractor: net/http, gorilla/mux, chi, gin and echo routing; database/sql, sqlx and gorm sinks."""
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from ..engine import CallSite, EntityType, ExtractionResult, SemanticEntity
from ..patterns import AUTH_RE, SECURITY_LIBS, compact
from .base import MAX_CALL_SITES_PER_FILE, BaseExtractor, CallRule, PendingRoute

ROUTE_METHODS = {
    "HandleFunc": "ANY", "Handle": "ANY", "Any": "ANY", "Match": "ANY",
    "GET": "GET", "POST": "POST", "PUT": "PUT", "DELETE": "DELETE", "PATCH": "PATCH", "HEAD": "HEAD", "OPTIONS": "OPTIONS",
    "Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD", "Options": "OPTIONS",
}


def _args(call_node: Any) -> List[Any]:
    args = call_node.child_by_field_name("arguments")
    return [c for c in args.named_children if c.type != "comment"] if args is not None else []


def _string_literal(node: Any) -> Optional[str]:
    if node is None:
        return None
    if node.type == "interpreted_string_literal":
        return "".join(c.text.decode("utf-8", "replace") for c in node.named_children)
    if node.type == "raw_string_literal":
        return node.text.decode("utf-8", "replace").strip("`")
    if node.type == "expression_list" and node.named_children:
        return _string_literal(node.named_children[0])
    return None


class GoExtractor(BaseExtractor):
    language = "go"
    generic_block_types = {"expression_statement", "if_statement", "for_statement", "go_statement", "defer_statement"}

    call_rules = [
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^exec\.(Command|CommandContext)$|^syscall\.(Exec|ForkExec|StartProcess)$|^os\.StartProcess$"), "command_execution", "critical"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^os\.(Remove|RemoveAll|Chmod|Chown|Rename|WriteFile)$|^ioutil\.WriteFile$"), "filesystem_mutation", "medium"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(gob|xml)\.NewDecoder$|^yaml\.Unmarshal$"), "deserialization", "low"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(md5|sha1)\.(New|Sum)$"), "weak_hash", "medium"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(des|rc4)\.\w+$"), "weak_cipher", "high"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^template\.(HTML|JS|URL|HTMLAttr|CSS)$"), "xss_sink", "medium"),
        CallRule(EntityType.DATABASE_OPERATION, re.compile(
            r"(^|\.)(db|DB|tx|Tx|conn|Conn|stmt|pool|sqlx|database|repo|store|gorm|orm|client)\."
            r"(Query|QueryRow|QueryContext|QueryRowContext|Exec|ExecContext|Prepare|PrepareContext|Get|Select|NamedExec|NamedQuery|"
            r"Raw|Create|Save|Delete|Update|Updates|First|Find|Where|Model|Collection|InsertOne|InsertMany|FindOne|UpdateOne|DeleteOne)$"), "database"),
        CallRule(EntityType.SERVICE_CALL, re.compile(r"^http\.(Get|Post|PostForm|Head|NewRequest|NewRequestWithContext)$|(^|\.)(client|Client|httpClient|HTTPClient)\.(Do|Get|Post|PostForm|Head)$|^net\.Dial(Timeout)?$"), "http"),
        CallRule(EntityType.SECURITY_CONTROL, re.compile(r"^(bcrypt|jwt|hmac|subtle|argon2|scrypt|pbkdf2)\.\w+$"), "crypto_usage", "info"),
    ]

    def extract(self, file_path: str, tree: Any) -> ExtractionResult:
        entities: List[SemanticEntity] = []
        calls: List[CallSite] = []
        routes: List[PendingRoute] = []
        secret_lines: Set[int] = set()
        file_auth: Optional[str] = None
        groups: Dict[str, Tuple[str, bool]] = {}  # var -> (prefix, authed)
        authed_objects: Set[str] = set()

        for node in self._walk(tree.root_node):
            t = node.type
            if t == "function_declaration":
                name = self.text(node.child_by_field_name("name"))
                entities.append(self._function(node, name, None, file_path))
            elif t == "method_declaration":
                name = self.text(node.child_by_field_name("name"))
                receiver = self.text(node.child_by_field_name("receiver"))
                recv_type = re.findall(r"\*?\s*(\w+)\s*\)?\s*$", receiver.strip("()"))
                entities.append(self._function(node, name, recv_type[0] if recv_type else None, file_path))
            elif t == "type_spec":
                type_node = node.child_by_field_name("type")
                if type_node is not None and type_node.type in ("struct_type", "interface_type"):
                    entities.append(self.new_entity(EntityType.CLASS, self.text(node.child_by_field_name("name")), file_path, node, kind=type_node.type.replace("_type", "")))
            elif t == "import_spec":
                path = _string_literal(node.child_by_field_name("path"))
                if path and SECURITY_LIBS["go"].match(path):
                    entities.append(self.new_entity(EntityType.SECURITY_CONTROL, f"import {path}", file_path, node, category="security_library", module=path, severity_hint="info"))
            elif t in ("const_spec", "var_spec"):
                name = self.text(node.child_by_field_name("name"))
                value = node.child_by_field_name("value")
                if value is not None:
                    self.check_assignment_secret(name, value, _string_literal(value), file_path, entities, secret_lines)
            elif t in ("short_var_declaration", "assignment_statement"):
                left = self.text(node.child_by_field_name("left"))
                right = node.child_by_field_name("right")
                if right is not None:
                    self.check_assignment_secret(left.split(",")[0].strip().split(".")[-1], right, _string_literal(right), file_path, entities, secret_lines)
                    # api := r.Group("/api", AuthMiddleware())
                    first = right.named_children[0] if right.named_children else None
                    if first is not None and first.type == "call_expression":
                        fn = first.child_by_field_name("function")
                        if fn is not None and fn.type == "selector_expression" and self.text(fn.child_by_field_name("field")) in ("Group", "PathPrefix", "Subrouter", "Route"):
                            base_obj = self.text(fn.child_by_field_name("operand"))
                            parent_prefix, parent_auth = groups.get(base_obj, ("", base_obj in authed_objects))
                            gargs = _args(first)
                            prefix = _string_literal(gargs[0]) if gargs else ""
                            authed = parent_auth or any(AUTH_RE.search(self.text(a)) for a in gargs[1:])
                            groups[left.strip()] = (parent_prefix + (prefix or ""), authed)
            elif t == "keyed_element":
                text = self.text(node)
                if re.match(r"\s*InsecureSkipVerify\s*:\s*true", text):
                    entities.append(self.new_entity(EntityType.SECURITY_ISSUE, "InsecureSkipVerify: true", file_path, node, category="tls_verification_disabled", severity_hint="high"))
                else:
                    children = node.named_children
                    if len(children) == 2:
                        self.check_assignment_secret(self.text(children[0]).strip('"'), children[1], _string_literal(children[1]) or _string_literal(children[1].named_children[0] if children[1].named_children else None), file_path, entities, secret_lines)
            elif t == "call_expression":
                func = node.child_by_field_name("function")
                callee = self.text(func)
                if callee and len(calls) < MAX_CALL_SITES_PER_FILE:
                    calls.append(CallSite(file_path=file_path, line=node.start_point[0] + 1, callee=compact(callee, 200)))
                    handled = False
                    if func is not None and func.type == "selector_expression":
                        field_name = self.text(func.child_by_field_name("field"))
                        obj = self.text(func.child_by_field_name("operand"))
                        if field_name == "Use":
                            if any(AUTH_RE.search(self.text(a)) for a in _args(node)):
                                if obj in groups:
                                    groups[obj] = (groups[obj][0], True)
                                else:
                                    authed_objects.add(obj)
                                    file_auth = f"{obj}.Use({compact(self.text(_args(node)[0]), 60)})"
                            handled = True
                        elif field_name in ROUTE_METHODS:
                            route = self._route(node, field_name, obj, groups, authed_objects, file_path)
                            if route is not None:
                                entities.append(route.entity)
                                routes.append(route)
                                handled = True
                    if not handled:
                        entity = self.classify_call(callee, node, file_path)
                        if entity is not None:
                            entities.append(entity)
            elif t in ("interpreted_string_literal", "raw_string_literal"):
                value = _string_literal(node)
                if value:
                    self.check_token_literal(value, node, file_path, entities, secret_lines)

        self.finalize_routes(routes, calls, None)
        if file_auth:
            for pr in routes:
                if pr.entity.metadata.get("router") in authed_objects and not pr.entity.metadata.get("auth_required"):
                    pr.entity.metadata["auth_required"] = True
                    pr.entity.metadata["auth_evidence"] = file_auth

        if len(entities) < 3:
            self.extract_generic_blocks(file_path, tree.root_node, entities)
        return ExtractionResult(entities=entities, calls=calls)

    @staticmethod
    def _walk(node: Any):
        stack = [node]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(reversed(n.children))

    def _function(self, node: Any, name: str, receiver: Optional[str], file_path: str) -> SemanticEntity:
        qualified = f"{receiver}.{name}" if receiver else name
        params = node.child_by_field_name("parameters")
        return self.new_entity(EntityType.FUNCTION, qualified, file_path, node, short_name=name, class_name=receiver, params=compact(self.text(params), 160))

    def _route(self, node: Any, field_name: str, obj: str, groups: Dict[str, Tuple[str, bool]], authed_objects: Set[str], file_path: str) -> Optional[PendingRoute]:
        args = _args(node)
        if len(args) < 2:
            return None
        raw_path = _string_literal(args[0])
        if raw_path is None:
            return None
        method = ROUTE_METHODS[field_name]
        # Go 1.22 patterns: "GET /users/{id}"
        m = re.match(r"^([A-Z]+)\s+(/.*)$", raw_path)
        if m:
            method, raw_path = m.group(1), m.group(2)
        if not raw_path.startswith("/"):
            return None
        prefix, group_auth = groups.get(obj, ("", obj in authed_objects))
        path = (prefix.rstrip("/") + raw_path) if prefix else raw_path
        handler_args = args[1:]
        handler_text = self.text(handler_args[-1])
        handler = re.findall(r"(\w+)\s*\)*$", handler_text)
        entity = self.new_entity(
            EntityType.API_ROUTE, f"{method} {path}", file_path, node,
            method=method, path=path, framework="go-http", router=obj,
            handler=handler[0] if handler else None,
        )
        # Middleware passed alongside the handler, or wrapping it: authMiddleware(handler)
        texts = [self.text(a) for a in handler_args[:-1]]
        if handler_args[-1].type == "call_expression":
            texts.append(self.text(handler_args[-1].child_by_field_name("function")))
        explicit, evidence = self.auth_evidence(texts)
        if explicit is None and group_auth:
            explicit, evidence = True, [f"router group `{obj}` uses auth middleware"]
        return PendingRoute(entity=entity, explicit_auth=explicit, evidence=evidence)

    def analyze_query_argument(self, call_node: Any) -> Tuple[bool, Optional[str]]:
        args = _args(call_node)
        # db.QueryContext(ctx, query, ...) - skip a leading ctx argument
        if args and self.text(args[0]) in ("ctx", "context.Background()", "context.TODO()", "r.Context()"):
            args = args[1:]
        if not args:
            return False, None
        first = args[0]
        if first.type in ("interpreted_string_literal", "raw_string_literal"):
            return False, _string_literal(first)
        if first.type == "binary_expression":
            has_string = any(c.type in ("interpreted_string_literal", "raw_string_literal") for c in first.named_children)
            return has_string, self.text(first) if has_string else None
        if first.type == "call_expression" and self.text(first.child_by_field_name("function")) in ("fmt.Sprintf", "fmt.Sprint", "strings.Join"):
            return True, self.text(first)
        return False, None

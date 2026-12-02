"""JavaScript / TypeScript / TSX extractor.

Route styles understood: Express/Koa/Fastify/Hono (`app.get('/x', mw, handler)`), NestJS decorators
(`@Controller('users')` + `@Get(':id')` + `@UseGuards(...)`), Next.js App Router route handlers
(`app/**/route.ts` exporting GET/POST/...) and Next.js Pages API routes (`pages/api/**`).
"""
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from ..engine import CallSite, EntityType, ExtractionResult, SemanticEntity
from ..patterns import AUTH_RE, HTTP_METHODS, SECURITY_LIBS, compact
from .base import MAX_CALL_SITES_PER_FILE, BaseExtractor, CallRule, PendingRoute

NEST_ROUTE_DECORATORS = {"Get", "Post", "Put", "Delete", "Patch", "All", "Head", "Options"}
NEXT_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
_NEXT_APP_ROUTE = re.compile(r"(^|/)app/(?P<route>(.*/)?)route\.(t|j)sx?$")
_NEXT_PAGES_API = re.compile(r"(^|/)pages/(?P<route>api/.*)\.(t|j)sx?$")
_ROUTER_OBJECT = re.compile(r"(^|\.)(app|router|server|fastify|hono|route|routes|api|r|\w*Router|\w*App|\w*router)$")
FUNCTION_VALUE_TYPES = {"arrow_function", "function_expression", "function", "generator_function"}


def _args(call_node: Any) -> List[Any]:
    args = call_node.child_by_field_name("arguments")
    return [c for c in args.named_children if c.type != "comment"] if args is not None else []


def _string_literal(node: Any) -> Optional[str]:
    if node is None:
        return None
    if node.type == "string":
        return "".join(c.text.decode("utf-8", "replace") for c in node.named_children if c.type in ("string_fragment", "escape_sequence"))
    if node.type == "template_string" and not any(c.type == "template_substitution" for c in node.named_children):
        return "".join(c.text.decode("utf-8", "replace") for c in node.named_children if c.type == "string_fragment")
    return None


def _first_arg_text(callee: str, node: Any) -> str:
    args = _args(node)
    return args[0].text.decode("utf-8", "replace") if args else ""


def _weak_hash_arg(callee: str, node: Any) -> bool:
    return bool(re.match(r"^[\"'`](md5|sha1|md4)[\"'`]$", _first_arg_text(callee, node), re.I))


def _is_unsafe_prisma(callee: str, node: Any) -> bool:
    return True


_DB_OBJECTS = r"(db|pool|client|conn|connection|knex|sequelize|prisma(\.\w+)?|tx|trx|collection|model|repository|repo|manager|em|entityManager|queryRunner|sql|database|mongoose|supabase(\.\w+)?|redis|dataSource)"
_DB_OPS = (
    r"(query|execute|raw|exec|run|all|prepare|find\w*|insert\w*|update\w*|delete\w*|create\w*|upsert|save|destroy|remove|"
    r"aggregate|count\w*|\$queryRaw\w*|\$executeRaw\w*|from|select|rpc|bulkWrite)"
)


class TypeScriptExtractor(BaseExtractor):
    language = "typescript"
    generic_block_types = {"expression_statement", "if_statement", "for_statement", "for_in_statement", "while_statement", "try_statement"}

    call_rules = [
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^((child_process|cp|childProcess|shell)\.)?(exec|execSync|spawn|spawnSync|execFile|execFileSync|fork)$|^shelljs\.exec$|^execa(Sync)?$"), "command_execution", "critical"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(eval|(window|globalThis)\.eval|setTimeout|setInterval)$"), "code_execution", "critical",
                 when=lambda c, n: c.endswith("eval") or (bool(_args(n)) and _args(n)[0].type in ("string", "template_string"))),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^vm\.(runInContext|runInNewContext|runInThisContext|compileFunction)$"), "code_execution", "critical"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"(^|\.)(unserialize|deserialize)$"), "insecure_deserialization", "high"),
        CallRule(EntityType.SENSITIVE_OPERATION, re.compile(r"^(fs|fsp|fs\.promises)\.(unlink|rm|rmdir|writeFile|appendFile|chmod|chown|rename)(Sync)?$"), "filesystem_mutation", "medium"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(crypto\.)?createHash$"), "weak_hash", "medium", when=_weak_hash_arg),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(crypto\.)?createCipher$|^(crypto\.)?createCipheriv$"), "weak_cipher", "high",
                 when=lambda c, n: c.endswith("createCipher") or bool(re.search(r"(des|rc4|ecb)", _first_arg_text(c, n), re.I))),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^(jwt|jsonwebtoken)\.decode$"), "jwt_verification_disabled", "high"),
        CallRule(EntityType.SECURITY_ISSUE, re.compile(r"^document\.write(ln)?$"), "xss_sink", "medium"),
        CallRule(EntityType.DATABASE_OPERATION, re.compile(rf"(^|\.){_DB_OBJECTS}\.{_DB_OPS}$"), "database"),
        CallRule(EntityType.DATABASE_OPERATION, re.compile(r"^[A-Z]\w*\.(find|findOne|findById|findAll|findMany|create|insertMany|updateOne|updateMany|deleteOne|deleteMany|findOneAndUpdate|findByIdAndUpdate|findByIdAndDelete|aggregate|bulkCreate|destroy|upsert)$"), "orm"),
        CallRule(EntityType.SERVICE_CALL, re.compile(r"^(fetch|axios(\.\w+)?|got(\.\w+)?|superagent\.\w+|request|needle(\.\w+)?|ky(\.\w+)?|https?\.(request|get)|\$fetch|ofetch|undici\.\w+)$"), "http"),
        CallRule(EntityType.SERVICE_CALL, re.compile(r"(^|\.)(http|httpClient|httpService|apiClient|axiosInstance|api|client)\.(get|post|put|patch|delete|request)$"), "http",
                 when=lambda c, n: bool(re.match(r"^[\"'`](https?:)?//", _first_arg_text(c, n))) or "http" in c.split(".")[-2].lower()),
        CallRule(EntityType.SECURITY_CONTROL, re.compile(r"^(bcrypt|bcryptjs|argon2)\.\w+$|^(jwt|jsonwebtoken)\.(sign|verify)$|^crypto\.(timingSafeEqual|randomBytes|createHmac|scrypt\w*|pbkdf2\w*)$|^(helmet|csrf|csurf|rateLimit)$|^passport\.\w+$"), "crypto_usage", "info"),
    ]

    def extract(self, file_path: str, tree: Any) -> ExtractionResult:
        entities: List[SemanticEntity] = []
        calls: List[CallSite] = []
        routes: List[PendingRoute] = []
        secret_lines: Set[int] = set()
        auth_middleware: List[Tuple[int, str, str]] = []  # (line, object, text) for x.use(auth)

        next_route = self._next_route_path(file_path)

        # Stack of (node, class_name, class_prefix, class_auth_texts)
        stack: List[Tuple[Any, Optional[str], str, List[str]]] = [(tree.root_node, None, "", [])]
        while stack:
            node, class_name, prefix, class_auth = stack.pop()
            t = node.type

            if t in ("class_declaration", "abstract_class_declaration", "class"):
                cname = self.text(node.child_by_field_name("name")) or "AnonymousClass"
                decorators = [c for c in node.children if c.type == "decorator"]
                # `@Controller() export class X` attaches decorators to the export statement.
                if node.parent is not None and node.parent.type == "export_statement":
                    decorators = [c for c in node.parent.children if c.type == "decorator"] + decorators
                ctrl_prefix, ctrl_auth = self._nest_class_info(decorators)
                entities.append(self.new_entity(EntityType.CLASS, cname, file_path, node))
                stack.extend((c, cname, ctrl_prefix, ctrl_auth) for c in reversed(node.children))
                continue

            if t == "class_body":
                # Decorators precede the member they apply to as siblings.
                pending: List[Any] = []
                for child in node.named_children:
                    if child.type == "decorator":
                        pending.append(child)
                        continue
                    if child.type == "method_definition" and pending:
                        route = self._nest_route(child, pending, class_name, prefix, class_auth, file_path)
                        if route is not None:
                            entities.append(route.entity)
                            routes.append(route)
                    pending = []
                stack.extend((c, class_name, prefix, class_auth) for c in reversed(node.children))
                continue

            if t in ("function_declaration", "generator_function_declaration"):
                name = self.text(node.child_by_field_name("name")) or "default"
                entities.append(self._function(node, name, class_name, file_path))
                if next_route is not None:
                    route = self._next_handler(node, name, next_route, file_path)
                    if route is not None:
                        entities.append(route.entity)
                        routes.append(route)
            elif t == "method_definition":
                name = self.text(node.child_by_field_name("name")) or "method"
                entities.append(self._function(node, name, class_name, file_path))
            elif t == "variable_declarator":
                value = node.child_by_field_name("value")
                name_node = node.child_by_field_name("name")
                name = self.text(name_node)
                if value is not None and value.type in FUNCTION_VALUE_TYPES and name_node is not None and name_node.type == "identifier":
                    entities.append(self._function(value, name, class_name, file_path))
                    if next_route is not None and name in NEXT_METHODS:
                        route = self._next_handler(value, name, next_route, file_path)
                        if route is not None:
                            entities.append(route.entity)
                            routes.append(route)
                elif value is not None:
                    self.check_assignment_secret(name, value, _string_literal(value), file_path, entities, secret_lines)
            elif t in ("pair", "public_field_definition", "field_definition"):
                key = node.child_by_field_name("key") or node.child_by_field_name("name") or node.child_by_field_name("property")
                value = node.child_by_field_name("value")
                key_text = self.text(key).strip("\"'`")
                if value is not None:
                    self.check_assignment_secret(key_text, value, _string_literal(value), file_path, entities, secret_lines)
                    if key_text == "rejectUnauthorized" and self.text(value) == "false":
                        entities.append(self.new_entity(EntityType.SECURITY_ISSUE, "rejectUnauthorized: false", file_path, node, category="tls_verification_disabled", severity_hint="high"))
            elif t == "assignment_expression":
                left = node.child_by_field_name("left")
                right = node.child_by_field_name("right")
                left_text = self.text(left)
                if left is not None and left.type == "member_expression" and re.search(r"\.(innerHTML|outerHTML)$", left_text):
                    entities.append(self.new_entity(EntityType.SECURITY_ISSUE, f"{left_text} assignment", file_path, node, category="xss_sink", severity_hint="medium"))
                elif right is not None:
                    self.check_assignment_secret(left_text.split(".")[-1], right, _string_literal(right), file_path, entities, secret_lines)
            elif t == "jsx_attribute":
                if self.text(node).startswith("dangerouslySetInnerHTML"):
                    entities.append(self.new_entity(EntityType.SECURITY_ISSUE, "dangerouslySetInnerHTML", file_path, node, category="xss_sink", severity_hint="medium"))
            elif t == "import_statement":
                source = _string_literal(node.child_by_field_name("source"))
                if source and SECURITY_LIBS["javascript"].match(source):
                    entities.append(self.new_entity(EntityType.SECURITY_CONTROL, f"import {source}", file_path, node, category="security_library", module=source, severity_hint="info"))
            elif t == "new_expression":
                ctor = self.text(node.child_by_field_name("constructor"))
                if ctor == "Function":
                    entities.append(self.new_entity(EntityType.SENSITIVE_OPERATION, "new Function", file_path, node, category="code_execution", severity_hint="critical", callee="new Function"))
            elif t == "call_expression":
                func = node.child_by_field_name("function")
                callee = self.text(func)
                if callee and len(calls) < MAX_CALL_SITES_PER_FILE:
                    calls.append(CallSite(file_path=file_path, line=node.start_point[0] + 1, callee=compact(callee, 200)))
                    route = self._express_route(node, func, file_path, auth_middleware)
                    if route is not None:
                        entities.append(route.entity)
                        routes.append(route)
                    elif callee == "require":
                        mod = _string_literal(_args(node)[0]) if _args(node) else None
                        if mod and SECURITY_LIBS["javascript"].match(mod):
                            entities.append(self.new_entity(EntityType.SECURITY_CONTROL, f"require {mod}", file_path, node, category="security_library", module=mod, severity_hint="info"))
                    else:
                        entity = self.classify_call(callee, node, file_path)
                        if entity is not None:
                            entities.append(entity)
            elif t in ("string", "template_string"):
                value = _string_literal(node)
                if value:
                    self.check_token_literal(value, node, file_path, entities, secret_lines)

            stack.extend((c, class_name, prefix, class_auth) for c in reversed(node.children))

        # Express-style `app.use(requireAuth)` protects routes registered after it on the same object.
        for pr in routes:
            meta = pr.entity.metadata
            if pr.explicit_auth is None and meta.get("framework") == "express":
                for line, obj, txt in auth_middleware:
                    if line <= pr.entity.line_start and (obj == meta.get("router") or obj in ("app", "server")):
                        pr.explicit_auth, pr.evidence = True, [f"{obj}.use({txt})"]
                        break
        self.finalize_routes(routes, calls)

        if len(entities) < 3:
            self.extract_generic_blocks(file_path, tree.root_node, entities)
        return ExtractionResult(entities=entities, calls=calls)

    # ------------------------------------------------------------- helpers
    def _function(self, node: Any, name: str, class_name: Optional[str], file_path: str) -> SemanticEntity:
        qualified = f"{class_name}.{name}" if class_name else name
        params = node.child_by_field_name("parameters")
        is_async = any(c.type == "async" for c in node.children)
        return self.new_entity(
            EntityType.FUNCTION, qualified, file_path, node,
            short_name=name, class_name=class_name, is_async=is_async, params=compact(self.text(params), 160),
        )

    def _express_route(self, node: Any, func: Any, file_path: str, auth_middleware: List[Tuple[int, str, str]]) -> Optional[PendingRoute]:
        if func is None or func.type != "member_expression":
            return None
        prop = self.text(func.child_by_field_name("property"))
        obj = self.text(func.child_by_field_name("object"))
        args = _args(node)
        if prop == "use" and args:
            texts = [self.text(a) for a in args if _string_literal(a) is None]
            if any(AUTH_RE.search(t) for t in texts):
                auth_middleware.append((node.start_point[0] + 1, obj, compact(texts[0], 60)))
            return None
        if prop.lower() not in HTTP_METHODS or len(args) < 2 or not _ROUTER_OBJECT.search(obj):
            return None
        if args[-1].type in ("object", "string", "template_string", "number"):
            return None
        path = _string_literal(args[0])
        if path is None or not path.startswith("/"):
            return None
        method = "ANY" if prop.lower() == "all" else prop.upper()
        handlers = args[1:]
        handler_names = [self.text(h) for h in handlers if h.type in ("identifier", "member_expression")]
        middleware_texts = [self.text(h) for h in handlers[:-1]]
        entity = self.new_entity(
            EntityType.API_ROUTE, f"{method} {path}", file_path, node,
            method=method, path=path, framework="express", router=obj,
            handler=handler_names[-1].split(".")[-1] if handler_names else None,
            handlers=[h.split(".")[-1] for h in handler_names][:5] or None,
        )
        explicit, evidence = self.auth_evidence(middleware_texts)
        return PendingRoute(entity=entity, explicit_auth=explicit, evidence=evidence)

    def _nest_class_info(self, decorators: List[Any]) -> Tuple[str, List[str]]:
        prefix, auth_texts = "", []
        for dec in decorators:
            call = next((c for c in dec.named_children if c.type == "call_expression"), None)
            name = self.text(call.child_by_field_name("function")) if call is not None else self.text(dec).lstrip("@")
            if name == "Controller" and call is not None:
                args = _args(call)
                prefix = (_string_literal(args[0]) or "") if args else ""
            else:
                auth_texts.append(self.text(dec).lstrip("@"))
        return prefix, auth_texts

    def _nest_route(self, method_node: Any, decorators: List[Any], class_name: Optional[str], prefix: str, class_auth: List[str], file_path: str) -> Optional[PendingRoute]:
        verb, sub_path, other = None, "", []
        for dec in decorators:
            call = next((c for c in dec.named_children if c.type == "call_expression"), None)
            name = self.text(call.child_by_field_name("function")) if call is not None else self.text(dec).lstrip("@")
            if name in NEST_ROUTE_DECORATORS and verb is None:
                verb = name.upper()
                args = _args(call) if call is not None else []
                sub_path = (_string_literal(args[0]) or "") if args else ""
            else:
                other.append(self.text(dec).lstrip("@"))
        if verb is None:
            return None
        path = "/" + "/".join(p.strip("/") for p in (prefix, sub_path) if p.strip("/"))
        handler = self.text(method_node.child_by_field_name("name")) or "handler"
        entity = self.new_entity(
            EntityType.API_ROUTE, f"{verb} {path}", file_path, method_node,
            method=verb, path=path, framework="nestjs", handler=handler,
            handler_qualified=f"{class_name}.{handler}" if class_name else handler,
        )
        explicit, evidence = self.auth_evidence(other)
        if explicit is None:
            explicit, evidence = self.auth_evidence(class_auth)
        return PendingRoute(entity=entity, explicit_auth=explicit, evidence=evidence)

    @staticmethod
    def _next_route_path(file_path: str) -> Optional[str]:
        norm = file_path.replace(os.sep, "/")
        m = _NEXT_APP_ROUTE.search(norm)
        if m:
            segments = [s for s in m.group("route").split("/") if s and not (s.startswith("(") and s.endswith(")"))]
            return "/" + "/".join(segments)
        m = _NEXT_PAGES_API.search(norm)
        if m:
            route = re.sub(r"/index$", "", m.group("route"))
            return "/" + route
        return None

    def _next_handler(self, node: Any, name: str, route_path: str, file_path: str) -> Optional[PendingRoute]:
        is_pages_api = "/api" in route_path and name not in NEXT_METHODS
        if name in NEXT_METHODS:
            method = name
        elif is_pages_api and (node.parent is not None and node.parent.type == "export_statement" and "default" in self.text(node.parent)[:20]):
            method = "ANY"
        else:
            return None
        entity = self.new_entity(
            EntityType.API_ROUTE, f"{method} {route_path}", file_path, node,
            method=method, path=route_path, framework="nextjs", handler=name,
        )
        return PendingRoute(entity=entity)

    def analyze_query_argument(self, call_node: Any) -> Tuple[bool, Optional[str]]:
        callee = self.text(call_node.child_by_field_name("function"))
        if re.search(r"Unsafe$", callee):
            return True, None
        args = _args(call_node)
        if not args:
            return False, None
        first = args[0]
        if first.type == "template_string":
            dynamic = any(c.type == "template_substitution" for c in first.named_children)
            # Tagged templates (sql`...`) are parameterized by the tag, so only plain template strings count.
            return dynamic, self.text(first)
        if first.type == "string":
            return False, _string_literal(first)
        if first.type == "binary_expression":
            has_string = any(c.type in ("string", "template_string") for c in first.named_children)
            return has_string, self.text(first) if has_string else None
        return False, None

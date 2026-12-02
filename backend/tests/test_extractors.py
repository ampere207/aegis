from app.intelligence.parser.engine import EntityType, ParserEngine
from app.intelligence.parser.extractors import build_extractors


def extract(fixture_repo, rel):
    engine = ParserEngine()
    lang = engine.language_for_path(rel)
    tree = engine.parse_file(str(fixture_repo / rel))
    return build_extractors(engine)[lang].extract(rel, tree)


def routes(result):
    return {e.name: e.metadata for e in result.entities if e.type == EntityType.API_ROUTE}


def of_type(result, t):
    return [e for e in result.entities if e.type == t]


def test_python_routes_auth_and_sinks(fixture_repo):
    res = extract(fixture_repo, "api/server.py")
    r = routes(res)
    assert r["POST /exec"]["auth_required"] is False
    assert r["GET /users/{user_id}"]["auth_required"] is False
    assert r["DELETE /admin/users/{user_id}"]["auth_required"] is True
    assert "get_current_user" in r["DELETE /admin/users/{user_id}"]["auth_evidence"]
    assert r["PATCH /admin/users/{user_id}"]["auth_required"] is True

    sinks = {e.name: e.metadata for e in of_type(res, EntityType.SENSITIVE_OPERATION)}
    assert sinks["subprocess.run"]["category"] == "command_execution"
    db = {(e.name, e.line_start): e.metadata for e in of_type(res, EntityType.DATABASE_OPERATION)}
    dynamic = [m for (name, _), m in db.items() if name == "cursor.execute"]
    assert dynamic and dynamic[0]["dynamic_query"] is True
    assert any(m["write"] and not m["dynamic_query"] for (name, _), m in db.items() if name == "db.execute")

    issues = {e.metadata["category"] for e in of_type(res, EntityType.SECURITY_ISSUE)}
    assert {"weak_hash", "tls_verification_disabled"} <= issues
    secrets = of_type(res, EntityType.SECRET)
    assert [s.name for s in secrets] == ["API_SECRET"]
    assert "9921" not in secrets[0].metadata["preview"]  # value is masked


def test_function_names_are_per_definition(fixture_repo):
    """Regression: every function used to get the first name captured in the file."""
    res = extract(fixture_repo, "api/server.py")
    names = {e.name for e in of_type(res, EntityType.FUNCTION)}
    assert {"run_cmd", "load_user", "health", "execute", "delete_user", "checksum"} <= names


def test_express_routes_and_middleware(fixture_repo):
    res = extract(fixture_repo, "web/server.js")
    r = routes(res)
    assert r["GET /search"]["auth_required"] is False
    assert r["POST /admin/report"]["auth_required"] is True
    assert r["POST /admin/report"]["handler"] == "runReport"
    db = of_type(res, EntityType.DATABASE_OPERATION)
    assert db[0].metadata["dynamic_query"] is True
    assert of_type(res, EntityType.SENSITIVE_OPERATION)[0].metadata["category"] == "command_execution"


def test_nextjs_route_handlers(fixture_repo):
    res = extract(fixture_repo, "web/app/api/users/route.ts")
    r = routes(res)
    assert r["GET /api/users"]["auth_required"] is False
    assert r["POST /api/users"]["auth_required"] is True  # getServerSession()


def test_go_routes_and_sinks(fixture_repo):
    res = extract(fixture_repo, "svc/main.go")
    r = routes(res)
    assert r["ANY /run"]["auth_required"] is False
    assert r["ANY /list"]["auth_required"] is True
    assert of_type(res, EntityType.SENSITIVE_OPERATION)[0].name == "exec.Command"
    assert of_type(res, EntityType.DATABASE_OPERATION)[0].metadata["dynamic_query"] is True


def test_nestjs_controller():
    engine = ParserEngine()
    src = b"""
@Controller('users')
@UseGuards(AuthGuard('jwt'))
export class UsersController {
  @Get(':id')
  find(@Param('id') id: string) { return this.repo.query(`select * from u where id = ${id}`) }

  @Public()
  @Post('signup')
  signup() { return 1 }
}
"""
    tree = engine.parse_bytes(src, "typescript")
    res = build_extractors(engine)["typescript"].extract("src/users.controller.ts", tree)
    r = routes(res)
    assert r["GET /users/:id"]["auth_required"] is True
    assert r["POST /users/signup"]["auth_required"] is False
    assert of_type(res, EntityType.DATABASE_OPERATION)[0].metadata["dynamic_query"] is True


def test_token_patterns_detected():
    engine = ParserEngine()
    key = "AKIA" + "ABCDEFGHIJKLMNOP"
    tree = engine.parse_bytes(f'creds = {{"id": "{key}"}}\n'.encode(), "python")
    res = build_extractors(engine)["python"].extract("cfg.py", tree)
    secrets = of_type(res, EntityType.SECRET)
    assert secrets and secrets[0].metadata["kind"] == "aws_access_key"


def test_placeholders_are_not_secrets():
    engine = ParserEngine()
    tree = engine.parse_bytes(b'PASSWORD = "change-me"\nAPI_KEY = "your-api-key"\nSECRET_KEY = os.environ["X"]\n', "python")
    res = build_extractors(engine)["python"].extract("cfg.py", tree)
    assert of_type(res, EntityType.SECRET) == []


def test_unsupported_and_declaration_files():
    engine = ParserEngine()
    assert engine.language_for_path("types/index.d.ts") is None
    assert engine.language_for_path("README.md") is None
    assert engine.language_for_path("main.go") == "go"

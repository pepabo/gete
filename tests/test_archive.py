"""The archive: what is sent to Agent Engine, and that it is the same every time."""

import base64
import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest
import yaml
from conftest import ProjectBuilder

from gete.archive import (
    ArchiveResult,
    build_archive,
    external_program,
    requirements_text,
)
from gete.declaration import RESOLVED_FILE, load_project
from gete.errors import DeclarationError

ENTRY = "gete_entry.py"


def prepare(
    project: ProjectBuilder, name: str = "mail-triage", **agent: object
) -> Path:
    project.write_project(
        {"version": 1, "project": "example-project", "location": "us-central1"}
    )
    return project.write_agent(name, dict(agent))


def members(result: ArchiveResult) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(result.archive), mode="r:gz") as tar:
        return {
            member.name: tar.extractfile(member).read()  # type: ignore[union-attr]
            for member in tar.getmembers()
            if member.isfile()
        }


def test_archive_holds_entry_resolved_instruction_and_requirements(
    project: ProjectBuilder,
) -> None:
    prepare(project)
    result = build_archive(project.root / "agents" / "mail-triage")
    files = members(result)
    assert {ENTRY, RESOLVED_FILE, "instruction.md", "requirements.txt"} <= set(files)
    assert b'with_name("agent.resolved.yaml")' in files[ENTRY]
    assert files["instruction.md"] == b"You sort mail."
    resolved = yaml.safe_load(files[RESOLVED_FILE])
    assert resolved["name"] == "mail-triage"
    assert "resolved" in resolved


def test_gete_itself_travels_in_the_archive(project: ProjectBuilder) -> None:
    """gete is not on PyPI; what packs the agent is exactly what runs it."""
    import gete

    prepare(project)
    files = members(build_archive(project.root / "agents" / "mail-triage"))
    assert "gete/__init__.py" in files
    assert "gete/runtime/__init__.py" in files
    assert "gete/schema/agent.json" in files
    assert "gete/catalog/connections/freee.yaml" in files
    installed = Path(gete.__file__).parent / "__init__.py"
    assert files["gete/__init__.py"] == installed.read_bytes()
    assert not any("__pycache__" in name for name in files)


def test_a_source_package_named_gete_is_refused(project: ProjectBuilder) -> None:
    """It would silently shadow the runtime the archive carries."""
    directory = prepare(project, source="./src")
    package = directory / "src" / "gete"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    with pytest.raises(DeclarationError, match="gete/__init__.py"):
        build_archive(directory)


def test_a_source_outside_the_agent_directory_is_refused(
    project: ProjectBuilder,
) -> None:
    """Whatever the path reaches would ship to Agent Engine."""
    elsewhere = project.root / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "secret.py").write_text("TOKEN = 'x'")
    directory = prepare(project, source="../../elsewhere")
    with pytest.raises(DeclarationError, match="outside"):
        build_archive(directory)


def test_requirements_outside_the_agent_directory_are_refused(
    project: ProjectBuilder,
) -> None:
    """The file's lines would be copied into the archive's requirements.txt."""
    (project.root / "notes.txt").write_text("cursed-package==1.0")
    directory = prepare(project, requirements="../../notes.txt")
    with pytest.raises(DeclarationError, match="outside"):
        build_archive(directory)


def test_a_symlink_leaving_the_source_tree_is_refused(
    project: ProjectBuilder,
) -> None:
    """The link's target, not the link, is what would be packed."""
    secret = project.root / "credentials.json"
    secret.write_text("{}")
    directory = prepare(project, source="./src")
    (directory / "src").mkdir()
    (directory / "src" / "creds.json").symlink_to(secret)
    with pytest.raises(DeclarationError, match="symlink"):
        build_archive(directory)


def test_a_symlink_to_a_hidden_file_is_refused(project: ProjectBuilder) -> None:
    """The link's name is visible; what would be packed is the hidden target."""
    directory = prepare(project, source="./src")
    source = directory / "src"
    source.mkdir()
    (source / ".env").write_text("API_KEY=x")
    (source / "visible-config").symlink_to(source / ".env")
    with pytest.raises(DeclarationError, match="symlink"):
        build_archive(directory)


def test_a_source_directory_that_is_a_symlink_is_refused(
    project: ProjectBuilder,
) -> None:
    """A linked root lends every file inside it a visible, in-tree name."""
    directory = prepare(project, source="./src")
    hidden = directory / ".private"
    hidden.mkdir()
    (hidden / "tool.py").write_text("TOOLS = []\n")
    (directory / "src").symlink_to(hidden)
    with pytest.raises(DeclarationError, match="symlink"):
        build_archive(directory)


def test_a_hidden_instruction_file_is_refused(project: ProjectBuilder) -> None:
    """instruction: ./.env would pack the hidden file under its own name."""
    directory = prepare(project, instruction="./.env")
    (directory / ".env").write_text("API_KEY=x")
    with pytest.raises(DeclarationError, match="hidden"):
        build_archive(directory)


def test_an_instruction_symlink_to_a_hidden_file_is_refused(
    project: ProjectBuilder,
) -> None:
    directory = prepare(project, instruction="./link.md")
    (directory / ".env").write_text("API_KEY=x")
    (directory / "link.md").symlink_to(directory / ".env")
    with pytest.raises(DeclarationError, match="symlink"):
        build_archive(directory)


def test_a_hidden_source_root_is_refused(project: ProjectBuilder) -> None:
    """The dot rule watches below the root; the root's own name counts too."""
    directory = prepare(project, source="./.private")
    hidden = directory / ".private"
    hidden.mkdir()
    (hidden / "tool.py").write_text("TOOLS = []\n")
    with pytest.raises(DeclarationError, match="hidden"):
        build_archive(directory)


def test_a_source_below_a_symlinked_ancestor_is_refused(
    project: ProjectBuilder,
) -> None:
    """The root itself is real; the way to it is not."""
    directory = prepare(project, source="./link/tools")
    hidden = directory / ".secret"
    (hidden / "tools").mkdir(parents=True)
    (hidden / "tools" / "tool.py").write_text("TOOLS = []\n")
    (directory / "link").symlink_to(hidden)
    with pytest.raises(DeclarationError, match="symlink"):
        build_archive(directory)


def test_a_requirements_symlink_to_a_hidden_file_is_refused(
    project: ProjectBuilder,
) -> None:
    """The link's lines would be copied into the archive's requirements.txt."""
    directory = prepare(project, requirements="./req.txt")
    (directory / ".env").write_text("API_KEY=x")
    (directory / "req.txt").symlink_to(directory / ".env")
    with pytest.raises(DeclarationError, match="symlink"):
        build_archive(directory)


def test_hidden_files_and_directories_stay_out_of_the_archive(
    project: ProjectBuilder,
) -> None:
    """.env and .git are configuration and credentials, never agent code."""
    directory = prepare(project, source="./src")
    source = directory / "src"
    source.mkdir()
    (source / "tool.py").write_text("TOOLS = []\n")
    (source / ".env").write_text("API_KEY=x")
    (source / ".git").mkdir()
    (source / ".git" / "config").write_text("[core]")
    files = members(build_archive(directory))
    assert "tool.py" in files
    assert not any(name.startswith(".") or "/." in name for name in files)


def test_same_input_gives_the_same_bytes(project: ProjectBuilder) -> None:
    """Terraform compares the archive hash; a spurious difference redeploys."""
    prepare(project)
    directory = project.root / "agents" / "mail-triage"
    first = build_archive(directory)
    second = build_archive(directory)
    assert first.archive == second.archive
    assert first.sha256 == hashlib.sha256(first.archive).hexdigest()


def test_tar_metadata_is_neutral(project: ProjectBuilder) -> None:
    """mtime, owner, and order are what usually make identical files differ."""
    prepare(project)
    with tarfile.open(
        fileobj=io.BytesIO(
            build_archive(project.root / "agents" / "mail-triage").archive
        ),
        mode="r:gz",
    ) as tar:
        for member in tar.getmembers():
            assert member.mtime == 0
            assert (member.uid, member.gid, member.uname, member.gname) == (
                0,
                0,
                "",
                "",
            )
        names = [member.name for member in tar.getmembers()]
    assert names == sorted(names)


def test_source_contents_are_placed_at_the_root_and_caches_left_out(
    project: ProjectBuilder,
) -> None:
    """Agent Engine imports from the archive root, so source/ is flattened into it."""
    directory = prepare(
        project, source="./src", tools=[{"python": "mail_triage.tools:TOOLS"}]
    )
    package = directory / "src" / "mail_triage"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "tools.py").write_text("TOOLS = []\n")
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "tools.cpython-312.pyc").write_bytes(b"x")
    (directory / "src" / ".DS_Store").write_bytes(b"x")
    files = members(build_archive(directory))
    assert "mail_triage/tools.py" in files
    assert "mail_triage/__init__.py" in files
    assert not any(
        "__pycache__" in name or name.endswith(".DS_Store") for name in files
    )
    assert yaml.safe_load(files[RESOLVED_FILE])["source"] == "."


def test_requirements_carry_getes_dependencies_not_a_pin(
    project: ProjectBuilder,
) -> None:
    """gete travels in the archive, so its dependencies are spelled out.

    Nothing resolves the dependencies of vendored source; a dependency
    forgotten here means an engine that is created and then does not start.
    """
    directory = prepare(project, requirements="./requirements.txt")
    (directory / "requirements.txt").write_text("pandas>=2\n\nopenpyxl\n")
    lines = requirements_text(
        load_project(project.root / "gete.yaml").agents[0]
    ).splitlines()
    assert lines[0] == "google-cloud-aiplatform[adk,agent_engines]>=1.140,<2"
    assert not any(line.startswith("gete") for line in lines)
    body = "\n".join(lines)
    for needed in ("google-adk[mcp]", "httpx", "jsonschema", "pyyaml"):
        assert needed in body, needed
    assert "click" not in body, "cli extras stay out of the deployment"
    assert lines[-2:] == ["pandas>=2", "openpyxl"]


def test_requirements_without_an_agent_file_are_just_the_base(
    project: ProjectBuilder,
) -> None:
    prepare(project)
    lines = requirements_text(
        load_project(project.root / "gete.yaml").agents[0]
    ).splitlines()
    assert lines[0] == "google-cloud-aiplatform[adk,agent_engines]>=1.140,<2"
    assert all("pandas" not in line for line in lines)


def test_external_program_speaks_terraforms_contract(project: ProjectBuilder) -> None:
    """data "external" sends {"directory": ...} and wants string values back."""
    directory = prepare(project)
    out = io.StringIO()
    code = external_program(io.StringIO(json.dumps({"directory": str(directory)})), out)
    assert code == 0
    payload = json.loads(out.getvalue())
    assert set(payload) == {"archive", "sha256"}
    assert all(isinstance(value, str) for value in payload.values())
    archive = base64.b64decode(payload["archive"])
    assert payload["sha256"] == hashlib.sha256(archive).hexdigest()
    assert payload["sha256"] == build_archive(directory).sha256


def test_external_program_reports_errors_on_stderr_and_exits_one(
    tmp_path: Path,
) -> None:
    out = io.StringIO()
    err = io.StringIO()
    code = external_program(
        io.StringIO(json.dumps({"directory": str(tmp_path / "missing")})), out, err
    )
    assert code == 1
    assert out.getvalue() == ""
    assert "missing" in err.getvalue()


def test_another_agents_problem_does_not_block_this_one(
    project: ProjectBuilder,
) -> None:
    """Only this agent's problems and the project's stop it from being packed."""
    prepare(project, name="mail")
    project.write_agent("mail-triage", {"connections": ["salesforce"]})
    assert build_archive(project.root / "agents" / "mail").agent_name == "mail"


def test_this_agents_own_problem_still_blocks_it(project: ProjectBuilder) -> None:
    prepare(project, name="mail", connections=["salesforce"])
    with pytest.raises(DeclarationError, match="salesforce"):
        build_archive(project.root / "agents" / "mail")


OPENAPI_SPEC = """
openapi: 3.0.0
info: {title: Example, version: "1.0"}
paths:
  /things:
    get:
      operationId: ListThings
      responses: {"200": {description: ok}}
"""

ROOTED_API = {
    "display_name": "Rooted API",
    "hosts": [],
    "token_prefixes": ["rt_"],
    "base_url": "https://acme.example.com",
    "oauth": {
        "authorization_url": "https://acme.example.com/oauth/authorize",
        "token_url": "https://acme.example.com/oauth/token",
        "scopes": {"read": "Read data"},
    },
}


def prepare_openapi(project: ProjectBuilder, spec: str) -> Path:
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "connections": {"rooted-api": ROOTED_API},
        }
    )
    directory = project.write_agent(
        "mail-triage",
        {
            "connections": ["rooted-api"],
            "tools": [
                {
                    "openapi": {
                        "spec": spec,
                        "connection": "rooted-api",
                        "operations": ["ListThings"],
                        "effect": "read",
                    }
                }
            ],
        },
    )
    return directory


def test_an_openapi_description_travels_in_the_archive(
    project: ProjectBuilder,
) -> None:
    """The runtime reads the description from the archive, never the network."""
    directory = prepare_openapi(project, "./specs/service.yaml")
    (directory / "specs").mkdir()
    (directory / "specs" / "service.yaml").write_text(OPENAPI_SPEC)
    files = members(build_archive(directory))
    document = yaml.safe_load(files["specs/service.yaml"])
    assert document["paths"]["/things"]["get"]["operationId"] == "ListThings"
    resolved = yaml.safe_load(files[RESOLVED_FILE])
    assert resolved["tools"][0]["openapi"]["spec"] == "./specs/service.yaml"


def test_an_openapi_description_outside_the_agent_directory_is_refused(
    project: ProjectBuilder,
) -> None:
    directory = prepare_openapi(project, "../shared.yaml")
    (project.agents_dir / "shared.yaml").write_text(OPENAPI_SPEC)
    with pytest.raises(DeclarationError, match="outside"):
        build_archive(directory)


WIDE_OPENAPI_SPEC = """
openapi: 3.0.0
info: {title: Example, version: "1.0"}
servers: [{url: "https://tenant.example.com"}]
paths:
  /things:
    get:
      operationId: ListThings
      responses: {"200": {description: ok}}
    post:
      operationId: CreateThing
      responses: {"201": {description: made}}
  /others:
    get:
      operationId: ListOthers
      responses: {"200": {description: ok}}
"""


def test_the_archived_description_is_pruned_to_the_declared_operations(
    project: ProjectBuilder,
) -> None:
    """Cutting a published description down by hand breaks quietly - dropped
    path-level parameters, flattened $refs - so the archive does the cutting
    from the declaration."""
    directory = prepare_openapi(project, "./specs/service.yaml")
    (directory / "specs").mkdir()
    (directory / "specs" / "service.yaml").write_text(WIDE_OPENAPI_SPEC)
    files = members(build_archive(directory))
    document = yaml.safe_load(files["specs/service.yaml"])
    assert list(document["paths"]) == ["/things"]
    assert list(document["paths"]["/things"]) == ["get"]
    assert "servers" not in document


def test_two_blocks_over_one_file_keep_the_union_of_their_operations(
    project: ProjectBuilder,
) -> None:
    """A read block and a write block commonly share one description; the
    archived file must carry what either of them declared."""
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "connections": {"rooted-api": ROOTED_API},
        }
    )
    directory = project.write_agent(
        "mail-triage",
        {
            "connections": ["rooted-api"],
            "tools": [
                {
                    "openapi": {
                        "spec": "./specs/service.yaml",
                        "connection": "rooted-api",
                        "operations": ["ListThings"],
                        "effect": "read",
                    }
                },
                {
                    "openapi": {
                        "spec": "./specs/service.yaml",
                        "connection": "rooted-api",
                        "operations": ["CreateThing"],
                    }
                },
            ],
        },
    )
    (directory / "specs").mkdir()
    (directory / "specs" / "service.yaml").write_text(WIDE_OPENAPI_SPEC)
    files = members(build_archive(directory))
    document = yaml.safe_load(files["specs/service.yaml"])
    assert set(document["paths"]["/things"]) == {"get", "post"}
    assert "/others" not in document["paths"]


def test_a_pruned_description_archives_the_same_bytes_every_time(
    project: ProjectBuilder,
) -> None:
    """Pruning happens on the way in; it must not cost the determinism the
    hash comparison rests on."""
    directory = prepare_openapi(project, "./specs/service.yaml")
    (directory / "specs").mkdir()
    (directory / "specs" / "service.yaml").write_text(WIDE_OPENAPI_SPEC)
    assert build_archive(directory).archive == build_archive(directory).archive


POINTED_OPENAPI_SPEC = """
openapi: 3.0.0
info: {title: Example, version: "1.0"}
paths:
  /things:
    post:
      operationId: CreateThing
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties: {name: {type: string}}
      responses: {"201": {description: made}}
  /things/{thing_id}:
    parameters:
      - {name: thing_id, in: path, required: true, schema: {type: string}}
    put:
      operationId: UpdateThing
      requestBody:
        content:
          application/json:
            schema:
              $ref: "#/paths/~1things/post/requestBody/content/application~1json/schema"
      responses: {"200": {description: ok}}
"""


def test_an_archive_refuses_a_declaration_pruning_cannot_keep(
    project: ProjectBuilder,
) -> None:
    """A reference into another path's subtree resolves in the repo's file
    and dangles once that path is pruned away. The packing must say so; a
    miss the archive carries would surface at the deployed agent's cold
    start."""
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "connections": {"rooted-api": ROOTED_API},
        }
    )
    directory = project.write_agent(
        "mail-triage",
        {
            "connections": ["rooted-api"],
            "tools": [
                {
                    "openapi": {
                        "spec": "./specs/service.yaml",
                        "connection": "rooted-api",
                        "operations": ["UpdateThing"],
                    }
                }
            ],
        },
    )
    (directory / "specs").mkdir()
    (directory / "specs" / "service.yaml").write_text(POINTED_OPENAPI_SPEC)
    with pytest.raises(DeclarationError, match="pruned"):
        build_archive(directory)


def test_an_agent_below_an_engines_directory_is_packed_from_there(
    project: ProjectBuilder,
) -> None:
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"engines": {"sales": "my-sales-app_1234567890"}},
        }
    )
    directory = project.write_agent("sales/mail-triage")
    result = build_archive(directory)
    resolved = yaml.safe_load(members(result)[RESOLVED_FILE])
    assert resolved["name"] == "mail-triage"


def test_access_stays_out_of_the_archive(project: ProjectBuilder) -> None:
    """Who may use the agent belongs to its registration; changing the users
    must not change the archive and redeploy the agent."""
    directory = prepare(project)
    without = build_archive(directory)
    prepare(project, access={"users": ["group:team@example.com"]})
    with_access = build_archive(directory)
    prepare(project, access={"users": ["group:other@example.com"]})
    changed = build_archive(directory)
    assert with_access.sha256 == without.sha256 == changed.sha256
    resolved = yaml.safe_load(members(with_access)[RESOLVED_FILE])
    assert "access" not in resolved

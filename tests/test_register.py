"""Registering agents with Gemini Enterprise: authorizations, registrations, notices."""

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from conftest import FakeGcp, ProjectBuilder

from gete.connection import Connection, Registry
from gete.declaration import load_project
from gete.errors import DeclarationError
from gete.gcp import GcpError
from gete.register import (
    DISCOVERY,
    REDIRECT_URI,
    agent_body,
    authorization_body,
    authorization_uri,
    find_by_reasoning_engine,
    find_engine,
    in_use_by_another,
    needs_license,
    policy_with_users,
    read_project_access,
    register_project,
    registration_matches,
)

CATALOG = Registry.from_catalog()
NUMBER = "123456789012"
GE = f"projects/{NUMBER}/locations/global"
ENGINE = f"projects/{NUMBER}/locations/us-central1/reasoningEngines/123"
AGENTS_URL = (
    f"https://discoveryengine.googleapis.com/v1alpha/{GE}/collections/default_collection"
    "/engines/app_1/assistants/default_assistant/agents"
)
AUTHS_URL = f"https://discoveryengine.googleapis.com/v1alpha/{GE}/authorizations"
ENGINES_URL = "https://us-central1-aiplatform.googleapis.com/v1/projects/example-project/locations/us-central1/reasoningEngines"
SECRETS = "https://secretmanager.googleapis.com/v1/projects/example-project/secrets"


def query(uri: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(uri).query)


# --- pure pieces


def test_authorization_uri_goes_to_the_connections_endpoint_with_fixed_redirect() -> (
    None
):
    uri = authorization_uri(CATALOG.get("github"), "client-1")
    assert uri.startswith("https://github.com/login/oauth/authorize?")
    params = query(uri)
    assert params["client_id"] == ["client-1"]
    assert params["redirect_uri"] == [REDIRECT_URI]
    assert params["response_type"] == ["code"]
    assert params["scope"] == ["repo"]


def test_authorization_uri_asks_for_a_refresh_token() -> None:
    """Without offline access the token dies after an hour and every call fails."""
    params = query(authorization_uri(CATALOG.get("github"), "c"))
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]


def test_authorization_uri_joins_scopes_with_spaces() -> None:
    params = query(authorization_uri(CATALOG.get("google"), "c"))
    assert params["scope"] == [
        "https://www.googleapis.com/auth/gmail.readonly "
        "https://www.googleapis.com/auth/calendar.readonly"
    ]


def test_authorization_uri_uses_the_connections_scope_parameter() -> None:
    """Slack's app pair reads scope as the app's own permissions and takes the
    user's under user_scope; a connection declares which the service reads."""
    entry = Connection.from_mapping(
        {
            "id": "example",
            "display_name": "Example",
            "hosts": ["api.example.com"],
            "oauth": {
                "authorization_url": "https://auth.example.com/authorize",
                "token_url": "https://auth.example.com/token",
                "scopes": {"read": "Read data"},
                "scope_parameter": "user_scope",
            },
        }
    )
    params = query(authorization_uri(entry, "c"))
    assert params["user_scope"] == ["read"]
    assert "scope" not in params


def test_authorization_uri_copies_a_verbatim_query_when_declared() -> None:
    """freee works with response_type=code alone; Gemini Enterprise adds client_id."""
    uri = authorization_uri(CATALOG.get("freee"), "c")
    assert (
        uri
        == "https://accounts.secure.freee.co.jp/public_api/authorize?response_type=code"
    )


MENU: dict[str, Any] = {
    "id": "example",
    "display_name": "Example",
    "hosts": ["api.example.com"],
    "token_prefixes": ["ex_"],
    "oauth": {
        "authorization_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "scopes": {"read": "Read data"},
        "optional_scopes": {"write": "Change data", "admin": "Administer data"},
    },
}


def test_authorization_uri_appends_the_selection_after_the_defaults() -> None:
    entry = Connection.from_mapping(MENU)
    params = query(authorization_uri(entry, "c", ["write"]))
    assert params["scope"] == ["read write"]


def test_without_a_selection_the_defaults_stand_alone() -> None:
    entry = Connection.from_mapping(MENU)
    params = query(authorization_uri(entry, "c"))
    assert params["scope"] == ["read"]


def test_a_selection_outside_the_menu_is_refused() -> None:
    """register may run without validate; the menu is the reviewed ceiling."""
    entry = Connection.from_mapping(MENU)
    with pytest.raises(DeclarationError, match="optional_scopes"):
        authorization_uri(entry, "c", ["repo"])


def test_a_selection_next_to_a_verbatim_query_is_refused() -> None:
    """The query is used as written, so the selection would silently go missing."""
    entry = Connection.from_mapping(
        {
            **MENU,
            "oauth": {
                **MENU["oauth"],
                "authorization_query": {"response_type": "code"},
            },
        }
    )
    with pytest.raises(DeclarationError, match="authorization_query"):
        authorization_uri(entry, "c", ["write"])


def test_authorization_body_carries_the_selection_into_the_uri() -> None:
    body = authorization_body(
        GE, "finance-agent", Connection.from_mapping(MENU), "id-1", "s", ["write"]
    )
    params = query(body["serverSideOauth2"]["authorizationUri"])
    assert params["scope"] == ["read write"]


def test_authorization_body_is_named_per_agent_and_carries_the_client() -> None:
    body = authorization_body(
        GE, "finance-agent", CATALOG.get("freee"), "id-1", "secret-1"
    )
    assert body["name"] == f"{GE}/authorizations/finance-agent-freee"
    oauth = body["serverSideOauth2"]
    assert oauth["clientId"] == "id-1"
    assert oauth["clientSecret"] == "secret-1"
    assert oauth["tokenUri"] == "https://accounts.secure.freee.co.jp/public_api/token"


def test_authorization_without_the_installation_root_is_refused() -> None:
    """An unfilled root would be handed to users as the link they consent at."""
    rooted = Connection.from_mapping(
        {
            "id": "rooted-api",
            "display_name": "Rooted API",
            "oauth": {
                "authorization_url": "{base_url}/oauth/authorizations/new",
                "token_url": "{base_url}/oauth/tokens",
                "scopes": {},
            },
        }
    )
    with pytest.raises(DeclarationError, match="base_url"):
        authorization_body(GE, "finance-agent", rooted, "id-1", "secret-1")


def test_agent_body_points_at_the_engine_and_binds_authorizations() -> None:
    declaration: dict[str, Any] = {
        "display_name": "Finance",
        "description": "Checks expenses",
        "starter_prompts": ["Show me last month"],
    }
    body = agent_body(declaration, ENGINE, [f"{GE}/authorizations/finance-freee"])
    assert body["displayName"] == "Finance"
    assert (
        body["adkAgentDefinition"]["provisionedReasoningEngine"]["reasoningEngine"]
        == ENGINE
    )
    assert body["authorizationConfig"]["toolAuthorizations"] == [
        f"{GE}/authorizations/finance-freee"
    ]
    assert body["starterPrompts"] == [{"text": "Show me last month"}]


def test_agent_body_omits_an_empty_authorization_config() -> None:
    body = agent_body({"display_name": "A", "description": "B"}, ENGINE, [])
    assert "authorizationConfig" not in body
    assert "starterPrompts" not in body


def test_find_engine_uses_the_gete_agent_label_not_the_display_name() -> None:
    engines = [
        {"name": "e/1", "displayName": "Finance", "labels": {"gete-agent": "other"}},
        {
            "name": "e/2",
            "displayName": "Something else",
            "labels": {"gete-agent": "finance"},
        },
    ]
    assert find_engine(engines, "finance")["name"] == "e/2"


def test_find_engine_fails_when_missing_or_duplicated() -> None:
    with pytest.raises(GcpError, match="apply"):
        find_engine([], "finance")
    twice = [
        {"name": "e/1", "labels": {"gete-agent": "k"}},
        {"name": "e/2", "labels": {"gete-agent": "k"}},
    ]
    with pytest.raises(GcpError, match="2"):
        find_engine(twice, "k")


def test_find_by_reasoning_engine_ignores_display_names_and_other_definitions() -> None:
    agents = [
        {
            "name": "a/1",
            "displayName": "Renamed by hand",
            "adkAgentDefinition": {
                "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
            },
        },
        {
            "name": "a/2",
            "displayName": "Finance",
            "adkAgentDefinition": {
                "provisionedReasoningEngine": {"reasoningEngine": "e/other"}
            },
        },
        {"name": "a/3", "displayName": "Finance", "a2aAgentDefinition": {}},
    ]
    assert [a["name"] for a in find_by_reasoning_engine(agents, ENGINE)] == ["a/1"]


def test_registration_matches_ignores_order_but_not_content() -> None:
    agent = {"authorizationConfig": {"toolAuthorizations": ["x", "y"]}}
    assert registration_matches(agent, ["y", "x"])
    assert not registration_matches(agent, ["x"])
    assert not registration_matches({}, ["x"])
    assert registration_matches({}, [])


def test_license_and_in_use_errors_are_told_apart() -> None:
    assert needs_license("Gemini Enterprise license is not available for the caller")
    assert not needs_license("PERMISSION_DENIED")
    assert in_use_by_another("authorization is used by another agent")
    assert not in_use_by_another("not found")


# --- the flow, against a fake GCP


def secret(value: str) -> dict[str, Any]:
    import base64

    return {"payload": {"data": base64.b64encode(value.encode()).decode()}}


@pytest.fixture
def gcp() -> FakeGcp:
    fake = FakeGcp()
    fake.route(
        "GET",
        ENGINES_URL,
        {"reasoningEngines": [{"name": ENGINE, "labels": {"gete-agent": "finance"}}]},
    )
    fake.route("GET", AUTHS_URL, {"authorizations": []})
    fake.route("GET", AGENTS_URL, {"agents": []})
    fake.route(
        "GET",
        f"{SECRETS}/ge-oauth-freee-client-id/versions/latest:access",
        secret("id-1"),
    )
    fake.route(
        "GET",
        f"{SECRETS}/ge-oauth-freee-client-secret/versions/latest:access",
        secret("secret-1"),
    )
    fake.route("POST", AUTHS_URL, {})
    fake.route("PATCH", f"{AUTHS_URL}/finance-freee", {})
    return fake


def project_with(project: ProjectBuilder, *agents: dict[str, Any]) -> Any:
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER},
        }
    )
    for agent in agents:
        project.write_agent(agent["name"], agent)
    return load_project(project.root / "gete.yaml")


FINANCE: dict[str, Any] = {
    "name": "finance",
    "display_name": "Finance",
    "description": "Checks expenses",
    "connections": ["freee"],
    "registration": {"gemini_enterprise": {"engine": "app_1"}},
}


def test_authorization_is_created_when_absent_and_a_notice_is_written(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    notice = tmp_path / "notice.md"
    summary = register_project(project_with(project, FINANCE), gcp, notice)
    posts = gcp.writes("POST")
    assert posts[0][0] == AUTHS_URL
    assert posts[0][1] == {"authorizationId": "finance-freee"}
    assert posts[0][2]["serverSideOauth2"]["clientId"] == "id-1"
    assert summary.failed == []
    assert summary.needs_human == ["finance"]
    text = notice.read_text()
    assert ENGINE in text
    assert "`finance`" in text
    assert "Skip" in text
    assert "<details>" in text


def test_the_registrar_builds_each_authorization_from_that_agents_selection(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER},
            "connections": {"example": {k: v for k, v in MENU.items() if k != "id"}},
        }
    )
    project.write_agent(
        "finance",
        {
            **FINANCE,
            "connections": [{"id": "example", "scopes": ["write"]}],
        },
    )
    for suffix, value in (("client-id", "id-1"), ("client-secret", "secret-1")):
        gcp.route(
            "GET",
            f"{SECRETS}/ge-oauth-example-{suffix}/versions/latest:access",
            secret(value),
        )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == []
    posts = gcp.writes("POST")
    assert posts[0][1] == {"authorizationId": "finance-example"}
    params = query(posts[0][2]["serverSideOauth2"]["authorizationUri"])
    assert params["scope"] == ["read write"]


def test_the_registrar_refuses_a_connection_declared_in_both_forms(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The schema cannot see the two forms are one connection, register can run
    without validate, and one entry's selection would stand for both silently."""
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER},
            "connections": {"example": {k: v for k, v in MENU.items() if k != "id"}},
        }
    )
    project.write_agent(
        "finance",
        {
            **FINANCE,
            "connections": ["example", {"id": "example", "scopes": ["write"]}],
        },
    )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == ["finance"]
    assert any("twice" in message for message in summary.messages)
    assert gcp.writes("POST") == []
    assert gcp.writes("PATCH") == []


def test_existing_authorization_is_updated_not_recreated(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route(
        "GET",
        AUTHS_URL,
        {"authorizations": [{"name": f"{GE}/authorizations/finance-freee"}]},
    )
    register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert gcp.writes("POST") == []
    patches = gcp.writes("PATCH")
    assert patches[0][0].endswith("/authorizations/finance-freee")
    assert patches[0][1] == {"updateMask": "serverSideOauth2"}


def test_matching_registration_is_left_alone_and_no_notice_is_written(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {
            "agents": [
                {
                    "name": "agents/7",
                    "displayName": "Whatever the human typed",
                    "adkAgentDefinition": {
                        "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
                    },
                    "authorizationConfig": {
                        "toolAuthorizations": [f"{GE}/authorizations/finance-freee"]
                    },
                }
            ]
        },
    )
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert [url for url, _, _ in gcp.writes("PATCH")] == []
    assert summary.needs_human == []
    assert not (tmp_path / "n.md").exists()


def test_registration_with_stale_authorizations_is_patched_in_place(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Recreating would change the agent id and cut every user's link."""
    gcp.route(
        "GET",
        AGENTS_URL,
        {
            "agents": [
                {
                    "name": "agents/7",
                    "adkAgentDefinition": {
                        "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
                    },
                }
            ]
        },
    )
    gcp.route("PATCH", "https://discoveryengine.googleapis.com/v1alpha/agents/7", {})
    register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    patches = [p for p in gcp.writes("PATCH") if p[0].endswith("agents/7")]
    assert patches[0][1] == {"updateMask": "authorizationConfig"}
    assert patches[0][2]["authorizationConfig"]["toolAuthorizations"] == [
        f"{GE}/authorizations/finance-freee"
    ]


def test_license_refusal_on_update_leaves_a_notice_instead_of_failing(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {
            "agents": [
                {
                    "name": "agents/7",
                    "adkAgentDefinition": {
                        "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
                    },
                }
            ]
        },
    )
    gcp.route(
        "PATCH",
        "https://discoveryengine.googleapis.com/v1alpha/agents/7",
        GcpError(403, "Gemini Enterprise license is not available"),
    )
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert summary.failed == []
    assert "license" in (tmp_path / "n.md").read_text().lower()


def test_authorization_held_by_another_agent_is_explained_not_forced(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {
            "agents": [
                {
                    "name": "agents/7",
                    "adkAgentDefinition": {
                        "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
                    },
                }
            ]
        },
    )
    gcp.route(
        "PATCH",
        "https://discoveryengine.googleapis.com/v1alpha/agents/7",
        GcpError(400, "authorization finance-freee is used by another agent"),
    )
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert summary.failed == []
    text = (tmp_path / "n.md").read_text()
    assert "finance-freee" in text
    assert "delete" in text.lower()


def test_the_in_use_notice_names_the_unlink_step_before_the_delete(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """A linked authorization cannot be deleted: Gemini Enterprise answers
    FAILED_PRECONDITION until the registration that holds it lets go."""
    gcp.route(
        "GET",
        AGENTS_URL,
        {
            "agents": [
                {
                    "name": "agents/7",
                    "adkAgentDefinition": {
                        "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
                    },
                }
            ]
        },
    )
    gcp.route(
        "PATCH",
        "https://discoveryengine.googleapis.com/v1alpha/agents/7",
        GcpError(400, "authorization finance-freee is used by another agent"),
    )
    register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    text = (tmp_path / "n.md").read_text()
    unlink = text.index("?updateMask=authorizationConfig")
    assert json.dumps({"authorizationConfig": {}}) in text
    assert "unlink" in text.lower()
    # The holder is another registration under the same engine; the notice
    # says where to look it up rather than guessing which one.
    assert AGENTS_URL in text
    delete = text.index("-X DELETE")
    assert unlink < delete
    # Which of the agent's authorizations is held is not known here, so the
    # delete targets the collection and the ids are offered as the choice.
    assert f"{AUTHS_URL}/" in text[delete:]
    assert "finance-freee" in text[text.index("```bash") : delete]
    # The bind curl at the end is the generic template's; the unlink must
    # come with its own PATCH before it, not borrow that one.
    assert text.count("?updateMask=authorizationConfig") == 2
    # One command does the whole round trip when the holder is under the
    # same engine; the notice offers it before the steps by hand.
    assert "gete register finance --reset-authorization finance-freee" in text


def test_other_update_errors_fail_that_agent(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {
            "agents": [
                {
                    "name": "agents/7",
                    "adkAgentDefinition": {
                        "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
                    },
                }
            ]
        },
    )
    gcp.route(
        "PATCH",
        "https://discoveryengine.googleapis.com/v1alpha/agents/7",
        GcpError(403, "PERMISSION_DENIED"),
    )
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert summary.failed == ["finance"]


def test_duplicate_registrations_are_not_touched(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    agent = {
        "name": "agents/7",
        "adkAgentDefinition": {
            "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
        },
    }
    gcp.route("GET", AGENTS_URL, {"agents": [agent, {**agent, "name": "agents/8"}]})
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert gcp.writes("PATCH") == [] or all(
        not u.endswith(("agents/7", "agents/8")) for u, _, _ in gcp.writes("PATCH")
    )
    assert summary.needs_human == ["finance"]
    assert "2" in (tmp_path / "n.md").read_text()


def test_one_failing_agent_does_not_stop_the_others(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    broken = {
        **FINANCE,
        "name": "broken",
        "connections": ["github"],
    }  # no github secrets routed
    summary = register_project(
        project_with(project, broken, FINANCE), gcp, tmp_path / "n.md"
    )
    assert summary.failed == ["broken"]
    assert summary.needs_human == ["finance"]


def test_agents_without_registration_are_skipped(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    plain = {"name": "plain", "display_name": "P", "description": "D"}
    summary = register_project(project_with(project, plain), gcp, tmp_path / "n.md")
    assert summary.skipped == ["plain"]
    assert gcp.calls == []


def test_notices_are_appended_not_overwritten(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Three new agents in one release must leave three notices."""
    notice = tmp_path / "n.md"
    notice.write_text("### earlier\n")
    register_project(project_with(project, FINANCE), gcp, notice)
    text = notice.read_text()
    assert text.startswith("### earlier\n")
    assert "Finance" in text


def test_project_number_is_looked_up_when_not_declared(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    project.write_project(
        {"version": 1, "project": "example-project", "location": "us-central1"}
    )
    project.write_agent("finance", FINANCE)
    gcp.route(
        "GET",
        "https://cloudresourcemanager.googleapis.com/v1/projects/example-project",
        {"projectNumber": NUMBER},
    )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == []
    assert any(url == AUTHS_URL for url, _, _ in gcp.writes("POST"))


def test_notice_template_can_be_replaced(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    template = project.root / "notice.md.tmpl"
    template.write_text("CUSTOM {display_name} -> {reasoning_engine}\n")
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER},
            "registration": {"notice_template": "./notice.md.tmpl"},
        }
    )
    project.write_agent("finance", FINANCE)
    register_project(load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md")
    assert (tmp_path / "n.md").read_text().startswith("CUSTOM Finance -> " + ENGINE)


def test_curl_in_the_notice_binds_exactly_the_declared_authorizations(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    text = (tmp_path / "n.md").read_text()
    assert (
        json.dumps(
            {
                "authorizationConfig": {
                    "toolAuthorizations": [f"{GE}/authorizations/finance-freee"]
                }
            }
        )
        in text
    )


def test_a_name_that_matches_no_agent_is_an_error(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Silence would let a typo in CD look like a successful registration."""
    with pytest.raises(DeclarationError, match="financee"):
        register_project(
            project_with(project, FINANCE), gcp, tmp_path / "n.md", ["financee"]
        )


# --- resetting an authorization


class LiveBindings:
    """One registration and the authorizations under the parent, answered
    from state the writes change, so a read after a write shows what it
    would show live. Deleting a bound authorization is refused the way
    Gemini Enterprise refuses it."""

    def __init__(
        self,
        gcp: FakeGcp,
        *,
        bound: list[str],
        existing: list[str],
        registration: str = "agents/7",
    ) -> None:
        self.bound = list(bound)
        self.existing = list(existing)
        self.registration = registration
        gcp.route("GET", AGENTS_URL, lambda body: {"agents": [self.agent()]})
        gcp.route("PATCH", f"{DISCOVERY}/{registration}", self.patch)
        gcp.route(
            "GET",
            AUTHS_URL,
            lambda body: {"authorizations": [{"name": n} for n in self.existing]},
        )
        gcp.route("POST", AUTHS_URL, self.post)
        for name in existing:
            gcp.route("DELETE", f"{DISCOVERY}/{name}", self.delete(name))

    def agent(self) -> dict[str, Any]:
        return {
            "name": self.registration,
            "adkAgentDefinition": {
                "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
            },
            "authorizationConfig": {"toolAuthorizations": list(self.bound)},
        }

    def patch(self, body: dict[str, Any]) -> dict[str, Any]:
        config = body.get("authorizationConfig") or {}
        self.bound = list(config.get("toolAuthorizations") or [])
        return {}

    def post(self, body: dict[str, Any]) -> dict[str, Any]:
        self.existing.append(body["name"])
        return {}

    def delete(self, name: str) -> Any:
        def handler(body: Any) -> Any:
            if name in self.bound:
                return GcpError(
                    400,
                    "FAILED_PRECONDITION: Authorization is linked to a resource "
                    f"and cannot be deleted: {self.registration}",
                )
            self.existing.remove(name)
            return {}

        return handler


def writes_in_order(gcp: FakeGcp) -> list[tuple[str, str]]:
    return [(m, url.rsplit("/", 1)[-1]) for m, url, _, _ in gcp.calls if m != "GET"]


def test_a_reset_unlinks_deletes_recreates_and_binds_again_in_that_order(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """A bound authorization cannot be deleted, and an agent without its
    authorization cannot be used, so the run ends where it started: bound,
    to a new authorization nobody has approved yet."""
    resource = f"{GE}/authorizations/finance-freee"
    live = LiveBindings(gcp, bound=[resource], existing=[resource])
    summary = register_project(
        project_with(project, FINANCE), gcp, tmp_path / "n.md", reset=["finance-freee"]
    )
    assert summary.failed == []
    assert writes_in_order(gcp) == [
        ("PATCH", "7"),
        ("DELETE", "finance-freee"),
        ("POST", "authorizations"),
        ("PATCH", "7"),
    ]
    unlink = gcp.writes("PATCH")[0]
    assert unlink[1] == {"updateMask": "authorizationConfig"}
    assert unlink[2] == {"authorizationConfig": {}}
    assert live.existing == [resource]
    assert live.bound == [resource]
    assert summary.registered == ["finance"]
    assert any("approve" in line for line in summary.messages)


def test_a_reset_name_outside_the_declared_authorizations_is_refused(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The reset deletes; a typo must not reach for whatever it happens to name."""
    with pytest.raises(DeclarationError, match="finance-github") as raised:
        register_project(
            project_with(project, FINANCE),
            gcp,
            tmp_path / "n.md",
            reset=["finance-github"],
        )
    # The names that would have been accepted are the help.
    assert "finance-freee" in str(raised.value)
    assert gcp.writes("DELETE") == []


def test_a_reset_for_an_agent_left_out_by_the_names_is_refused(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Deleting it and then not recreating it would leave the agent unusable."""
    other = {**FINANCE, "name": "other", "display_name": "Other"}
    with pytest.raises(DeclarationError, match="finance-freee"):
        register_project(
            project_with(project, FINANCE, other),
            gcp,
            tmp_path / "n.md",
            ["other"],
            reset=["finance-freee"],
        )
    assert gcp.writes("DELETE") == []


def test_a_reset_leaves_the_agents_other_authorizations_bound(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Dropping every binding for a moment would refuse the other connections'
    users mid-run for nothing; only the one being reset leaves."""
    freee = f"{GE}/authorizations/finance-freee"
    github = f"{GE}/authorizations/finance-github"
    for name in ("client-id", "client-secret"):
        gcp.route(
            "GET",
            f"{SECRETS}/ge-oauth-github-{name}/versions/latest:access",
            secret(name),
        )
    gcp.route("PATCH", f"{AUTHS_URL}/finance-github", {})
    live = LiveBindings(gcp, bound=[freee, github], existing=[freee, github])
    two = {**FINANCE, "connections": ["freee", "github"]}
    summary = register_project(
        project_with(project, two), gcp, tmp_path / "n.md", reset=["finance-freee"]
    )
    assert summary.failed == []
    unlink = gcp.writes("PATCH")[0]
    assert unlink[2] == {"authorizationConfig": {"toolAuthorizations": [github]}}
    assert gcp.writes("DELETE") == [(f"{DISCOVERY}/{freee}", None, None)]
    assert sorted(live.bound) == [freee, github]
    assert sorted(live.existing) == [freee, github]


def test_a_reset_of_an_authorization_already_gone_still_recreates_and_binds(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Half a reset - deleted by hand, never recreated - is the state the
    flag exists to get out of; it must not stop there a second time."""
    resource = f"{GE}/authorizations/finance-freee"
    live = LiveBindings(gcp, bound=[], existing=[])
    gcp.route("DELETE", f"{DISCOVERY}/{resource}", GcpError(404, "not found"))
    summary = register_project(
        project_with(project, FINANCE), gcp, tmp_path / "n.md", reset=["finance-freee"]
    )
    assert summary.failed == []
    assert writes_in_order(gcp) == [
        ("DELETE", "finance-freee"),
        ("POST", "authorizations"),
        ("PATCH", "7"),
    ]
    assert live.existing == [resource]
    assert live.bound == [resource]


def test_a_reset_unlinks_from_a_registration_left_behind_by_another_agent(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The in_use case: a registration nobody uses any more still holds the
    authorization, and it would refuse the delete like any other holder."""
    resource = f"{GE}/authorizations/finance-freee"
    live = LiveBindings(
        gcp, bound=[resource], existing=[resource], registration="agents/old"
    )
    leftover = live.agent()
    leftover["adkAgentDefinition"] = {
        "provisionedReasoningEngine": {"reasoningEngine": "reasoningEngines/gone"}
    }
    own = {
        "name": "agents/7",
        "adkAgentDefinition": {
            "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
        },
    }
    gcp.route(
        "GET",
        AGENTS_URL,
        lambda body: {
            "agents": [
                {**leftover, "authorizationConfig": {"toolAuthorizations": live.bound}},
                own,
            ]
        },
    )
    gcp.route("PATCH", f"{DISCOVERY}/agents/7", {})
    summary = register_project(
        project_with(project, FINANCE), gcp, tmp_path / "n.md", reset=["finance-freee"]
    )
    assert summary.failed == []
    assert writes_in_order(gcp) == [
        ("PATCH", "old"),
        ("DELETE", "finance-freee"),
        ("POST", "authorizations"),
        ("PATCH", "7"),
    ]
    assert live.bound == []
    assert any("unlinked finance-freee from old" in line for line in summary.messages)


def test_a_reset_binds_again_even_when_the_agent_list_is_a_step_behind(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The bind cannot rest on the list having caught up with the unlink: a
    list still naming the binding that was just removed would end the run
    with the agent short of its authorization and nothing said about it."""
    resource = f"{GE}/authorizations/finance-freee"
    behind = {
        "name": "agents/7",
        "adkAgentDefinition": {
            "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
        },
        "authorizationConfig": {"toolAuthorizations": [resource]},
    }
    gcp.route("GET", AGENTS_URL, lambda body: {"agents": [behind]})
    gcp.route("PATCH", f"{DISCOVERY}/agents/7", {})
    gcp.route("DELETE", f"{DISCOVERY}/{resource}", {})
    summary = register_project(
        project_with(project, FINANCE), gcp, tmp_path / "n.md", reset=["finance-freee"]
    )
    assert summary.failed == []
    assert writes_in_order(gcp) == [
        ("PATCH", "7"),
        ("DELETE", "finance-freee"),
        ("POST", "authorizations"),
        ("PATCH", "7"),
    ]
    assert gcp.writes("PATCH")[-1][2]["authorizationConfig"] == {
        "toolAuthorizations": [resource]
    }


def test_a_reset_for_an_agent_without_an_engine_is_refused(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The run skips an agent that declares no engine, so the reset would be
    dropped without a word and read as done."""
    homeless = {key: value for key, value in FINANCE.items() if key != "registration"}
    with pytest.raises(DeclarationError, match="finance-freee"):
        register_project(
            project_with(project, homeless),
            gcp,
            tmp_path / "n.md",
            reset=["finance-freee"],
        )
    assert gcp.writes("DELETE") == []


def test_a_refused_delete_says_the_authorization_is_unlinked_by_now(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """A registration under another engine holds it too, and the unlink does
    not reach that far. The agent is short of the binding until the next run,
    which is what the operator has to be told."""
    resource = f"{GE}/authorizations/finance-freee"
    LiveBindings(gcp, bound=[resource], existing=[resource])
    gcp.route(
        "DELETE",
        f"{DISCOVERY}/{resource}",
        GcpError(400, "FAILED_PRECONDITION: Authorization is linked to a resource"),
    )
    summary = register_project(
        project_with(project, FINANCE), gcp, tmp_path / "n.md", reset=["finance-freee"]
    )
    assert summary.failed == ["finance"]
    assert gcp.writes("POST") == []
    assert any(
        "cannot delete authorization finance-freee" in line and "unlinked" in line
        for line in summary.messages
    )


def test_a_reset_ignores_an_id_no_authorization_could_carry(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Another agent's name and connection are too long together to be an
    authorization id at all. Reading the ids must not turn that into a crash
    for a reset that names neither of them."""
    long_named = {**FINANCE, "name": "a" * 60, "display_name": "Long"}
    with pytest.raises(DeclarationError, match="finance-github"):
        register_project(
            project_with(project, FINANCE, long_named),
            gcp,
            tmp_path / "n.md",
            ["finance"],
            reset=["finance-github"],
        )


def test_a_skipped_agent_says_why(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    plain = {"name": "plain", "display_name": "P", "description": "D"}
    summary = register_project(project_with(project, plain), gcp, tmp_path / "n.md")
    assert any("plain" in line and "engine" in line for line in summary.messages)


def test_the_console_link_points_at_the_declared_location(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The parent uses gemini_enterprise.location, so the link has to as well."""
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER, "location": "eu"},
        }
    )
    project.write_agent("finance", FINANCE)
    gcp.route(
        "GET",
        f"https://discoveryengine.googleapis.com/v1alpha/projects/{NUMBER}/locations/eu"
        "/collections/default_collection/engines/app_1/assistants/default_assistant"
        "/agents",
        {"agents": []},
    )
    gcp.route(
        "GET",
        f"https://discoveryengine.googleapis.com/v1alpha/projects/{NUMBER}"
        "/locations/eu/authorizations",
        {"authorizations": []},
    )
    gcp.route(
        "POST",
        f"https://discoveryengine.googleapis.com/v1alpha/projects/{NUMBER}"
        "/locations/eu/authorizations",
        {},
    )
    register_project(load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md")
    assert "locations/eu/engines/app_1" in (tmp_path / "n.md").read_text()


def test_a_notice_template_with_an_unknown_placeholder_is_reported(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    template = project.root / "notice.md.tmpl"
    template.write_text("CUSTOM {display_nmae}\n")
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER},
            "registration": {"notice_template": "./notice.md.tmpl"},
        }
    )
    project.write_agent("finance", FINANCE)
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == ["finance"]
    assert any("display_nmae" in line for line in summary.messages)


def test_pkce_is_carried_to_the_authorization_when_the_connection_asks() -> None:
    """Some authorization servers refuse a code exchange without a verifier."""
    body = authorization_body(GE, "finance-agent", _with_pkce(True), "id-1", "s")
    assert body["serverSideOauth2"]["pkceVerificationEnabled"] is True


def test_without_pkce_the_authorization_says_nothing_about_it() -> None:
    """serverSideOauth2 is replaced whole on update, so absent is off."""
    body = authorization_body(GE, "finance-agent", _with_pkce(False), "id-1", "s")
    assert "pkceVerificationEnabled" not in body["serverSideOauth2"]


def _with_pkce(enabled: bool) -> Connection:
    oauth: dict[str, Any] = {
        "authorization_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "scopes": {},
    }
    if enabled:
        oauth["pkce"] = True
    return Connection.from_mapping(
        {"id": "example", "display_name": "Example", "oauth": oauth}
    )


def project_with_github_app(project: ProjectBuilder, agent: dict[str, Any]) -> Any:
    project.write_project(
        {
            "version": 1,
            "project": "example-project",
            "location": "us-central1",
            "gemini_enterprise": {"project_number": NUMBER},
            "connections": {
                "github-app": {
                    "app": {
                        "app_id": "123",
                        "private_key_secret": "ge-github-app-private-key",
                        "repositories": ["example-org/requests"],
                        "permissions": {"issues": "read"},
                    }
                }
            },
        }
    )
    project.write_agent(agent["name"], agent)
    return load_project(project.root / "gete.yaml")


def test_an_app_connection_gets_no_authorization(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Nobody approves an App connection: gete issues its tokens, so there is
    no consent screen to send anyone to and no OAuth client to read."""
    loaded = project_with_github_app(
        project, {**FINANCE, "connections": ["freee", "github-app"]}
    )
    notice = tmp_path / "n.md"
    summary = register_project(loaded, gcp, notice)
    assert summary.failed == []
    posts = gcp.writes("POST")
    assert [post[1] for post in posts] == [{"authorizationId": "finance-freee"}]
    assert not any("github-app" in url for _, url, _, _ in gcp.calls)
    assert "finance-github-app" not in notice.read_text()


def test_an_app_connection_has_no_authorization_to_reset(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    loaded = project_with_github_app(
        project, {**FINANCE, "connections": ["freee", "github-app"]}
    )
    with pytest.raises(DeclarationError, match="finance-github-app"):
        register_project(loaded, gcp, tmp_path / "n.md", reset=["finance-github-app"])
    assert gcp.writes("DELETE") == []


def test_an_app_connection_has_no_authorization_body() -> None:
    """register may run without validate; nothing may reach Gemini Enterprise
    claiming users approve a connection nobody authorizes."""
    with pytest.raises(DeclarationError, match="issues its own tokens"):
        authorization_body(GE, "finance", CATALOG.get("github-app"), "c", "s")


# --- engines named in gete.yaml

NAMED_ENGINES: dict[str, Any] = {
    "version": 1,
    "project": "example-project",
    "location": "us-central1",
    "gemini_enterprise": {"project_number": NUMBER, "engines": {"sales": "app_1"}},
}


def test_an_engine_named_in_gete_yaml_is_resolved_to_its_id(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    project.write_project(NAMED_ENGINES)
    project.write_agent(
        "finance",
        {**FINANCE, "registration": {"gemini_enterprise": {"engine": "sales"}}},
    )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == []
    assert summary.needs_human == ["finance"]
    # The agent list is read under the id, and the notice sends the person there.
    assert any(url == AGENTS_URL for _, url, _, _ in gcp.calls)
    assert "engines/app_1/" in (tmp_path / "n.md").read_text()


def test_the_summary_names_the_engine_and_the_id_behind_it(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    project.write_project(NAMED_ENGINES)
    project.write_agent(
        "finance",
        {**FINANCE, "registration": {"gemini_enterprise": {"engine": "sales"}}},
    )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert "finance: Gemini Enterprise engine sales (app_1)" in summary.messages


def test_the_summary_names_the_engine_by_id_when_that_is_what_the_agent_wrote(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert "finance: Gemini Enterprise engine app_1" in summary.messages


def test_a_name_no_engine_carries_fails_that_agent_before_anything_is_read(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """register can run without validate, and the id written here is exactly
    the copy-paste naming the engines exists to refuse."""
    project.write_project(NAMED_ENGINES)
    project.write_agent(
        "finance",
        {**FINANCE, "registration": {"gemini_enterprise": {"engine": "app_1"}}},
    )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == ["finance"]
    assert any("'app_1'" in line and "sales" in line for line in summary.messages)
    assert gcp.calls == []
    assert not (tmp_path / "n.md").exists()


def test_an_agent_below_an_engines_directory_registers_with_that_engine(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """The directory names the engine; the agent carries no registration block."""
    project.write_project(NAMED_ENGINES)
    project.write_agent(
        "sales/finance", {k: v for k, v in FINANCE.items() if k != "registration"}
    )
    summary = register_project(
        load_project(project.root / "gete.yaml"), gcp, tmp_path / "n.md"
    )
    assert summary.failed == []
    assert summary.skipped == []
    assert "finance: Gemini Enterprise engine sales (app_1)" in summary.messages
    assert any(url == AGENTS_URL for _, url, _, _ in gcp.calls)


# --- access: the agentUser binding of the registration


REGISTRATION = (
    f"{GE}/collections/default_collection/engines/app_1"
    "/assistants/default_assistant/agents/7"
)
POLICY_URL = f"{DISCOVERY}/{REGISTRATION}"
OWNER = {
    "role": "roles/discoveryengine.agentOwner",
    "members": ["user:owner@example.com"],
}


def policy_writes(gcp: FakeGcp) -> list[tuple[str, Any, Any]]:
    return [w for w in gcp.writes("POST") if w[0].endswith(":setIamPolicy")]


def user_binding(*members: str) -> dict[str, Any]:
    return {"role": "roles/discoveryengine.agentUser", "members": list(members)}


def test_policy_with_users_rewrites_only_the_agent_user_binding() -> None:
    conditional = {
        **user_binding("user:temp@example.com"),
        "condition": {"expression": "request.time < timestamp('2027-01-01T00:00:00Z')"},
    }
    policy = {
        "version": 3,
        "etag": "BwZ=",
        "bindings": [OWNER, user_binding("user:old@example.com"), conditional],
    }
    updated = policy_with_users(policy, ["group:team@example.com"])
    assert updated == {
        "version": 3,
        "etag": "BwZ=",
        "bindings": [OWNER, user_binding("group:team@example.com"), conditional],
    }


def test_policy_with_users_carries_the_version_it_read() -> None:
    """The write goes back with the version the read returned, not one gete picks."""
    updated = policy_with_users(
        {"version": 1, "etag": "e", "bindings": [OWNER]}, ["group:a@example.com"]
    )
    assert updated is not None
    assert updated["version"] == 1
    assert updated["bindings"] == [OWNER, user_binding("group:a@example.com")]


def test_policy_with_users_is_none_when_the_users_already_match() -> None:
    policy = {
        "bindings": [OWNER, user_binding("group:b@example.com", "group:a@example.com")]
    }
    assert (
        policy_with_users(policy, ["group:a@example.com", "group:b@example.com"])
        is None
    )


def test_policy_with_users_merges_a_role_split_over_two_bindings() -> None:
    policy = {
        "bindings": [
            user_binding("group:a@example.com"),
            OWNER,
            user_binding("group:b@example.com"),
        ]
    }
    updated = policy_with_users(policy, ["group:a@example.com", "group:b@example.com"])
    assert updated is not None
    assert updated["bindings"] == [
        user_binding("group:a@example.com", "group:b@example.com"),
        OWNER,
    ]


def registered_agent(**fields: Any) -> dict[str, Any]:
    return {
        "name": REGISTRATION,
        "adkAgentDefinition": {
            "provisionedReasoningEngine": {"reasoningEngine": ENGINE}
        },
        "authorizationConfig": {
            "toolAuthorizations": [f"{GE}/authorizations/finance-freee"]
        },
        **fields,
    }


FINANCE_FOR_TEAM: dict[str, Any] = {
    **FINANCE,
    "access": {"users": ["group:team@example.com"]},
}


def test_without_access_the_policy_is_never_read(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Users granted in the console stay; a release that only bumps gete
    must not drop them."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert summary.failed == []
    assert not any("IamPolicy" in url for _, url, _, _ in gcp.calls)


def test_declared_access_replaces_the_users_and_keeps_the_rest(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {
            "version": 1,
            "etag": "BwZ=",
            "bindings": [OWNER, user_binding("user:old@example.com")],
        },
    )
    gcp.route("POST", f"{POLICY_URL}:setIamPolicy", {})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    reads = [params for m, url, params, _ in gcp.calls if url.endswith(":getIamPolicy")]
    assert reads == [{"options.requestedPolicyVersion": 3}]
    assert policy_writes(gcp) == [
        (
            f"{POLICY_URL}:setIamPolicy",
            None,
            {
                "policy": {
                    "version": 1,
                    "etag": "BwZ=",
                    "bindings": [OWNER, user_binding("group:team@example.com")],
                }
            },
        )
    ]
    assert summary.failed == []
    assert summary.registered == ["finance"]
    assert "finance: access set to group:team@example.com" in summary.messages


def test_access_already_in_place_is_not_written(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {"etag": "e", "bindings": [OWNER, user_binding("group:team@example.com")]},
    )
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert policy_writes(gcp) == []
    assert "finance: access is current" in summary.messages


def test_access_is_set_after_the_registration_is_updated(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent(authorizationConfig={})]})
    gcp.route("PATCH", f"{DISCOVERY}/{REGISTRATION}", {})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"etag": "e", "bindings": [OWNER]})
    gcp.route("POST", f"{POLICY_URL}:setIamPolicy", {})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    order = [
        (method, url)
        for method, url, _, _ in gcp.calls
        if (method, url)
        in {
            ("PATCH", f"{DISCOVERY}/{REGISTRATION}"),
            ("POST", f"{POLICY_URL}:setIamPolicy"),
        }
    ]
    assert order == [
        ("PATCH", f"{DISCOVERY}/{REGISTRATION}"),
        ("POST", f"{POLICY_URL}:setIamPolicy"),
    ]
    assert summary.failed == []


@pytest.mark.parametrize(
    "refusal",
    [
        GcpError(400, "authorization finance-freee is used by another agent"),
        GcpError(403, "Gemini Enterprise license is not available"),
    ],
)
def test_access_is_set_while_the_registration_waits_on_a_person(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path, refusal: GcpError
) -> None:
    """Users dropped from access.users must not keep the agent until a person
    has dealt with its authorizations."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent(authorizationConfig={})]})
    gcp.route("PATCH", f"{DISCOVERY}/{REGISTRATION}", refusal)
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"etag": "e", "bindings": [OWNER]})
    gcp.route("POST", f"{POLICY_URL}:setIamPolicy", {})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert summary.needs_human == ["finance"]
    assert summary.failed == []
    assert len(policy_writes(gcp)) == 1
    assert "finance: access set to group:team@example.com" in summary.messages


def test_access_is_not_written_to_duplicate_registrations(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Written to neither, the declared users are not in effect, so the run fails."""
    gcp.route(
        "GET",
        AGENTS_URL,
        {"agents": [registered_agent(), registered_agent(name=f"{REGISTRATION}0")]},
    )
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert not any("IamPolicy" in url for _, url, _, _ in gcp.calls)
    assert summary.needs_human == ["finance"]
    assert summary.failed == ["finance"]
    assert any("finance: cannot set access: 2" in line for line in summary.messages)


def test_duplicate_registrations_without_access_do_not_fail(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {"agents": [registered_agent(), registered_agent(name=f"{REGISTRATION}0")]},
    )
    summary = register_project(project_with(project, FINANCE), gcp, tmp_path / "n.md")
    assert summary.needs_human == ["finance"]
    assert summary.failed == []


def test_a_refused_policy_read_fails_the_agent_and_writes_nothing(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        lambda body: GcpError(403, "permission denied"),
    )
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert policy_writes(gcp) == []
    assert summary.failed == ["finance"]
    assert any(
        "discoveryengine.agents.getIamPolicy" in line for line in summary.messages
    )


@pytest.mark.parametrize("policy", [{"bindings": [OWNER]}, {}])
def test_a_policy_without_an_etag_is_not_written(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path, policy: dict[str, Any]
) -> None:
    """Without the etag the write would overwrite whatever changed meanwhile."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", policy)
    gcp.route("POST", f"{POLICY_URL}:setIamPolicy", {})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert policy_writes(gcp) == []
    assert summary.failed == ["finance"]
    assert any("without an etag" in line for line in summary.messages)


@pytest.mark.parametrize(
    ("status", "message", "hint"),
    [
        (
            403,
            "refused",
            "discoveryengine.agents.getIamPolicy, setIamPolicy and manage",
        ),
        (409, "refused", "run again"),
        (400, "There were concurrent policy changes; the ETag is stale", "run again"),
    ],
)
def test_a_refused_access_write_fails_the_agent_but_not_its_registration(
    project: ProjectBuilder,
    gcp: FakeGcp,
    tmp_path: Path,
    status: int,
    message: str,
    hint: str,
) -> None:
    """Declared users that are not the ones in effect must not pass CD."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"etag": "e", "bindings": [OWNER]})
    gcp.route(
        "POST", f"{POLICY_URL}:setIamPolicy", lambda body: GcpError(status, message)
    )
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert summary.registered == ["finance"]
    assert summary.failed == ["finance"]
    assert any(hint in line for line in summary.messages)


def test_an_owner_among_the_users_is_refused_before_the_write(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"etag": "e", "bindings": [OWNER]})
    agent = {
        **FINANCE,
        "access": {"users": ["user:owner@example.com", "group:team@example.com"]},
    }
    summary = register_project(project_with(project, agent), gcp, tmp_path / "n.md")
    assert policy_writes(gcp) == []
    assert summary.failed == ["finance"]
    assert any("user:owner@example.com owns" in line for line in summary.messages)


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"sharingConfig": {"scope": "ALL_USERS"}}, "scope ALL_USERS"),
        ({"state": "PRIVATE"}, "PRIVATE"),
        ({"sharingConfig": {"scope": "PRIVATE"}}, "sharing is PRIVATE"),
    ],
)
def test_a_registration_its_policy_cannot_restrict_fails_the_agent(
    project: ProjectBuilder,
    gcp: FakeGcp,
    tmp_path: Path,
    fields: dict[str, Any],
    said: str,
) -> None:
    """Writing the users of an agent shared with everyone restricts nothing."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent(**fields)]})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert not any("IamPolicy" in url for _, url, _, _ in gcp.calls)
    assert summary.failed == ["finance"]
    assert any(said in line for line in summary.messages)


@pytest.mark.parametrize(
    "fields",
    [
        {"sharingConfig": {"scope": "RESTRICTED"}, "state": "ENABLED"},
        {"sharingConfig": {"scope": "SCOPE_UNSPECIFIED"}},
        {"sharingConfig": {}},
        {},
    ],
)
def test_a_restricted_registration_is_written(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path, fields: dict[str, Any]
) -> None:
    """SCOPE_UNSPECIFIED behaves as RESTRICTED, and the API leaves the scope
    out when it is that default."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent(**fields)]})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"etag": "e", "bindings": [OWNER]})
    gcp.route("POST", f"{POLICY_URL}:setIamPolicy", {})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert summary.failed == []
    assert len(policy_writes(gcp)) == 1


def test_an_unregistered_agent_says_its_access_waits(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert summary.needs_human == ["finance"]
    assert summary.failed == []
    assert any("finance: access not set" in line for line in summary.messages)


def test_the_new_registration_notice_says_when_declared_access_applies(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Whoever registers the agent may read only the notice, not the run."""
    notice = tmp_path / "n.md"
    register_project(project_with(project, FINANCE_FOR_TEAM), gcp, notice)
    assert "`access.users`" in notice.read_text()


def test_the_new_registration_notice_is_silent_on_access_not_declared(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    notice = tmp_path / "n.md"
    register_project(project_with(project, FINANCE), gcp, notice)
    assert "`access.users`" not in notice.read_text()


def test_access_dump_prints_a_block_to_paste_and_reads_only(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {"agents": [registered_agent(sharingConfig={"scope": "RESTRICTED"})]},
    )
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {
            "bindings": [
                OWNER,
                user_binding("user:b@example.com", "group:a@example.com"),
            ]
        },
    )
    reading = read_project_access(project_with(project, FINANCE), gcp)
    assert reading.unread == []
    assert reading.lines == [
        "# finance: registration 7, sharing RESTRICTED",
        "#   left as is: roles/discoveryengine.agentOwner: user:owner@example.com",
        "#   agent.yaml declares no access",
        "access:",
        "  users:",
        "    - group:a@example.com",
        "    - user:b@example.com",
    ]
    assert [m for m, _, _, _ in gcp.calls if m != "GET"] == []


def test_access_dump_compares_with_the_declaration(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {"bindings": [user_binding("group:team@example.com")]},
    )
    lines = read_project_access(project_with(project, FINANCE_FOR_TEAM), gcp).lines
    assert "#   agent.yaml declares these users" in lines
    assert "#   agent.yaml declares other users; register replaces these" not in lines


def test_access_dump_says_when_the_declaration_differs(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {"bindings": [user_binding("group:other@example.com")]},
    )
    lines = read_project_access(project_with(project, FINANCE_FOR_TEAM), gcp).lines
    assert "#   agent.yaml declares other users; register replaces these" in lines
    assert "#   agent.yaml declares these users" not in lines


def test_access_dump_without_a_binding_says_register_adds_the_declared_users(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"bindings": [OWNER]})
    lines = read_project_access(project_with(project, FINANCE_FOR_TEAM), gcp).lines
    assert lines[-1] == "#   no agentUser binding; register adds the declared users"
    assert not any("declares other users" in line for line in lines)


def test_access_dump_leaves_a_conditional_binding_out_of_the_block(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {
            "bindings": [
                user_binding("group:a@example.com"),
                {
                    **user_binding("user:temp@example.com"),
                    "condition": {"expression": "true"},
                },
            ]
        },
    )
    lines = read_project_access(project_with(project, FINANCE), gcp).lines
    assert (
        "#   left as is: roles/discoveryengine.agentUser (conditional): "
        "user:temp@example.com"
    ) in lines
    assert "    - user:temp@example.com" not in lines
    assert "    - group:a@example.com" in lines


def test_access_dump_comments_out_what_access_users_cannot_name(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    """Pasted, a deleted user or allUsers would fail the agent's schema."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {
            "bindings": [
                user_binding(
                    "group:a@example.com",
                    "deleted:user:gone@example.com?uid=123",
                    "allUsers",
                )
            ]
        },
    )
    lines = read_project_access(project_with(project, FINANCE), gcp).lines
    assert lines[-5:] == [
        "#   not declarable: allUsers",
        "#   not declarable: deleted:user:gone@example.com?uid=123",
        "access:",
        "  users:",
        "    - group:a@example.com",
    ]


def test_access_dump_reads_only_the_named_agents(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route("GET", f"{POLICY_URL}:getIamPolicy", {"bindings": []})
    unlisted = {**FINANCE, "name": "notes", "registration": {}}
    lines = read_project_access(
        project_with(project, FINANCE, unlisted), gcp, ["finance"]
    ).lines
    assert lines[0].startswith("# finance: registration 7")
    assert not any("notes" in line for line in lines)


def test_access_dump_of_an_unregistered_agent(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    reading = read_project_access(project_with(project, FINANCE), gcp)
    assert reading.lines == ["# finance: not registered yet"]
    assert reading.unread == []


def test_access_dump_cannot_pick_between_duplicate_registrations(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route(
        "GET",
        AGENTS_URL,
        {"agents": [registered_agent(), registered_agent(name=f"{REGISTRATION}0")]},
    )
    reading = read_project_access(project_with(project, FINANCE), gcp)
    assert reading.lines == [
        "# finance: 2 registrations point at the reasoning engine; "
        "cannot tell which one to read"
    ]
    assert reading.unread == ["finance"]
    assert not any("IamPolicy" in url for _, url, _, _ in gcp.calls)


def test_access_dump_goes_on_past_an_agent_it_cannot_read(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        lambda body: GcpError(403, "permission denied"),
    )
    unlisted = {**FINANCE, "name": "notes", "registration": {}}
    reading = read_project_access(project_with(project, FINANCE, unlisted), gcp)
    assert any(line.startswith("# finance: cannot read:") for line in reading.lines)
    assert "# notes: not listed in any engine" in reading.lines
    assert reading.unread == ["finance"]


@pytest.mark.parametrize("written", [True, False])
def test_a_conditional_user_binding_that_remains_is_named(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path, written: bool
) -> None:
    """Otherwise the run reads as if the declared users were everyone."""
    conditional = {
        **user_binding("user:temp@example.com"),
        "condition": {"expression": "true"},
    }
    plain = [user_binding("group:team@example.com")] if not written else []
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        {"etag": "e", "bindings": [OWNER, *plain, conditional]},
    )
    gcp.route("POST", f"{POLICY_URL}:setIamPolicy", {})
    summary = register_project(
        project_with(project, FINANCE_FOR_TEAM), gcp, tmp_path / "n.md"
    )
    assert len(policy_writes(gcp)) == (1 if written else 0)
    assert summary.messages[-1] == (
        "finance: a conditional agentUser binding also remains: user:temp@example.com"
    )


def test_access_without_an_engine_says_it_is_not_set(
    project: ProjectBuilder, gcp: FakeGcp, tmp_path: Path
) -> None:
    """Never registered, the agent is used by nobody, so the run still passes."""
    agent = {**FINANCE_FOR_TEAM, "registration": {}}
    summary = register_project(project_with(project, agent), gcp, tmp_path / "n.md")
    assert summary.skipped == ["finance"]
    assert summary.failed == []
    assert any(line.startswith("finance: access not set") for line in summary.messages)


def test_access_dump_comments_out_every_line_of_an_error(
    project: ProjectBuilder, gcp: FakeGcp
) -> None:
    """A second line left bare would break the YAML the block is pasted into."""
    gcp.route("GET", AGENTS_URL, {"agents": [registered_agent()]})
    gcp.route(
        "GET",
        f"{POLICY_URL}:getIamPolicy",
        lambda body: GcpError(403, "permission denied\n  reason: IAM_PERMISSION"),
    )
    reading = read_project_access(project_with(project, FINANCE), gcp)
    assert len(reading.lines) > 1
    assert all(line.startswith("#") for line in reading.lines)
    assert yaml.safe_load("\n".join(reading.lines)) is None

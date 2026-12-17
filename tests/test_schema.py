"""Shape of the declarations. The JSON Schemas decide what a document may say."""

import re
from pathlib import Path
from typing import Any

import pytest

from gete.declaration import read_yaml
from gete.errors import DeclarationError
from gete.schema import load_schema, validate_document

GETE: dict[str, Any] = {
    "version": 1,
    "project": "example-project",
    "location": "us-central1",
}

AGENT: dict[str, Any] = {
    "name": "mail-triage-agent",
    "display_name": "Mail triage",
    "description": "Sorts pasted mail by urgency",
    "model": "gemini-2.5-flash",
    "instruction": "./instruction.md",
}

CONNECTION: dict[str, Any] = {
    "id": "example",
    "display_name": "Example",
    "hosts": ["api.example.com"],
    "oauth": {
        "authorization_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "scopes": {"read": "Read data"},
    },
}

POLICY: list[dict[str, Any]] = [
    {"name": "baseline", "when": "always", "instruction_prefix": "Be brief."}
]

MCP_TOOL: dict[str, Any] = {"mcp": {"url": "https://mcp.example.com/mcp"}}

OPENAPI_TOOL: dict[str, Any] = {
    "openapi": {
        "spec": "./specs/example.yaml",
        "connection": "example",
        "operations": ["ListThings"],
    }
}


@pytest.mark.parametrize(
    ("kind", "document"),
    [("gete", GETE), ("agent", AGENT), ("connection", CONNECTION), ("policy", POLICY)],
)
def test_minimal_documents_pass(kind: str, document: Any) -> None:
    validate_document(kind, document, source="doc.yaml")


@pytest.mark.parametrize(
    ("kind", "document"),
    [
        ("gete", {**GETE, "projcet": "typo"}),
        ("agent", {**AGENT, "instructions": "typo"}),
        ("connection", {**CONNECTION, "host": ["typo"]}),
        ("policy", [{**POLICY[0], "whem": "always"}]),
    ],
)
def test_unknown_keys_are_rejected_instead_of_ignored(kind: str, document: Any) -> None:
    """A misspelled key must not look like it took effect."""
    with pytest.raises(DeclarationError):
        validate_document(kind, document, source="doc.yaml")


def test_errors_name_the_source_and_the_path() -> None:
    with pytest.raises(
        DeclarationError, match=r"(?s)agent\.yaml.*runtime\.agent_engine\.min_instances"
    ):
        validate_document(
            "agent",
            {**AGENT, "runtime": {"agent_engine": {"min_instances": -1}}},
            source=Path("agents/x/agent.yaml"),
        )


def test_gete_location_global_is_rejected() -> None:
    """Agent Engine has no global region; the API would reject it much later."""
    with pytest.raises(DeclarationError, match="location"):
        validate_document("gete", {**GETE, "location": "global"}, source="gete.yaml")


@pytest.mark.parametrize(
    "location", ["us central1", "US-CENTRAL1", "-us-central1", "evil.com", "us-"]
)
def test_gete_location_must_look_like_a_region(location: str) -> None:
    """It is spliced into the Vertex AI host name, so its shape decides a URL."""
    with pytest.raises(DeclarationError, match="location"):
        validate_document("gete", {**GETE, "location": location}, source="gete.yaml")


@pytest.mark.parametrize("location", ["global", "us", "eu", "us-central1"])
def test_gemini_enterprise_location_accepts_the_regions_it_offers(
    location: str,
) -> None:
    validate_document(
        "gete",
        {**GETE, "gemini_enterprise": {"location": location}},
        source="gete.yaml",
    )


@pytest.mark.parametrize("location", ["Global", "us east1", "../global"])
def test_gemini_enterprise_location_must_look_like_a_region(location: str) -> None:
    """It becomes a path segment of every Discovery Engine URL."""
    with pytest.raises(DeclarationError, match="location"):
        validate_document(
            "gete",
            {**GETE, "gemini_enterprise": {"location": location}},
            source="gete.yaml",
        )


def test_gemini_enterprise_engines_are_named_once_in_gete_yaml() -> None:
    validate_document(
        "gete",
        {
            **GETE,
            "gemini_enterprise": {
                "engines": {"sales": "my-sales-app_1234567890", "support": "app_2"}
            },
        },
        source="gete.yaml",
    )


@pytest.mark.parametrize("name", ["Sales", "my_sales", "-sales", "sales.eu", ""])
def test_an_engine_name_is_shaped_like_a_connection_id(name: str) -> None:
    """One shape for every short name a declaration refers to by."""
    with pytest.raises(DeclarationError, match="engines"):
        validate_document(
            "gete",
            {**GETE, "gemini_enterprise": {"engines": {name: "app_1"}}},
            source="gete.yaml",
        )


@pytest.mark.parametrize("engine", ["../../../authorizations", "app 1", "app/1", ""])
def test_a_named_engines_id_must_still_be_an_identifier(engine: str) -> None:
    """The id goes into the Discovery Engine URL path wherever it is written."""
    with pytest.raises(DeclarationError, match="engines"):
        validate_document(
            "gete",
            {**GETE, "gemini_enterprise": {"engines": {"sales": engine}}},
            source="gete.yaml",
        )


def test_an_empty_engines_block_is_refused() -> None:
    """Declared but naming nothing, it would refuse every agent's engine."""
    with pytest.raises(DeclarationError, match="engines"):
        validate_document(
            "gete", {**GETE, "gemini_enterprise": {"engines": {}}}, source="gete.yaml"
        )


def test_registration_engine_accepts_a_console_id() -> None:
    validate_document(
        "agent",
        {**AGENT, "registration": {"gemini_enterprise": {"engine": "app_1234567890"}}},
        source="agent.yaml",
    )


@pytest.mark.parametrize(
    "engine", ["../../../authorizations", "app 1", "app/1", "-app"]
)
def test_registration_engine_must_be_an_identifier(engine: str) -> None:
    """It is spliced into the Discovery Engine URL path; a slash addresses elsewhere."""
    with pytest.raises(DeclarationError, match="engine"):
        validate_document(
            "agent",
            {**AGENT, "registration": {"gemini_enterprise": {"engine": engine}}},
            source="agent.yaml",
        )


@pytest.mark.parametrize(
    "name", ["Mail-Triage", "mail_triage", "-mail", "mail-", "a" * 64]
)
def test_agent_name_must_be_an_rfc1034_label(name: str) -> None:
    """The name becomes a service account and an authorization id; both need a label."""
    with pytest.raises(DeclarationError, match="name"):
        validate_document("agent", {**AGENT, "name": name}, source="agent.yaml")


def test_a_model_may_name_the_location_it_is_called_in() -> None:
    validate_document(
        "agent",
        {**AGENT, "model": {"id": "gemini-3-flash-preview", "location": "global"}},
        source="agent.yaml",
    )


@pytest.mark.parametrize(
    ("model", "says"),
    [
        ({"id": "gemini-3-flash-preview"}, "'location' is a required property"),
        ({"location": "global"}, "'id' is a required property"),
        ({"id": "", "location": "global"}, "model.id: '' should be non-empty"),
        (
            {"id": "gemini-3-flash-preview", "location": "global", "region": "us"},
            "'region' was unexpected",
        ),
    ],
)
def test_a_model_object_needs_an_id_and_a_location(
    model: dict[str, Any], says: str
) -> None:
    """A model called where the agent runs is written as the plain string instead.

    The message names the key at fault, not the string the object is not.
    """
    with pytest.raises(DeclarationError, match=re.escape(says)):
        validate_document("agent", {**AGENT, "model": model}, source="agent.yaml")


@pytest.mark.parametrize("location", ["Global", "us central1", "../global", "evil.com"])
def test_a_model_location_must_look_like_a_location(location: str) -> None:
    """It becomes part of the endpoint's host name and URL path."""
    with pytest.raises(DeclarationError, match="model"):
        validate_document(
            "agent",
            {**AGENT, "model": {"id": "gemini-3-flash-preview", "location": location}},
            source="agent.yaml",
        )


def test_connections_must_be_unique() -> None:
    with pytest.raises(DeclarationError, match="connections"):
        validate_document(
            "agent", {**AGENT, "connections": ["freee", "freee"]}, source="agent.yaml"
        )


def test_a_connection_entry_may_select_scopes() -> None:
    validate_document(
        "agent",
        {
            **AGENT,
            "connections": [
                "freee",
                {
                    "id": "google",
                    "scopes": ["https://www.googleapis.com/auth/spreadsheets"],
                },
            ],
        },
        source="agent.yaml",
    )


@pytest.mark.parametrize(
    "entry",
    [
        {"scopes": ["https://www.googleapis.com/auth/spreadsheets"]},
        {"id": "google", "scope": ["https://www.googleapis.com/auth/spreadsheets"]},
        {"id": "google", "scopes": []},
        {"id": "google", "scopes": ["a", "a"]},
        {"id": "Google", "scopes": ["a"]},
    ],
)
def test_a_connection_entry_needs_an_id_and_a_real_selection(
    entry: dict[str, Any],
) -> None:
    """An entry that selects nothing is written as the plain string instead."""
    with pytest.raises(DeclarationError, match="connections"):
        validate_document(
            "agent", {**AGENT, "connections": [entry]}, source="agent.yaml"
        )


def test_a_host_may_be_scoped_to_a_path_prefix() -> None:
    """One host can serve unrelated APIs; the entry admits one API's paths."""
    validate_document(
        "connection",
        {
            **CONNECTION,
            "hosts": [
                "www.example.com/api/",
                "www.example.com/up/api/",
                "www.example.com/api.v3/",
            ],
        },
        source="connection.yaml",
    )


@pytest.mark.parametrize(
    "host",
    [
        "www.example.com/../",
        "www.example.com/./",
        "www.example.com/api/../",
        "www.example.com/./api/",
    ],
)
def test_a_path_scoped_host_may_not_contain_dot_segments(host: str) -> None:
    """allows() refuses every request that carries a dot segment, so such an
    entry could never match; refusing it here says so at declaration time."""
    with pytest.raises(DeclarationError, match="hosts"):
        validate_document(
            "connection", {**CONNECTION, "hosts": [host]}, source="connection.yaml"
        )


@pytest.mark.parametrize(
    "host",
    [
        "www.example.com/api",
        "www.example.com/API/",
        "www.example.com//",
        "www.example.com/",
        "Www.example.com/api/",
    ],
)
def test_a_path_scoped_host_ends_in_a_slash_and_stays_lowercase(host: str) -> None:
    """Without the trailing slash /api would also admit /api-and-more."""
    with pytest.raises(DeclarationError, match="hosts"):
        validate_document(
            "connection", {**CONNECTION, "hosts": [host]}, source="connection.yaml"
        )


def test_optional_scopes_map_a_scope_to_its_explanation() -> None:
    oauth = {**CONNECTION["oauth"], "optional_scopes": {"write": "Change data"}}
    validate_document(
        "connection", {**CONNECTION, "oauth": oauth}, source="connection.yaml"
    )


def test_an_optional_scope_needs_a_non_empty_explanation() -> None:
    """The explanation is what the consent screen shows; a blank one hides the grant."""
    oauth = {**CONNECTION["oauth"], "optional_scopes": {"write": ""}}
    with pytest.raises(DeclarationError, match="optional_scopes"):
        validate_document(
            "connection", {**CONNECTION, "oauth": oauth}, source="connection.yaml"
        )


@pytest.mark.parametrize(
    "tool",
    [
        {},
        {"builtin": "google_search", **MCP_TOOL},
        {"mcp": {}},
        {"mcp": {"url": "http://mcp.example.com/mcp"}},
        {"mcp": {"url": "https://mcp.example.com/mcp", "effect": "readonly"}},
        {"mcp": {"url": "https://mcp.example.com/mcp", "allow": []}},
        # A fixed argument is a value; the model's own text is not wrapped.
        *(
            {
                "mcp": {
                    "url": "https://mcp.example.com/mcp",
                    "allow": ["search"],
                    "params": {"search": fixes},
                }
            }
            for fixes in (
                {},
                {"scope": "team-handbook"},
                {"scope": {}},
                # A server reads a null as no value; nothing would be fixed.
                {"scope": {"value": None}},
                {"scope": {"prefix": "x"}},
                {"scope": {"value": "x", "suffix": "y"}},
            )
        ),
        # An empty only would offer a tool the model can write nothing to.
        *(
            {
                "mcp": {
                    "url": "https://mcp.example.com/mcp",
                    "allow": ["search"],
                    "only": {"search": names},
                }
            }
            for names in ([], "query", [""], ["query", "query"])
        ),
        {"python": {"effect": "read"}},
        {"python": "no_colon_here"},
        # openapi needs the spec, the connection, and a choice of operations.
        {"openapi": {"spec": "./spec.yaml"}},
        {"openapi": {**OPENAPI_TOOL["openapi"], "operations": []}},
        {"openapi": {**OPENAPI_TOOL["openapi"], "params": {"ListThings": {}}}},
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                # A fixed parameter is taken away from the model, so there is
                # no value of the model's left to put a prefix in front of.
                "params": {"ListThings": {"q": {"value": "x", "prefix": "y"}}},
            }
        },
        {"openapi": {**OPENAPI_TOOL["openapi"], "params": {"ListThings": {"q": {}}}}},
        # An empty only would expose nothing at all; leaving only out is how
        # everything is exposed.
        {"openapi": {**OPENAPI_TOOL["openapi"], "only": {"ListThings": []}}},
        {"openapi": {**OPENAPI_TOOL["openapi"], "only": {"ListThings": "query"}}},
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                # The client drops absent values, so a fixed null would
                # silently send nothing at all.
                "params": {"ListThings": {"q": {"value": None}}},
            }
        },
        # A token travels to the block's root; plain http would show it around.
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                "base_url": "http://things.example.com",
            }
        },
        # An empty omit list drops nothing; leaving the operation out says so.
        {"openapi": {**OPENAPI_TOOL["openapi"], "omit": {"ListThings": []}}},
        {"openapi": {**OPENAPI_TOOL["openapi"], "omit": {"ListThings": "a.b"}}},
        *(
            {"openapi": {**OPENAPI_TOOL["openapi"], "omit": {"ListThings": [path]}}}
            for path in ("", "a..b", ".a", "a.")
        ),
        # The object form exists for where_empty; without it, a string says it.
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                "omit": {"ListThings": [{"path": "thing.fields"}]},
            }
        },
        # where_empty names one key of each element, never a path.
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                "omit": {
                    "ListThings": [{"path": "thing.fields", "where_empty": "a.b"}]
                },
            }
        },
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                "omit": {
                    "ListThings": [
                        {"path": "thing.fields", "where_empty": "value", "x": 1}
                    ]
                },
            }
        },
    ],
)
def test_tool_must_be_exactly_one_supported_kind(tool: dict[str, Any]) -> None:
    """One key per tool, https for MCP, effect read or write, whole openapi blocks."""
    with pytest.raises(DeclarationError, match="tools"):
        validate_document("agent", {**AGENT, "tools": [tool]}, source="agent.yaml")


@pytest.mark.parametrize(
    "tool",
    [
        {"builtin": "google_search"},
        {**MCP_TOOL},
        {
            "mcp": {
                "url": "https://mcp.example.com/mcp",
                "connection": "freee",
                "headers": {"X-Trace": "${TRACE}"},
                "allow": ["get_deals"],
                "effect": "read",
                "does_not": "Does not create deals",
                "timeout": 10,
            }
        },
        {
            "mcp": {
                "url": "https://mcp.example.com/mcp",
                "allow": ["search"],
                "params": {"search": {"scope": {"value": "team-handbook"}}},
            }
        },
        {
            "mcp": {
                "url": "https://mcp.example.com/mcp",
                "allow": ["search"],
                "only": {"search": ["query"]},
            }
        },
        {"python": "my_agent.agent:TOOLS"},
        {"python": {"ref": "my_agent.agent:TOOLS", "effect": "read"}},
        {**OPENAPI_TOOL},
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                "effect": "read",
                "does_not": "Does not write anything.",
                "params": {
                    "ListThings": {
                        "query": {"prefix": "type:thing ", "suffix": " sorted"},
                        "per_page": {"value": 25},
                    }
                },
                "describe": {"ListThings": "List the things."},
            }
        },
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                # A dotted name reaches into the JSON body.
                "only": {"ListThings": ["query", "thing.note.kind"]},
            }
        },
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                # A multi-API connection has no single root; the block names its own.
                "base_url": "https://things.example.com",
            }
        },
        {
            "openapi": {
                **OPENAPI_TOOL["openapi"],
                "omit": {
                    "ListThings": [
                        "things.fields",
                        {"path": "things.custom_fields", "where_empty": "value"},
                    ]
                },
            }
        },
    ],
)
def test_supported_tool_shapes_pass(tool: dict[str, Any]) -> None:
    validate_document("agent", {**AGENT, "tools": [tool]}, source="agent.yaml")


def test_env_values_must_be_strings() -> None:
    """Agent Engine takes env values as strings; YAML would happily hand over an int."""
    with pytest.raises(DeclarationError, match="env"):
        validate_document(
            "agent",
            {**AGENT, "runtime": {"agent_engine": {"env": {"COMPANY_ID": 123456}}}},
            source="agent.yaml",
        )


def test_policy_when_is_one_of_the_known_conditions() -> None:
    with pytest.raises(DeclarationError, match="when"):
        validate_document(
            "policy", [{"name": "x", "when": "sometimes"}], source="p.yaml"
        )


def test_policy_require_confirmation_is_a_keyword_or_a_tool_list() -> None:
    for value in ("write_tools", "all", ["write_estimate_tag"]):
        validate_document(
            "policy",
            [{"name": "x", "when": "always", "require_confirmation": value}],
            source="p.yaml",
        )
    with pytest.raises(DeclarationError, match="require_confirmation"):
        validate_document(
            "policy",
            [{"name": "x", "when": "always", "require_confirmation": "some"}],
            source="p.yaml",
        )


@pytest.mark.parametrize(
    "patch",
    [
        {"hosts": ["*.example.com"]},
        {"hosts": ["https://api.example.com"]},
        {"docs": "http://example.com"},
        {
            "oauth": {
                **CONNECTION["oauth"],
                "token_url": "http://auth.example.com/token",
            }
        },
        {"oauth": {**CONNECTION["oauth"], "scopes": {"read": ""}}},
        {"mcp": {"url": "http://mcp.example.com"}},
        {"verified": {"gemini_enterprise": "yesterday"}},
    ],
)
def test_connection_rejects_wildcards_plain_http_and_empty_scope_text(
    patch: dict[str, Any],
) -> None:
    """Bare host names, https only, and scope text for the consent screen."""
    with pytest.raises(DeclarationError):
        validate_document("connection", {**CONNECTION, **patch}, source="c.yaml")


def test_the_schema_says_what_a_verified_date_records_and_what_follows() -> None:
    """No behaviour follows from the field, so a reader who meets it has only
    the schema to learn from: what the date stands for, and that gete does
    nothing with it."""
    verified = load_schema("connection")["properties"]["verified"]
    assert "description" in verified
    assert "description" in verified["properties"]["gemini_enterprise"]


def test_connection_messages_declare_the_reauthorization_text() -> None:
    """The prompt is for end users; empty text would show them nothing."""
    validate_document(
        "connection",
        {**CONNECTION, "messages": {"reauthorization": "承認し直してください"}},
        source="c.yaml",
    )
    with pytest.raises(DeclarationError, match="reauthorization"):
        validate_document(
            "connection",
            {**CONNECTION, "messages": {"reauthorization": ""}},
            source="c.yaml",
        )


def test_connection_messages_declare_the_rejected_text() -> None:
    """A refused token has its own text; empty would show the user nothing."""
    validate_document(
        "connection",
        {**CONNECTION, "messages": {"rejected": "管理者に連絡してください"}},
        source="c.yaml",
    )
    with pytest.raises(DeclarationError, match="rejected"):
        validate_document(
            "connection",
            {**CONNECTION, "messages": {"rejected": ""}},
            source="c.yaml",
        )


def test_yaml_dates_stay_strings(tmp_path: Path) -> None:
    """PyYAML would make 2026-08-20 a date object; the schema expects a string."""
    path = tmp_path / "c.yaml"
    path.write_text("verified:\n  gemini_enterprise: 2026-08-20\n")
    assert read_yaml(path) == {"verified": {"gemini_enterprise": "2026-08-20"}}


@pytest.mark.parametrize("url", ["https://", "https:// evil .com/x", "https://a b/c"])
def test_mcp_url_is_held_to_the_same_https_shape_as_connections(url: str) -> None:
    with pytest.raises(DeclarationError, match="tools"):
        validate_document(
            "agent", {**AGENT, "tools": [{"mcp": {"url": url}}]}, source="a.yaml"
        )


def test_redact_patterns_must_be_valid_regular_expressions() -> None:
    """A pattern that does not compile would disable a security control at runtime."""
    policy = [
        {
            "name": "x",
            "when": "always",
            "redact": {"patterns": [{"pattern": "(unclosed", "replacement": "X"}]},
        }
    ]
    with pytest.raises(DeclarationError, match="pattern"):
        validate_document("policy", policy, source="p.yaml")


def test_redact_masks_are_declared_in_the_policy() -> None:
    policy = [
        {
            "name": "x",
            "when": "always",
            "redact": {"masks": {"hidden": "[非表示]", "digits": "[{n}桁]"}},
        }
    ]
    validate_document("policy", policy, source="p.yaml")
    with pytest.raises(DeclarationError, match="digits"):
        validate_document(
            "policy",
            [
                {
                    "name": "x",
                    "when": "always",
                    "redact": {"masks": {"digits": "no-count"}},
                }
            ],
            source="p.yaml",
        )


def test_redact_pattern_may_count_digits_of_a_group() -> None:
    policy = [
        {
            "name": "x",
            "when": "always",
            "redact": {
                "patterns": [
                    {
                        "pattern": "(n: )(\\d+)",
                        "replacement": "\\g<1>{digits}",
                        "digits_group": 2,
                    }
                ]
            },
        }
    ]
    validate_document("policy", policy, source="p.yaml")
    with pytest.raises(DeclarationError, match="digits_group"):
        validate_document(
            "policy",
            [
                {
                    "name": "x",
                    "when": "always",
                    "redact": {
                        "patterns": [
                            {"pattern": "a", "replacement": "b", "digits_group": "two"}
                        ]
                    },
                }
            ],
            source="p.yaml",
        )


ROOTED: dict[str, Any] = {
    "id": "example",
    "display_name": "Example",
    "hosts": [],
    "oauth": {
        "authorization_url": "{base_url}/oauth/authorizations/new",
        "token_url": "{base_url}/oauth/tokens",
        "scopes": {"read": "Read data"},
    },
    "mcp": {"url": "{base_url}/mcp"},
}


def test_connection_urls_may_be_written_around_the_installation_root() -> None:
    """A catalog entry cannot spell a tenant's host, so it leaves a hole for one."""
    validate_document("connection", ROOTED, source="c.yaml")


@pytest.mark.parametrize(
    "url",
    [
        "{base_url}.example.com/oauth",
        "{BASE_URL}/oauth",
        "{base_url}oauth",
        "http://{base_url}/oauth",
        "{other}/oauth",
        "https://api.example.com/?next={base_url}",
        "https://api.example.com/x/{base_url}",
        "{base_url}/a?next={base_url}",
    ],
)
def test_only_the_whole_root_may_be_left_open(url: str) -> None:
    """Half a host is not a root: what fills it would decide part of the name."""
    with pytest.raises(DeclarationError):
        validate_document(
            "connection",
            {**ROOTED, "oauth": {**ROOTED["oauth"], "token_url": url}},
            source="c.yaml",
        )


def test_connection_may_ask_for_pkce() -> None:
    validate_document(
        "connection",
        {**CONNECTION, "oauth": {**CONNECTION["oauth"], "pkce": True}},
        source="c.yaml",
    )
    with pytest.raises(DeclarationError, match="pkce"):
        validate_document(
            "connection",
            {**CONNECTION, "oauth": {**CONNECTION["oauth"], "pkce": "yes"}},
            source="c.yaml",
        )


def test_connection_may_declare_that_its_tokens_are_jwts() -> None:
    """A service whose access tokens are JWTs issued by its own host is not
    anonymous, however little its prefixes say."""
    validate_document(
        "connection", {**CONNECTION, "tokens": {"format": "jwt"}}, source="c.yaml"
    )


@pytest.mark.parametrize("issuer", ["required", "optional"])
def test_connection_may_say_whether_its_jwts_name_an_issuer(issuer: str) -> None:
    """Zendesk's JWTs name none; an installation says so, or holds every
    token to naming its own service, which is the default."""
    validate_document(
        "connection",
        {**CONNECTION, "tokens": {"format": "jwt", "issuer": issuer}},
        source="c.yaml",
    )


@pytest.mark.parametrize(
    "tokens",
    [
        {"format": "opaque"},  # the only format that promises anything is jwt
        {"format": "JWT"},
        {},  # a tokens block that declares nothing
        # The issuer is the connection's hosts; a second list would be a
        # second ceiling to keep in step with the first.
        {"format": "jwt", "issuer": "https://auth.example.com"},
        {"issuer": "optional"},  # whether a JWT names an issuer needs a JWT
    ],
)
def test_connection_token_format_is_one_declared_shape(tokens: dict[str, Any]) -> None:
    with pytest.raises(DeclarationError, match="tokens"):
        validate_document(
            "connection", {**CONNECTION, "tokens": tokens}, source="c.yaml"
        )


@pytest.mark.parametrize(
    "users",
    [
        ["group:team@example.com"],
        [
            "user:someone@example.com",
            "serviceAccount:bot@example.iam.gserviceaccount.com",
        ],
        ["domain:example.com"],
        [
            "principalSet://iam.googleapis.com/locations/global/workforcePools/pool/group/g"
        ],
    ],
)
def test_access_names_principals_as_the_policy_writes_them(users: list[str]) -> None:
    validate_document(
        "agent", {**AGENT, "access": {"users": users}}, source="agent.yaml"
    )


@pytest.mark.parametrize(
    "access",
    [
        {"users": []},
        {"users": ["team@example.com"]},
        {"users": ["group:team@example.com", "group:team@example.com"]},
        {"users": ["group: team@example.com"]},
        {"users": ["group:Team@example.com"]},
        {"users": ["user:someone@Example.com"]},
        {"groups": ["group:team@example.com"]},
        {},
    ],
)
def test_access_needs_prefixed_unique_principals(access: dict[str, Any]) -> None:
    """An agent.yaml with any of these does not load, and register fails the run
    on it. A bare address is not how the policy names a principal; one with
    capitals never matches the lowercase one the policy returns, so it would be
    written on every run and slip past the owner check; an empty list leaves an
    agent nobody may use."""
    with pytest.raises(DeclarationError, match="access"):
        validate_document("agent", {**AGENT, "access": access}, source="agent.yaml")

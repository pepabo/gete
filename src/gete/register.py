"""Registering agents with Gemini Enterprise.

Terraform has no resources for Gemini Enterprise authorizations or agent
registrations, so gete does this part: create or update one authorization per
connection, then bring the registration in line with the declaration.

A registration is never recreated. Recreating changes its id, and every
user's link and session to the agent breaks. Creating one in the first place
needs a Gemini Enterprise license, which CD does not hold; gete writes the
steps for a person instead and carries on with the next agent.
"""

import base64
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from gete.connection import Connection, Registry, authorization_id
from gete.connection.registry import OAuth, missing_base_url
from gete.declaration import Agent, Problem, Project
from gete.errors import DeclarationError, GeteError
from gete.gcp import GcpApi, GcpError
from gete.schema import load_schema
from gete.templates import template_text

DISCOVERY = "https://discoveryengine.googleapis.com/v1alpha"
RESOURCE_MANAGER = "https://cloudresourcemanager.googleapis.com/v1"
SECRET_MANAGER = "https://secretmanager.googleapis.com/v1"
NOTICE_FILE = "registration-notice.md"

# Where Gemini Enterprise sends the user back after consent. Fixed on its
# side; a declaration cannot change it.
REDIRECT_URI = "https://vertexaisearch.cloud.google.com/oauth-redirect"

# Gemini Enterprise answers with these when a person has to act.
LICENSE_REQUIRED = "license is not available"
AUTHORIZATION_IN_USE = "is used by another agent"


def needs_license(message: str) -> bool:
    return LICENSE_REQUIRED in message


def in_use_by_another(message: str) -> bool:
    return AUTHORIZATION_IN_USE in message


def _oauth(connection: Connection) -> OAuth:
    """The connection's OAuth, which only a connection users authorize has."""
    if connection.oauth is None:
        raise DeclarationError(
            f"connection {connection.id} issues its own tokens; nobody "
            "authorizes it in Gemini Enterprise"
        )
    return connection.oauth


def requested_scopes(connection: Connection, selected: Sequence[str]) -> list[str]:
    """The connection's default scopes plus the agent's selection, in that order.

    The selection must come from the connection's optional_scopes menu. The
    menu is the reviewed ceiling, and register can be run without validate, so
    a scope from outside it is refused here too rather than sent to the
    consent screen.
    """
    oauth = _oauth(connection)
    menu = oauth.optional_scopes
    unknown = [scope for scope in selected if scope not in menu]
    if unknown:
        raise DeclarationError(
            f"connection {connection.id}: {', '.join(unknown)} not in "
            "oauth.optional_scopes; an agent selects from the menu only"
        )
    defaults = list(oauth.scopes)
    return defaults + [scope for scope in selected if scope not in defaults]


def authorization_uri(
    connection: Connection, client_id: str, selected_scopes: Sequence[str] = ()
) -> str:
    """Where the user is sent to consent: the default scopes plus the selection."""
    oauth = _oauth(connection)
    if oauth.authorization_query is not None:
        if selected_scopes:
            # The query is used as written; building the selection into it
            # would second-guess the form known to work, and leaving it out
            # would grant less than the agent declared without a word.
            raise DeclarationError(
                f"connection {connection.id} fixes its authorization_query; "
                "a scope selection cannot reach the consent screen"
            )
        # The form known to work for this service; Gemini Enterprise adds
        # client_id and redirect_uri itself.
        params: dict[str, str] = dict(oauth.authorization_query)
    else:
        params = {
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            oauth.scope_parameter: " ".join(
                requested_scopes(connection, selected_scopes)
            ),
            # Without offline access there is no refresh token and reading
            # stops an hour after consent.
            "access_type": "offline",
            "prompt": "consent",
        }
    return f"{oauth.authorization_url}?{urlencode(params)}"


def authorization_body(
    parent: str,
    agent_name: str,
    connection: Connection,
    client_id: str,
    client_secret: str,
    selected_scopes: Sequence[str] = (),
) -> dict[str, Any]:
    """The Authorization resource, named per agent so two agents never share one.

    The scope selection rides in the authorization URI, so the selection is
    per agent too: another agent on the same connection consents to its own
    scopes and no more.
    """
    if connection.needs_base_url:
        # validate refuses this, but register can be run without it, and what
        # would be stored here is the link every user of the agent is sent to.
        raise DeclarationError(f"connection {missing_base_url(connection.id)}")
    oauth = _oauth(connection)
    name = f"{parent}/authorizations/{authorization_id(agent_name, connection.id)}"
    oauth2: dict[str, Any] = {
        "clientId": client_id,
        "clientSecret": client_secret,
        "authorizationUri": authorization_uri(connection, client_id, selected_scopes),
        "tokenUri": oauth.token_url,
    }
    if oauth.pkce:
        # Left out when off rather than sent as false: an update replaces
        # serverSideOauth2 whole, so absent already means off, and every
        # connection that has never heard of PKCE stays as it reads.
        oauth2["pkceVerificationEnabled"] = True
    return {"name": name, "serverSideOauth2": oauth2}


def agent_body(
    declaration: Mapping[str, Any], reasoning_engine: str, authorizations: list[str]
) -> dict[str, Any]:
    """The Agent resource. The description is what Gemini Enterprise routes on."""
    body: dict[str, Any] = {
        "displayName": declaration["display_name"],
        "description": declaration["description"],
        "adkAgentDefinition": {
            "provisionedReasoningEngine": {"reasoningEngine": reasoning_engine}
        },
    }
    if authorizations:
        body["authorizationConfig"] = {"toolAuthorizations": authorizations}
    if declaration.get("starter_prompts"):
        body["starterPrompts"] = [
            {"text": text} for text in declaration["starter_prompts"]
        ]
    return body


AGENT_USER = "roles/discoveryengine.agentUser"
AGENT_OWNER = "roles/discoveryengine.agentOwner"
# Conditions arrived with policy version 3; asking for less would hand back a
# policy that a write then strips them from.
POLICY_VERSION = 3
PRIVATE = "PRIVATE"
# The sharing scopes under which the policy decides who uses a registration.
RESTRICTING = {None, "RESTRICTED", "SCOPE_UNSPECIFIED"}


def _plain_user_binding(binding: Mapping[str, Any]) -> bool:
    return binding.get("role") == AGENT_USER and not binding.get("condition")


def policy_with_users(
    policy: Mapping[str, Any], users: Sequence[str]
) -> dict[str, Any] | None:
    """The policy with its agentUser binding naming exactly users, or None
    when it already does.

    Only the unconditional agentUser binding is rewritten; Gemini Enterprise
    refuses a write that changes any other. The rest of the policy, etag and
    version included, goes back as read, so a policy changed in the console
    between the read and the write is refused rather than overwritten.
    """
    bindings = [dict(binding) for binding in policy.get("bindings") or []]
    plain = [index for index, b in enumerate(bindings) if _plain_user_binding(b)]
    current = {
        str(member)
        for index in plain
        for member in bindings[index].get("members") or []
    }
    if current == set(users) and len(plain) == 1:
        return None
    replacement = {"role": AGENT_USER, "members": sorted(users)}
    # In place of the first one found, so the written policy reads like the
    # one read; two plain bindings for the role become one.
    at = plain[0] if plain else len(bindings)
    kept = [b for index, b in enumerate(bindings) if index not in plain]
    kept.insert(at, replacement)
    updated = dict(policy)
    updated["bindings"] = kept
    return updated


def policy_owners(policy: Mapping[str, Any]) -> set[str]:
    return {
        str(member)
        for binding in policy.get("bindings") or []
        if binding.get("role") == AGENT_OWNER
        for member in binding.get("members") or []
    }


def sharing_scope(registration: Mapping[str, Any]) -> str | None:
    """sharingConfig.scope as the registration reports it, or None when absent."""
    scope = (registration.get("sharingConfig") or {}).get("scope")
    return str(scope) if scope else None


def find_engine(engines: list[dict[str, Any]], agent_name: str) -> dict[str, Any]:
    """The reasoning engine labelled gete-agent=<name>. Exactly one, or an error."""
    matched = [
        e for e in engines if (e.get("labels") or {}).get("gete-agent") == agent_name
    ]
    if not matched:
        raise GcpError(
            0,
            f"no reasoning engine labelled gete-agent={agent_name}; "
            "has apply finished?",
        )
    if len(matched) > 1:
        names = ", ".join(str(e.get("name", "?")).rsplit("/", 1)[-1] for e in matched)
        raise GcpError(
            0,
            f"{len(matched)} reasoning engines labelled gete-agent={agent_name}: "
            f"{names}",
        )
    return matched[0]


def find_by_reasoning_engine(
    agents: list[dict[str, Any]], reasoning_engine: str
) -> list[dict[str, Any]]:
    """Registrations pointing at the engine. Display names are not compared.

    A person registering in the console chooses the name, and the console
    needs an ASCII one; it rarely equals the declaration's.
    """
    found = []
    for agent in agents:
        definition = agent.get("adkAgentDefinition") or {}
        engine = (definition.get("provisionedReasoningEngine") or {}).get(
            "reasoningEngine"
        )
        if engine == reasoning_engine:
            found.append(agent)
    return found


def registration_matches(agent: Mapping[str, Any], authorizations: list[str]) -> bool:
    """Same set of authorizations, in any order."""
    config = agent.get("authorizationConfig") or {}
    return set(config.get("toolAuthorizations") or []) == set(authorizations)


@dataclass
class Summary:
    registered: list[str] = field(default_factory=list)
    needs_human: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def say(self, text: str) -> None:
        self.messages.append(text)


@dataclass
class AccessReading:
    """What gete access prints, and what kept it from reading everything."""

    lines: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)


class Registrar:
    """Register every agent of a project. One agent's failure does not stop the rest."""

    def __init__(self, project: Project, gcp: GcpApi, notice: Path) -> None:
        self._project = project
        self._gcp = gcp
        self._notice = notice
        self._registry = Registry.from_catalog(project.connection_overrides)
        self._gcp_project = str(project.data["project"])
        self._location = str(project.data["location"])
        ge: Mapping[str, Any] = project.data.get("gemini_enterprise", {})
        self._ge_location = str(ge.get("location", "global"))
        self._number: str | None = ge.get("project_number")

    def run(self, names: list[str] | None = None, reset: Sequence[str] = ()) -> Summary:
        summary = Summary()
        check_names(self._project, names)
        # An agent.yaml that does not pass its schema is not an agent here,
        # so it is neither registered nor given its access; said and counted
        # so the run does not pass as if it had nothing to do.
        for problem in self._project.problems:
            summary.say(str(problem))
            summary.problems.append(problem)
        owners = self._reset_owners(reset, names)
        for agent in self._project.agents:
            if names and agent.name not in names:
                continue
            written = agent.engine
            if written is None:
                summary.say(
                    f"{agent.name}: no registration.gemini_enterprise.engine; skipped"
                )
                summary.skipped.append(agent.name)
                if agent.access_users is not None:
                    summary.say(
                        f"{agent.name}: access not set; it is set once the agent "
                        "names an engine and is registered"
                    )
                continue
            held = [
                identifier for identifier in reset if owners[identifier] == agent.name
            ]
            try:
                # Resolved before anything is read: a name no engine carries
                # is the copy-paste the names exist to refuse, and register
                # can run without validate.
                engine = self._project.engine_id(written)
                behind = "" if engine == written else f" ({engine})"
                summary.say(f"{agent.name}: Gemini Enterprise engine {written}{behind}")
                self._register(agent, engine, summary, held)
            except GeteError as error:
                summary.say(f"{agent.name}: cannot register: {error}")
                summary.failed.append(agent.name)
        return summary

    def _reset_owners(
        self, reset: Sequence[str], names: list[str] | None
    ) -> dict[str, str]:
        """Which declared agent each authorization to reset belongs to.

        Checked before any agent is touched: the reset deletes, so a name
        that matches no declared agent and connection is refused rather than
        looked up, and one the run would not recreate is refused too - left
        deleted, it leaves that agent unusable. The names can leave the agent
        out, and an agent without an engine is skipped whatever the names say.
        """
        if not reset:
            # A plain run never looks at the ids; keep it that way.
            return {}
        declared: dict[str, Agent] = {}
        for agent in self._project.agents:
            for connection_id in self._authorized(agent):
                try:
                    declared[authorization_id(agent.name, connection_id)] = agent
                except ValueError:
                    # An id this shape cannot name an authorization, so no
                    # reset can name it either; validate reports it, and the
                    # agent's own turn in the run fails on it. Reading the
                    # ids of every declared agent must not fail here for an
                    # agent the run was not asked about.
                    continue
        unknown = sorted(set(reset) - set(declared))
        if unknown:
            raise DeclarationError(
                f"no declared agent and connection named {', '.join(unknown)}; "
                f"authorizations: {', '.join(sorted(declared))}"
            )
        if names:
            left_out = sorted(
                identifier
                for identifier in reset
                if declared[identifier].name not in names
            )
            if left_out:
                raise DeclarationError(
                    f"{', '.join(left_out)} would be deleted and not recreated: "
                    f"the agent is not among {', '.join(names)}"
                )
        unregistered = sorted(
            identifier for identifier in reset if declared[identifier].engine is None
        )
        if unregistered:
            raise DeclarationError(
                f"{', '.join(unregistered)} would be deleted and not recreated: "
                "the agent declares no registration.gemini_enterprise.engine, "
                "so the run skips it"
            )
        return {identifier: declared[identifier].name for identifier in reset}

    def _authorized(self, agent: Agent) -> list[str]:
        """The agent's connections a user authorizes, in declaration order.

        An app connection is left out: gete issues its tokens from the App's
        key, so there is no consent screen to send anyone to, no OAuth client
        to read, and nothing a reset could bring back.
        """
        authorized: list[str] = []
        for connection_id in agent.connections:
            try:
                connection = self._registry.get(connection_id, include_retired=True)
            except GeteError:
                # Kept, so the agent's own turn fails on the unknown id the
                # way it always has, rather than a reset of another agent
                # failing on it here.
                authorized.append(connection_id)
                continue
            if connection.app is None:
                authorized.append(connection_id)
        return authorized

    @property
    def _parent(self) -> str:
        if self._number is None:
            project = self._gcp.get(f"{RESOURCE_MANAGER}/projects/{self._gcp_project}")
            self._number = str(project["projectNumber"])
        return f"projects/{self._number}/locations/{self._ge_location}"

    def _agents_url(self, engine: str) -> str:
        return (
            f"{DISCOVERY}/{self._parent}/collections/default_collection/engines/{engine}"
            "/assistants/default_assistant/agents"
        )

    def _register(
        self, agent: Agent, engine: str, summary: Summary, reset: Sequence[str] = ()
    ) -> None:
        seen: set[str] = set()
        for connection_id in agent.connections:
            if connection_id in seen:
                # The schema cannot see that a string entry and a mapping
                # entry name the same connection, and scope selections are
                # keyed by id, so one entry's selection would stand for every
                # duplicate silently.
                raise DeclarationError(
                    f"connections: {connection_id} is declared twice; "
                    "only one entry's scope selection could reach the "
                    "consent screen"
                )
            seen.add(connection_id)
        reasoning_engine = self._reasoning_engine(agent)
        summary.say(
            f"{agent.name}: reasoning engine {reasoning_engine.rsplit('/', 1)[-1]}"
        )
        if reset:
            # Before the upsert, so what follows sees the authorization gone
            # and creates it anew, then finds the registration short of it
            # and binds it again.
            self._reset_authorizations(agent, engine, reset, summary)
        authorizations = [
            self._upsert_authorization(
                agent,
                self._registry.get(connection_id),
                agent.scope_selections.get(connection_id, ()),
                summary,
            )
            for connection_id in self._authorized(agent)
        ]
        registered = self._registrations(engine, reasoning_engine)
        if not registered:
            summary.say(f"{agent.name}: not registered yet; writing the steps")
            self._write_notice(agent, engine, reasoning_engine, authorizations, "new")
            summary.needs_human.append(agent.name)
            self._access_waits(agent, summary)
            return
        if len(registered) > 1:
            summary.say(
                f"{agent.name}: {len(registered)} registrations point at the engine"
            )
            self._write_notice(
                agent,
                engine,
                reasoning_engine,
                authorizations,
                "duplicated",
                registered,
            )
            summary.needs_human.append(agent.name)
            if agent.access_users is not None:
                # Not written to either of them: the declared users would then
                # be in effect on one and not the other, and CD would pass
                # while a person picks which one stays.
                summary.say(
                    f"{agent.name}: cannot set access: {len(registered)} "
                    "registrations point at the engine; delete all but one"
                )
                summary.failed.append(agent.name)
            return
        found = registered[0]
        self._bind(
            agent, engine, reasoning_engine, found, authorizations, reset, summary
        )
        # Not held back while the binding waits on a person: the policy is
        # independent of the authorizations, and holding it back would leave
        # users dropped from access.users using the agent until then.
        self._grant(agent, found, summary)

    def _reasoning_engine(self, agent: Agent) -> str:
        engines_url = (
            f"https://{self._location}-aiplatform.googleapis.com/v1/projects/"
            f"{self._gcp_project}/locations/{self._location}/reasoningEngines"
        )
        return str(
            find_engine(
                self._gcp.list_all(engines_url, "reasoningEngines"), agent.name
            )["name"]
        )

    def _registrations(
        self, engine: str, reasoning_engine: str
    ) -> list[dict[str, Any]]:
        return find_by_reasoning_engine(
            self._gcp.list_all(self._agents_url(engine), "agents"), reasoning_engine
        )

    def _bind(
        self,
        agent: Agent,
        engine: str,
        reasoning_engine: str,
        found: Mapping[str, Any],
        authorizations: list[str],
        reset: Sequence[str],
        summary: Summary,
    ) -> None:
        """Bring the registration's authorizations in line, or write the
        steps for a person into the notice when one has to act first."""
        if not reset and registration_matches(found, authorizations):
            # A reset skips the comparison: the list is read right after
            # the unlink, and one that still answers with the binding just
            # removed would end the run with the agent short of its
            # authorization. Binding again costs one call and is idempotent.
            summary.say(f"{agent.name}: registration is current")
            summary.registered.append(agent.name)
            return
        try:
            self._gcp.patch(
                f"{DISCOVERY}/{found['name']}",
                agent_body(agent.data, reasoning_engine, authorizations),
                params={"updateMask": "authorizationConfig"},
            )
        except GcpError as error:
            if in_use_by_another(error.message):
                summary.say(f"{agent.name}: an authorization is held by another agent")
                self._write_notice(
                    agent, engine, reasoning_engine, authorizations, "in_use"
                )
                summary.needs_human.append(agent.name)
                return
            if needs_license(error.message):
                summary.say(
                    f"{agent.name}: updating needs a license too; writing the steps"
                )
                self._write_notice(
                    agent, engine, reasoning_engine, authorizations, "stale"
                )
                summary.needs_human.append(agent.name)
                return
            raise
        summary.say(f"{agent.name}: registration updated")
        summary.registered.append(agent.name)

    def _access_waits(self, agent: Agent, summary: Summary) -> None:
        """Say that access.users is not in effect yet, so nobody reads the
        run as having restricted the agent. Nobody can use an agent that is
        not registered, so it waits without failing the run."""
        if agent.access_users is not None:
            summary.say(
                f"{agent.name}: access not set yet; register sets it once the "
                "agent is registered"
            )

    def _grant(self, agent: Agent, found: Mapping[str, Any], summary: Summary) -> None:
        """Make the registration's agentUser binding what access.users says.

        Nothing is read or written for an agent that declares no access: its
        users were chosen in the console, and a write here would drop them.
        Whatever keeps the declared users from being the ones in effect fails
        the agent, so CD does not pass with the agent open to others; the
        registration itself stays counted as registered.
        """
        users = agent.access_users
        if users is None:
            return
        refusal = self._access_refusal(found)
        if refusal:
            summary.say(f"{agent.name}: cannot set access: {refusal}")
            summary.failed.append(agent.name)
            return
        resource = f"{DISCOVERY}/{found['name']}"
        try:
            policy = (
                self._gcp.get(
                    f"{resource}:getIamPolicy",
                    params={"options.requestedPolicyVersion": POLICY_VERSION},
                )
                or {}
            )
            owners = sorted(set(users) & policy_owners(policy))
            if owners:
                summary.say(
                    f"{agent.name}: cannot set access: {', '.join(owners)} owns "
                    "the registration, and Gemini Enterprise refuses an owner "
                    "listed as a user too; leave it out of access.users"
                )
                summary.failed.append(agent.name)
                return
            updated = policy_with_users(policy, users)
            if updated is None:
                summary.say(f"{agent.name}: access is current")
                self._conditional_users(agent, policy, summary)
                return
            if not policy.get("etag"):
                summary.say(
                    f"{agent.name}: cannot set access: the policy came back "
                    "without an etag, and a write without one would overwrite "
                    "changes made in the console meanwhile"
                )
                summary.failed.append(agent.name)
                return
            self._gcp.post(f"{resource}:setIamPolicy", {"policy": updated})
        except GcpError as error:
            summary.say(
                f"{agent.name}: cannot set access: {error.message}"
                + _access_hint(error)
            )
            summary.failed.append(agent.name)
            return
        summary.say(f"{agent.name}: access set to {', '.join(sorted(users))}")
        self._conditional_users(agent, policy, summary)

    @staticmethod
    def _conditional_users(
        agent: Agent, policy: Mapping[str, Any], summary: Summary
    ) -> None:
        """Say who a conditional agentUser binding still lets in, so the users
        set above are not read as everyone who may use the agent."""
        members = sorted(
            str(member)
            for binding in policy.get("bindings") or []
            if binding.get("role") == AGENT_USER and binding.get("condition")
            for member in binding.get("members") or []
        )
        if members:
            summary.say(
                f"{agent.name}: a conditional agentUser binding also remains: "
                + ", ".join(members)
            )

    @staticmethod
    def _access_refusal(found: Mapping[str, Any]) -> str | None:
        """Why the policy would not decide who uses the registration, if so."""
        if found.get("state") == PRIVATE:
            return (
                "the registration is PRIVATE, and only its creator can use it; "
                "share it in the console first"
            )
        scope = sharing_scope(found)
        # An absent scope passes rather than fails: the API leaves out a
        # field at its default, and SCOPE_UNSPECIFIED, the default, behaves
        # as RESTRICTED.
        if scope == PRIVATE:
            return (
                "the registration's sharing is PRIVATE, and only its creator can "
                "use it; share it with chosen users in the console first"
            )
        if scope not in RESTRICTING:
            return (
                f"the registration is shared with scope {scope}, and its policy "
                "restricts only a RESTRICTED one; switch its sharing to chosen "
                "users in the console"
            )
        return None

    def read_access(self, names: list[str] | None = None) -> AccessReading:
        """Each registered agent's policy, written as an access block.

        Reads only. Meant for before an agent first declares access: the
        console may hold users nobody wrote down, and the first register
        after the declaration replaces them. One agent that cannot be read
        is said in a comment and does not stop the rest.
        """
        reading = AccessReading(problems=list(self._project.problems))
        lines = reading.lines
        for agent in self._project.agents:
            if names and agent.name not in names:
                continue
            if lines:
                lines.append("")
            written = agent.engine
            if written is None:
                lines.append(f"# {agent.name}: not listed in any engine")
                continue
            try:
                engine = self._project.engine_id(written)
                registered = self._registrations(engine, self._reasoning_engine(agent))
                if not registered:
                    lines.append(f"# {agent.name}: not registered yet")
                    continue
                if len(registered) > 1:
                    lines.append(
                        f"# {agent.name}: {len(registered)} registrations point "
                        "at the reasoning engine; cannot tell which one to read"
                    )
                    reading.unread.append(agent.name)
                    continue
                found = registered[0]
                policy = self._gcp.get(
                    f"{DISCOVERY}/{found['name']}:getIamPolicy",
                    params={"options.requestedPolicyVersion": POLICY_VERSION},
                )
            except GeteError as error:
                lines.extend(commented(f"{agent.name}: cannot read: {error}"))
                reading.unread.append(agent.name)
                continue
            lines.extend(access_lines(agent, found, policy or {}))
        return reading

    def _reset_authorizations(
        self,
        agent: Agent,
        engine: str,
        identifiers: Sequence[str],
        summary: Summary,
    ) -> None:
        """Unlink the authorizations from whatever holds them, then delete them.

        Unlinking comes first because Gemini Enterprise refuses to delete a
        linked authorization. A run that fails after the unlink leaves the
        agent short of the binding until a run puts it back, so the delete
        says that much rather than only passing the refusal on. Every
        registration under the engine is checked, not only the agent's own: a
        registration left behind by a deleted agent holds its authorization
        just as firmly.
        """
        resources = {f"{self._parent}/authorizations/{i}": i for i in identifiers}
        for registration in self._gcp.list_all(self._agents_url(engine), "agents"):
            config = registration.get("authorizationConfig") or {}
            bound = list(config.get("toolAuthorizations") or [])
            remaining = [resource for resource in bound if resource not in resources]
            if remaining == bound:
                continue
            self._gcp.patch(
                f"{DISCOVERY}/{registration['name']}",
                {
                    "authorizationConfig": (
                        {"toolAuthorizations": remaining} if remaining else {}
                    )
                },
                params={"updateMask": "authorizationConfig"},
            )
            unlinked = ", ".join(
                resources[resource] for resource in bound if resource in resources
            )
            summary.say(
                f"{agent.name}: unlinked {unlinked} from "
                f"{str(registration['name']).rsplit('/', 1)[-1]}"
            )
        for resource, identifier in resources.items():
            try:
                self._gcp.delete(f"{DISCOVERY}/{resource}")
            except GcpError as error:
                if error.status == 404:
                    # Deleted by hand and never recreated is the state the
                    # reset exists to get out of; stopping would keep it there.
                    summary.say(
                        f"{agent.name}: authorization already gone: {identifier}"
                    )
                    continue
                raise GcpError(
                    error.status,
                    f"cannot delete authorization {identifier}: {error.message}; "
                    "it is unlinked by now, so the agent is short of it until "
                    "a run binds it again. A registration under another engine "
                    "holding it is refused this way, and the unlink does not "
                    "reach that far",
                ) from error
            summary.say(
                f"{agent.name}: authorization deleted: {identifier}; every user "
                "of the agent has to approve the connection again"
            )

    def _upsert_authorization(
        self,
        agent: Agent,
        connection: Connection,
        selected_scopes: Sequence[str],
        summary: Summary,
    ) -> str:
        body = authorization_body(
            self._parent,
            agent.name,
            connection,
            self._secret(connection.client_id_secret),
            self._secret(connection.client_secret_secret),
            selected_scopes,
        )
        resource = str(body["name"])
        identifier = resource.rsplit("/", 1)[-1]
        existing = self._gcp.list_all(
            f"{DISCOVERY}/{self._parent}/authorizations", "authorizations"
        )
        if any(row.get("name") == resource for row in existing):
            self._gcp.patch(
                f"{DISCOVERY}/{resource}",
                body,
                params={"updateMask": "serverSideOauth2"},
            )
            summary.say(f"{agent.name}: authorization updated: {identifier}")
        else:
            self._gcp.post(
                f"{DISCOVERY}/{self._parent}/authorizations",
                body,
                params={"authorizationId": identifier},
            )
            summary.say(f"{agent.name}: authorization created: {identifier}")
        return resource

    def _secret(self, name: str) -> str:
        url = (
            f"{SECRET_MANAGER}/projects/{self._gcp_project}/secrets/{name}"
            "/versions/latest:access"
        )
        try:
            payload = self._gcp.get(url)
        except GcpError as error:
            raise GcpError(
                error.status,
                f"cannot read secret {name}; put the OAuth client there: "
                f"{error.message}",
            ) from error
        return base64.b64decode(payload["payload"]["data"]).decode().strip()

    def _write_notice(
        self,
        agent: Agent,
        engine: str,
        reasoning_engine: str,
        authorizations: list[str],
        case: str,
        duplicated: list[dict[str, Any]] | None = None,
    ) -> None:
        """Append the steps a person has to take; one release may add several agents."""
        display_name = str(agent.data["display_name"])
        identifiers = [a.rsplit("/", 1)[-1] for a in authorizations]
        ids = ", ".join(f"`{identifier}`" for identifier in identifiers)
        if case == "in_use":
            title = f"🔗 The authorizations of {display_name} are held elsewhere"
            lead = self._in_use_lead(agent.name, ids, identifiers, engine)
        elif case == "duplicated":
            names = ", ".join(
                f"`{a.get('displayName', '?')}`" for a in duplicated or []
            )
            title = f"⚠️ {display_name} is registered more than once"
            lead = (
                f"{len(duplicated or [])} registrations point at the same reasoning "
                f"engine ({names}). CD cannot decide which to keep and touches none "
                "of them. Delete the extra ones; the next release brings the "
                "remaining one in line."
            )
        elif case == "stale":
            title = f"♻️ Update the registration of {display_name}"
            lead = (
                "The registration differs from the declaration. CD tried to update "
                "it and was refused for lack of a license. Until fixed, the old "
                "authorizations apply."
            )
        else:
            title = f"🆕 Register {display_name} with Gemini Enterprise"
            lead = (
                "This release added the agent. Nobody can call it until it is "
                "registered."
            )
            if agent.access_users is not None:
                lead += (
                    " Its agent.yaml declares who may use it (`access.users`); "
                    "they are given access on the next release (or the next run "
                    "of `gete register`), not by registering it. Users added in "
                    "the console meanwhile are replaced by the declared ones."
                )
        template = self._template()
        text = _fill(
            template,
            title=title,
            lead=lead,
            console_url=(
                "https://console.cloud.google.com/gemini-enterprise/locations/"
                f"{self._ge_location}/engines/{engine}"
                f"/agentic/agents?project={self._gcp_project}"
            ),
            display_name=display_name,
            name=agent.name,
            description=str(agent.data["description"]),
            reasoning_engine=reasoning_engine,
            project=self._gcp_project,
            authorization_config_json=json.dumps(
                {"authorizationConfig": {"toolAuthorizations": authorizations}}
            ),
        )
        if self._notice.exists():
            text = self._notice.read_text(encoding="utf-8") + "\n---\n\n" + text
        self._notice.parent.mkdir(parents=True, exist_ok=True)
        self._notice.write_text(text, encoding="utf-8")

    def _in_use_lead(
        self, name: str, ids: str, identifiers: list[str], engine: str
    ) -> str:
        """The steps out of a binding another registration holds.

        Deleting is not the first step: Gemini Enterprise refuses to delete an
        authorization while a registration links it (FAILED_PRECONDITION), so
        the notice has to name the unlink first and show it, and which
        registration holds it is something only the agent list can say.
        """
        agents_url = self._agents_url(engine)
        # The bash block is written without the markdown backticks around the
        # ids: inside it they would read as command substitution.
        plain_ids = ", ".join(identifiers)
        empty_config = json.dumps({"authorizationConfig": {}})
        return (
            f"Binding {ids} was refused because another registration holds the "
            "authorization. "
            "An authorization serves one registration, and **deleting an agent "
            "can leave the binding behind.** CD does not undo it, because it "
            "cannot tell a leftover apart from an agent that really uses the "
            "authorization.\n\n"
            "A linked authorization cannot be deleted - Gemini Enterprise answers "
            "`FAILED_PRECONDITION: Authorization is linked to a resource` - so "
            "unlink it from the registration that holds it first, then delete "
            "it; the next release (or `gete register`) recreates and binds it. "
            f"The holder is listed at `{agents_url}`: the registration whose "
            "`authorizationConfig.toolAuthorizations` names the authorization.\n\n"
            "When the holder is under that engine, one command does the whole "
            "round trip - unlink, delete, recreate, bind. Run the line for the "
            "authorization the holder names and no other: every user of the "
            "agent approves that connection again.\n\n"
            "```bash\n"
            + "\n".join(
                f"gete register {name} --reset-authorization {identifier}"
                for identifier in identifiers
            )
            + "\n```\n\nBy hand:\n\n"
            "```bash\n"
            "HOLDER=<resource name of the registration that holds it>\n"
            f"HELD=<one of: {plain_ids}>\n"
            'TOKEN="$(gcloud auth print-access-token)"\n'
            'curl -sS -X PATCH -H "Authorization: Bearer $TOKEN" \\\n'
            '  -H "Content-Type: application/json" '
            f'-H "X-Goog-User-Project: {self._gcp_project}" \\\n'
            f'  "{DISCOVERY}/${{HOLDER}}?updateMask=authorizationConfig" \\\n'
            f"  -d '{empty_config}'\n"
            'curl -sS -X DELETE -H "Authorization: Bearer $TOKEN" \\\n'
            f'  -H "X-Goog-User-Project: {self._gcp_project}" \\\n'
            f'  "{DISCOVERY}/{self._parent}/authorizations/${{HELD}}"\n'
            "```"
        )

    def _template(self) -> str:
        registration: Mapping[str, Any] = self._project.data.get("registration", {})
        custom = registration.get("notice_template")
        if custom:
            path = self._project.root / str(custom)
            if not path.is_file():
                raise DeclarationError(
                    f"registration.notice_template {path} does not exist"
                )
            return path.read_text(encoding="utf-8")
        return template_text("notice.md")


def _fill(template: str, **values: str) -> str:
    """Fill the notice template, naming a placeholder gete does not know."""
    try:
        return template.format(**values)
    except (KeyError, IndexError) as error:
        raise DeclarationError(
            f"the notice template uses {error}, which gete does not fill; "
            f"available: {', '.join(sorted(values))}"
        ) from None


def register_project(
    project: Project,
    gcp: GcpApi,
    notice: Path,
    names: list[str] | None = None,
    reset: Sequence[str] = (),
) -> Summary:
    """Register every agent (or the named ones) and return what happened.

    reset names authorizations, as <agent>-<connection>, to unlink from the
    registration that holds them and delete before the run recreates and
    binds them; every user of that agent approves the connection again.
    """
    return Registrar(project, gcp, notice).run(names, reset)


def _access_hint(error: GcpError) -> str:
    if error.status == 403:
        return (
            "; the caller needs discoveryengine.agents.getIamPolicy, "
            "setIamPolicy and manage, which roles/discoveryengine.admin "
            "holds"
        )
    if error.status == 409 or "etag" in error.message.lower():
        return "; the policy changed between the read and the write; run again"
    return ""


def access_lines(
    agent: Agent, registration: Mapping[str, Any], policy: Mapping[str, Any]
) -> list[str]:
    """One agent's policy as an access block to paste into agent.yaml.

    Bindings the declaration does not manage are shown as comments, and so is
    how the block compares with what agent.yaml declares now.
    """
    facts = [f"registration {str(registration['name']).rsplit('/', 1)[-1]}"]
    scope = sharing_scope(registration)
    if scope:
        facts.append(f"sharing {scope}")
    if registration.get("state"):
        facts.append(f"state {registration['state']}")
    lines = [f"# {agent.name}: {', '.join(facts)}"]
    users: set[str] = set()
    for binding in policy.get("bindings") or []:
        members = [str(member) for member in binding.get("members") or []]
        if _plain_user_binding(binding):
            users.update(members)
            continue
        condition = " (conditional)" if binding.get("condition") else ""
        lines.append(
            f"#   left as is: {binding.get('role')}{condition}: {', '.join(members)}"
        )
    declared = agent.access_users
    if declared is None:
        lines.append("#   agent.yaml declares no access")
        if not users:
            lines.append("#   no agentUser binding")
    elif not users:
        lines.append("#   no agentUser binding; register adds the declared users")
    elif set(declared) == users:
        lines.append("#   agent.yaml declares these users")
    else:
        lines.append("#   agent.yaml declares other users; register replaces these")
    lines.extend(
        f"#   not declarable: {user}" for user in sorted(users) if not declarable(user)
    )
    pasted = sorted(user for user in users if declarable(user))
    if pasted:
        lines.append("access:")
        lines.append("  users:")
        lines.extend(f"    - {user}" for user in pasted)
    return lines


def commented(text: str) -> list[str]:
    """Text as comment lines, every one of them, so an error spanning lines
    cannot break the YAML around it."""
    return [f"# {line}".rstrip() for line in text.splitlines() or [""]]


@cache
def _declarable_pattern() -> re.Pattern[str]:
    users = load_schema("agent")["properties"]["access"]["properties"]["users"]
    return re.compile(str(users["items"]["pattern"]))


def declarable(principal: str) -> bool:
    """Whether access.users accepts the principal as written: a deleted user
    or allUsers can sit in a policy, and a block that pastes one would fail
    the agent's schema."""
    return _declarable_pattern().search(principal) is not None


def read_project_access(
    project: Project, gcp: GcpApi, names: list[str] | None = None
) -> AccessReading:
    """What gete access prints. Reads only."""
    check_names(project, names)
    return Registrar(project, gcp, Path(NOTICE_FILE)).read_access(names)


def check_names(project: Project, names: list[str] | None) -> None:
    """Refuse names no loaded agent carries, saying which agents did not load,
    since the name may be one of theirs."""
    if not names:
        return
    declared = {agent.name for agent in project.agents}
    unknown = sorted(set(names) - declared)
    if not unknown:
        return
    message = (
        f"no agent named {', '.join(unknown)}; declared: {', '.join(sorted(declared))}"
    )
    if project.problems:
        message += "\nleft out for problems, so not found by name:" + "".join(
            f"\n  {problem}" for problem in project.problems
        )
    raise DeclarationError(message)

"""Reading declarations from disk: gete.yaml, the agents below it, and their shapes."""

from collections.abc import Mapping
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

from gete._yaml import load_yaml_text, read_yaml
from gete.connection import Registry
from gete.errors import DeclarationError
from gete.policies import Policy, load_policy_documents
from gete.schema import problems as schema_problems
from gete.schema import validate_document

__all__ = [
    "AGENT_FILE",
    "PROJECT_FILE",
    "RESOLVED_FILE",
    "Agent",
    "Problem",
    "Project",
    "Resolved",
    "app_key_secrets",
    "find_project_file",
    "load_project",
    "load_resolved",
    "load_yaml_text",
    "read_yaml",
    "resolve",
    "resolved_from_document",
]

PROJECT_FILE = "gete.yaml"
AGENT_FILE = "agent.yaml"
RESOLVED_FILE = "agent.resolved.yaml"
DEFAULT_AGENTS_DIR = "agents"
RESOLVED_KEY = "resolved"
# Until Gemini Enterprise is known to surface ADK's confirmation flow, the
# policy text and the agent's own two-step tools are what governs writes.
DEFAULT_CONFIRMATION = "instruction"


@dataclass(frozen=True)
class Problem:
    """Something validate found, tied to the file it was found in."""

    source: Path | str
    message: str

    def __str__(self) -> str:
        return f"{self.source}: {self.message}"


@dataclass(frozen=True)
class Agent:
    """One agent.yaml that passed the schema, with typed access for the rules."""

    directory: Path
    data: Mapping[str, Any]
    # The engine whose directory the agent sits in, agents/<engine>/<name>.
    # None for an agent directly below agents_dir.
    group: str | None = None

    @property
    def path(self) -> Path:
        return self.directory / AGENT_FILE

    @property
    def name(self) -> str:
        name: str = self.data["name"]
        return name

    @property
    def connections(self) -> tuple[str, ...]:
        """Connection ids, whichever way each entry is written.

        An entry is the id itself, or a mapping that also selects scopes from
        the connection's menu; everything that only needs to know which
        connections the agent holds reads the ids from here.
        """
        return tuple(
            entry if isinstance(entry, str) else str(entry["id"])
            for entry in self.data.get("connections", ())
        )

    @property
    def scope_selections(self) -> dict[str, tuple[str, ...]]:
        """Selected optional scopes by id; ids that select nothing are absent."""
        return {
            str(entry["id"]): tuple(entry["scopes"])
            for entry in self.data.get("connections", ())
            if not isinstance(entry, str)
        }

    @property
    def tools(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.data.get("tools", ()))

    @property
    def shared_credentials(self) -> tuple[str, ...]:
        return tuple(self.data.get("shared_credentials", ()))

    @property
    def env(self) -> Mapping[str, str]:
        env: Mapping[str, str] = self._agent_engine().get("env", {})
        return env

    @property
    def secret_env(self) -> Mapping[str, str]:
        secret_env: Mapping[str, str] = self._agent_engine().get("secret_env", {})
        return secret_env

    @property
    def instruction(self) -> str:
        instruction: str = self.data["instruction"]
        return instruction

    @property
    def instruction_path(self) -> Path | None:
        """The instruction file, or None when the instruction is written inline."""
        value = self.instruction
        if "\n" in value:
            return None
        if value.startswith(("./", "../", "/")) or value.endswith((".md", ".txt")):
            return self.directory / value
        return None

    def instruction_text(self) -> str:
        """The instruction itself: the file's content, or the inline text."""
        path = self.instruction_path
        return path.read_text(encoding="utf-8") if path else self.instruction

    @property
    def access_users(self) -> tuple[str, ...] | None:
        """Who access.users lets use the agent, or None when access is absent.

        Absent leaves the registration's policy to whoever manages it in the
        console; the schema refuses an empty list, since a registration
        nobody may use is better deleted.
        """
        access: Mapping[str, Any] | None = self.data.get("access")
        if access is None:
            return None
        return tuple(str(user) for user in access["users"])

    @property
    def registration_engine(self) -> str | None:
        """What registration.gemini_enterprise.engine says, or None when absent.

        A name from gemini_enterprise.engines when gete.yaml declares them,
        the engine's id otherwise; Project.engine_id tells which.
        """
        registration: Mapping[str, Any] = self.data.get("registration", {})
        engine = registration.get("gemini_enterprise", {}).get("engine")
        return str(engine) if engine else None

    @property
    def engine(self) -> str | None:
        """The engine the agent is listed in, or None when unlisted.

        The group's engine for an agent below agents/<engine>/, what the
        registration block says otherwise. The directory is what the tree
        shows, so it wins over a block that disagrees; validate reports the
        disagreement.
        """
        return self.group or self.registration_engine

    @property
    def source(self) -> Path | None:
        value = self.data.get("source")
        return self.directory / value if value else None

    @property
    def requirements(self) -> Path | None:
        value = self.data.get("requirements")
        return self.directory / value if value else None

    def _agent_engine(self) -> Mapping[str, Any]:
        runtime: Mapping[str, Any] = self.data.get("runtime", {})
        agent_engine: Mapping[str, Any] = runtime.get("agent_engine", {})
        return agent_engine


@dataclass(frozen=True)
class Project:
    """gete.yaml and the agents found below it."""

    path: Path
    data: Mapping[str, Any]
    agents: tuple[Agent, ...]
    # Agents whose agent.yaml did not pass the schema, and directories that
    # are neither an agent nor an engine's group. They are reported and left
    # out of agents, so the rules never see an unexpected shape.
    problems: tuple[Problem, ...] = ()

    @property
    def root(self) -> Path:
        return self.path.parent

    @property
    def agents_dir(self) -> Path:
        agents_dir: str = self.data.get("agents_dir", DEFAULT_AGENTS_DIR)
        return self.root / agents_dir

    @property
    def policy_files(self) -> tuple[Path, ...]:
        return tuple(self.root / entry for entry in self.data.get("policies", ()))

    @property
    def connection_overrides(self) -> Mapping[str, Mapping[str, Any]]:
        overrides: Mapping[str, Mapping[str, Any]] = self.data.get("connections", {})
        return overrides

    @property
    def engines(self) -> Mapping[str, str] | None:
        """Engine ids by name, or None while agents write the ids themselves."""
        gemini_enterprise: Mapping[str, Any] = self.data.get("gemini_enterprise", {})
        engines: Mapping[str, str] | None = gemini_enterprise.get("engines")
        return engines

    def engine_id(self, declared: str) -> str:
        """The id behind what an agent wrote as its engine.

        With engines named, the entry is one of the names and nothing else.
        An id is refused even when it is right: accepting both would let an
        id copied from the agent next door land on the wrong engine
        unnoticed, which naming the engines exists to stop.
        """
        if self.engines is None:
            return declared
        if declared not in self.engines:
            names = ", ".join(self.engines)
            raise DeclarationError(
                f"registration.gemini_enterprise.engine: {declared!r} is not "
                f"among gemini_enterprise.engines in {PROJECT_FILE} ({names}); "
                "with the engines named, an agent refers to one by name"
            )
        return self.engines[declared]

    def display(self, path: Path) -> str:
        """Path as shown in messages: relative to the project root when below it."""
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)


def find_project_file(start: Path) -> Path:
    """Walk up from start until a gete.yaml is found, like git looks for .git."""
    for directory in (start, *start.resolve().parents):
        candidate = directory / PROJECT_FILE
        if candidate.is_file():
            return candidate
    raise DeclarationError(
        f"no {PROJECT_FILE} found in {start} or any parent directory"
    )


def load_project(path: Path) -> Project:
    """Read gete.yaml and the agents below it.

    An agent is agents/<name>/agent.yaml, or agents/<engine>/<name>/agent.yaml
    once gete.yaml names the engines: the directory then says where the agent
    is listed. gete.yaml must pass its schema; nothing can be checked without
    it. Agents that fail theirs are collected as problems rather than raised,
    so one broken agent does not hide the state of the others. A directory
    that is neither is a problem too, not something to step over: skipped
    quietly, a misspelt engine would take every agent below it out of the
    project, and the next apply would destroy them.
    """
    data = read_yaml(path)
    validate_document("gete", data, source=path)
    project = Project(path=path, data=data, agents=())
    agents: list[Agent] = []
    problems: list[Problem] = []
    engines = project.engines or {}
    for directory in visible_directories(project.agents_dir):
        if (directory / AGENT_FILE).is_file():
            _load_agent(project, directory, None, agents, problems)
            if directory.name in engines:
                problems.extend(_agents_below_an_agent(project, directory))
        elif directory.name in engines:
            for member in visible_directories(directory):
                if (member / AGENT_FILE).is_file():
                    _load_agent(project, member, directory.name, agents, problems)
                else:
                    problems.append(
                        Problem(
                            project.display(member),
                            f"no {AGENT_FILE}; a directory below an engine's "
                            "group is an agent, and groups do not nest",
                        )
                    )
        else:
            problems.append(Problem(project.display(directory), _not_a_group(project)))
    return Project(path=path, data=data, agents=tuple(agents), problems=tuple(problems))


def visible_directories(parent: Path) -> list[Path]:
    """The directories below parent, in name order; hidden ones are nobody's.

    Hidden entries hold tooling (a venv, a VCS directory) and stay out of the
    archive for the same reason, so they are not reported as strays either.
    """
    if not parent.is_dir():
        return []
    return sorted(
        path
        for path in parent.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    )


def _agents_below_an_agent(project: Project, directory: Path) -> list[Problem]:
    """Agents put below an agent that carries an engine's name.

    The directory holds its own agent.yaml, so it is that agent and not the
    engine's group, and an agent placed below it would be stepped over
    without a word: the one thing this loader must not do.
    """
    return [
        Problem(
            project.display(member),
            f"below {project.display(directory)}, which holds its own "
            f"{AGENT_FILE} and so is the agent {directory.name!r}, not the group "
            f"of the engine {directory.name!r}; an agent and an engine's group "
            "cannot share a directory",
        )
        for member in visible_directories(directory)
        if (member / AGENT_FILE).is_file()
    ]


def _load_agent(
    project: Project,
    directory: Path,
    group: str | None,
    agents: list[Agent],
    problems: list[Problem],
) -> None:
    agent_file = directory / AGENT_FILE
    agent_data = read_yaml(agent_file)
    found = schema_problems("agent", agent_data)
    if found:
        source = project.display(agent_file)
        problems.extend(Problem(source, message) for message in found)
        return
    agents.append(Agent(directory=directory, data=agent_data, group=group))


def _not_a_group(project: Project) -> str:
    """Why a directory without agent.yaml is not read as an engine's group."""
    if project.engines is None:
        return (
            f"no {AGENT_FILE}, and {PROJECT_FILE} names no engines; a directory "
            "here is an agent, or an engine's group of agents once "
            "gemini_enterprise.engines names the engine"
        )
    names = ", ".join(project.engines)
    return (
        f"no {AGENT_FILE}, and no engine of that name under "
        f"gemini_enterprise.engines in {PROJECT_FILE} ({names}); a directory "
        "here is an agent, or an engine's group of agents"
    )


def resolve(project: Project, agent: Agent) -> dict[str, Any]:
    """Fold gete.yaml into one agent's declaration.

    The deployment has no gete.yaml, so the policies and the connection
    definitions travel with the agent under a "resolved" key. Every known
    connection is embedded, not just the agent's: a connection without token
    prefixes is accepted by elimination against the others' prefixes.
    """
    registry = Registry.from_catalog(
        project.connection_overrides, source=project.display(project.path)
    )
    # Not carried into the deployment: who may use the agent is a setting of
    # its registration, which the runtime never reads, and carried along it
    # would change the archive and redeploy the agent whenever a user is
    # added or removed.
    return {
        **{key: value for key, value in agent.data.items() if key != "access"},
        RESOLVED_KEY: {
            "policies": load_policy_documents(project.policy_files),
            "connections": registry.documents(),
            "confirmation": project.data.get("confirmation", DEFAULT_CONFIRMATION),
            "gete_version": version("gete"),
        },
    }


def app_key_secrets(project: Project, agent: Agent) -> dict[str, str]:
    """The private key secrets of the agent's app connections, by their env names.

    Named once in gete.yaml and delivered the way secret_env delivers any
    other: the agent holds the connection and gets the wiring, without
    writing - or being able to change - where the key comes from. A key not
    named yet is left out rather than invented; validate reports the gap.
    """
    registry = Registry.from_catalog(project.connection_overrides)
    wired: dict[str, str] = {}
    for connection_id in agent.connections:
        connection = registry.get(connection_id, include_retired=True)
        if connection.app is not None and connection.app.private_key_secret:
            wired[connection.app_key_env] = connection.app.private_key_secret
    return wired


@dataclass(frozen=True)
class Resolved:
    """A resolved declaration as read back where it was deployed."""

    path: Path
    data: Mapping[str, Any]

    @property
    def agent(self) -> Agent:
        return Agent(directory=self.path.parent, data=self.data)

    @property
    def name(self) -> str:
        return self.agent.name

    def instruction_text(self) -> str:
        return self.agent.instruction_text()

    @property
    def policies(self) -> tuple[Policy, ...]:
        return tuple(Policy.from_mapping(entry) for entry in self._resolved["policies"])

    @property
    def registry(self) -> Registry:
        return Registry.from_documents(self._resolved["connections"])

    @property
    def confirmation(self) -> str:
        return str(self._resolved.get("confirmation", DEFAULT_CONFIRMATION))

    @property
    def gete_version(self) -> str:
        gete_version: str = self._resolved["gete_version"]
        return gete_version

    @property
    def _resolved(self) -> Mapping[str, Any]:
        resolved: Mapping[str, Any] = self.data[RESOLVED_KEY]
        return resolved


def load_resolved(path: Path) -> Resolved:
    """Read an agent.resolved.yaml and check every part of it against its schema."""
    return resolved_from_document(read_yaml(path), path.parent, source=path)


def resolved_from_document(
    document: Any, directory: Path, *, source: str | Path | None = None
) -> Resolved:
    """A Resolved from a document in memory; relative paths resolve in directory."""
    where = source or f"{directory / RESOLVED_FILE} (in memory)"
    if not isinstance(document, Mapping) or not isinstance(
        document.get(RESOLVED_KEY), Mapping
    ):
        raise DeclarationError(
            f"{where} has no {RESOLVED_KEY!r} block; was it written by gete?"
        )
    resolved = document[RESOLVED_KEY]
    for key in ("policies", "connections", "gete_version"):
        if key not in resolved:
            raise DeclarationError(f"{where}: {RESOLVED_KEY}.{key} is missing")
    if not isinstance(resolved["connections"], Mapping):
        raise DeclarationError(
            f"{where}: {RESOLVED_KEY}.connections is not a mapping of id to connection"
        )
    agent_part = {key: value for key, value in document.items() if key != RESOLVED_KEY}
    validate_document("agent", agent_part, source=where)
    validate_document(
        "policy", resolved["policies"], source=f"{where}: {RESOLVED_KEY}.policies"
    )
    for connection_id, entry in resolved["connections"].items():
        validate_document(
            "connection",
            entry,
            source=f"{where}: {RESOLVED_KEY}.connections.{connection_id}",
        )
    return Resolved(path=directory / RESOLVED_FILE, data=document)

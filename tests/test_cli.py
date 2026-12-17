"""The gete command: exit codes and what it prints."""

from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from conftest import FakeGcp, ProjectBuilder

from gete.cli import main
from gete.errors import DeclarationError
from gete.register import AccessReading


@pytest.mark.usefixtures("below_project")
def test_validate_exits_zero_when_everything_is_fine(project: ProjectBuilder) -> None:
    project.write_agent("mail-triage")
    result = CliRunner().invoke(main, ["validate"])
    assert result.exit_code == 0, result.output
    assert "1 agent" in result.output


@pytest.mark.usefixtures("below_project")
def test_validate_lists_every_problem_and_exits_one(project: ProjectBuilder) -> None:
    project.write_agent(
        "mail-triage",
        {
            "connections": ["salesforce"],
            "runtime": {"agent_engine": {"env": {"GOOGLE_CLOUD_PROJECT": "x"}}},
        },
    )
    result = CliRunner().invoke(main, ["validate"])
    assert result.exit_code == 1
    assert "salesforce" in result.output
    assert "GOOGLE_CLOUD_PROJECT" in result.output


@pytest.mark.usefixtures("outside_any_project")
def test_validate_reports_a_missing_project_file() -> None:
    result = CliRunner().invoke(main, ["validate"])
    assert result.exit_code == 1
    assert "gete.yaml" in result.output


@pytest.mark.usefixtures("below_project")
def test_register_passes_the_authorizations_to_reset_through(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The flag deletes; it has to arrive as given, once per authorization."""
    from gete.register import Summary

    seen: dict[str, Any] = {}

    def fake_register(
        project: Any, gcp: Any, notice: Path, names: Any, reset: Any
    ) -> Summary:
        seen["names"] = names
        seen["reset"] = list(reset)
        return Summary(registered=["finance"])

    monkeypatch.setattr("gete.cli.register_project", fake_register)
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: object())
    project.write_agent("finance", {"connections": ["freee"]})
    result = CliRunner().invoke(
        main,
        [
            "register",
            "finance",
            "--reset-authorization",
            "finance-freee",
            "--reset-authorization",
            "finance-github",
        ],
    )
    assert result.exit_code == 0, result.output
    assert seen == {"names": ["finance"], "reset": ["finance-freee", "finance-github"]}


def test_version_is_shown() -> None:
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert result.output.startswith("gete, version ")


@pytest.mark.usefixtures("below_project")
def test_a_failure_inside_the_import_check_is_a_message_not_a_traceback(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(directory: Path, **kwargs: Any) -> None:
        raise DeclarationError("requirements.txt cannot be read")

    monkeypatch.setattr("gete.importcheck.import_check", boom)
    project.write_agent("mail-triage")
    result = CliRunner().invoke(main, ["validate", "--import-check"])
    assert result.exit_code == 1
    assert "requirements.txt cannot be read" in result.output
    assert not isinstance(result.exception, DeclarationError)


@pytest.mark.usefixtures("below_project")
def test_access_prints_what_it_reads(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_read(project: Any, gcp: Any, names: Any) -> AccessReading:
        seen["names"] = names
        return AccessReading(
            lines=[
                "# finance: registration 7",
                "access:",
                "  users:",
                "    - group:a@example.com",
            ]
        )

    monkeypatch.setattr("gete.register.read_project_access", fake_read)
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: object())
    project.write_agent("finance")
    result = CliRunner().invoke(main, ["access", "finance"])
    assert result.exit_code == 0, result.output
    assert seen == {"names": ["finance"]}
    assert "    - group:a@example.com" in result.output.splitlines()


@pytest.mark.usefixtures("below_project")
def test_access_refuses_a_name_no_agent_carries(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: object())
    project.write_agent("finance")
    result = CliRunner().invoke(main, ["access", "nobody"])
    assert result.exit_code == 1
    assert "no agent named nobody" in result.output


@pytest.mark.usefixtures("below_project")
def test_access_exits_one_when_an_agent_could_not_be_read(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dump redirected to a file in a script must not pass as complete."""
    reading = AccessReading(
        lines=["# finance: cannot read: 403 permission denied"], unread=["finance"]
    )
    monkeypatch.setattr(
        "gete.register.read_project_access", lambda project, gcp, names: reading
    )
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: object())
    project.write_agent("finance")
    result = CliRunner().invoke(main, ["access"])
    assert result.exit_code == 1
    assert "# finance: cannot read: 403 permission denied" in result.stdout
    assert "1 agent(s) could not be read" in result.stderr


UNPREFIXED = {"access": {"users": ["team@example.com"]}}


@pytest.mark.usefixtures("below_project")
def test_register_fails_on_an_agent_yaml_that_did_not_load(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Left out quietly, an agent whose access does not pass the schema would
    keep whatever users the console gave it while CD passes."""
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: FakeGcp())
    project.write_agent("finance", UNPREFIXED)
    project.write_agent("notes")
    result = CliRunner().invoke(main, ["register"])
    assert result.exit_code == 1
    assert "agents/finance/agent.yaml: access.users.0" in result.stdout
    assert "notes: no registration.gemini_enterprise.engine; skipped" in result.stdout
    assert "1 problem(s) left agents out" in result.stderr


@pytest.mark.usefixtures("below_project")
def test_register_by_name_says_which_agents_did_not_load(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: FakeGcp())
    project.write_agent("finance", UNPREFIXED)
    result = CliRunner().invoke(main, ["register", "finance"])
    assert result.exit_code == 1
    assert "no agent named finance" in result.stderr
    assert "agents/finance/agent.yaml: access.users.0" in result.stderr


@pytest.mark.usefixtures("below_project")
def test_access_fails_on_an_agent_yaml_that_did_not_load(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: FakeGcp())
    project.write_agent("finance", UNPREFIXED)
    project.write_agent("notes")
    result = CliRunner().invoke(main, ["access"])
    assert result.exit_code == 1
    assert "# notes: not listed in any engine" in result.stdout
    assert "agents/finance/agent.yaml: access.users.0" in result.stderr


@pytest.mark.usefixtures("below_project")
def test_register_by_name_says_but_does_not_fail_on_another_agent_yaml(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registering one agent by hand should not fail on another agent's
    mistake; a run over every agent still does."""
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: FakeGcp())
    project.write_agent("finance", UNPREFIXED)
    project.write_agent("notes")
    result = CliRunner().invoke(main, ["register", "notes"])
    assert result.exit_code == 0, result.output
    assert "agents/finance/agent.yaml: access.users.0" in result.stdout
    assert "1 problem(s) left agents out" in result.stderr


@pytest.mark.usefixtures("below_project")
def test_access_by_name_says_but_does_not_fail_on_another_agent_yaml(
    project: ProjectBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gete.gcp.GcpClient", lambda quota_project: FakeGcp())
    project.write_agent("finance", UNPREFIXED)
    project.write_agent("notes")
    result = CliRunner().invoke(main, ["access", "notes"])
    assert result.exit_code == 0, result.output
    assert "# notes: not listed in any engine" in result.stdout
    assert "agents/finance/agent.yaml: access.users.0" in result.stderr

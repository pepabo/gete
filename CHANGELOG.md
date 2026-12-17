# Changelog

## [v0.6.3](https://github.com/pepabo/gete/compare/v0.6.2...v0.6.3) - 2026-12-17

- Leave other agents' schema problems out of a named run's exit code by @kenchan in https://github.com/pepabo/gete/pull/113

## [v0.6.2](https://github.com/pepabo/gete/compare/v0.6.1...v0.6.2) - 2026-12-17

- Declare who may use an agent by @kenchan in https://github.com/pepabo/gete/pull/111

## [v0.6.1](https://github.com/pepabo/gete/compare/v0.6.0...v0.6.1) - 2026-11-11

- Let an openapi block drop parts of a result by @haruotsu in https://github.com/pepabo/gete/pull/104
- Let an mcp block fix a tool's arguments by @haruotsu in https://github.com/pepabo/gete/pull/105
- Let an mcp block name the arguments the model may write by @haruotsu in https://github.com/pepabo/gete/pull/106

## [v0.5.2](https://github.com/pepabo/gete/compare/v0.5.1...v0.5.2) - 2026-11-10

- Bump google-auth from 2.57.1 to 2.58.0 by @dependabot[bot] in https://github.com/pepabo/gete/pull/76
- Bump ruff from 0.16.6 to 0.16.7 by @dependabot[bot] in https://github.com/pepabo/gete/pull/78
- Bump Songmu/tagpr from 1.20.3 to 1.21.4 by @dependabot[bot] in https://github.com/pepabo/gete/pull/99
- Update google-adk[mcp] requirement from <2.9,>=2.6 to >=2.6,<2.10 by @dependabot[bot] in https://github.com/pepabo/gete/pull/77
- Bump astral-sh/setup-uv from 10.0.1 to 10.3.3 by @dependabot[bot] in https://github.com/pepabo/gete/pull/100
- Upgrade locked packages that have published security advisories by @haruotsu in https://github.com/pepabo/gete/pull/102
- Allow google-adk up to 2.14 by @haruotsu in https://github.com/pepabo/gete/pull/103

## [v0.5.1](https://github.com/pepabo/gete/compare/v0.5.0...v0.5.1) - 2026-10-20

- Let an agent's model name the Vertex AI location it is called in by @haruotsu in https://github.com/pepabo/gete/pull/95

## [v0.4.1](https://github.com/pepabo/gete/compare/v0.4.0...v0.4.1) - 2026-10-14

- Add tokens.issuer: optional for providers whose JWTs name no issuer (Zendesk) by @haruotsu in https://github.com/pepabo/gete/pull/90

## [v0.3.1](https://github.com/pepabo/gete/compare/v0.3.0...v0.3.1) - 2026-10-13

- Group agents by engine in the directory tree by @haruotsu in https://github.com/pepabo/gete/pull/88

## [v0.2.24](https://github.com/pepabo/gete/compare/v0.2.23...v0.2.24) - 2026-10-08

- Name the Gemini Enterprise engines once in gete.yaml by @haruotsu in https://github.com/pepabo/gete/pull/86

## [v0.2.23](https://github.com/pepabo/gete/compare/v0.2.22...v0.2.23) - 2026-09-30

- Add a github-app connection whose tokens gete issues itself by @haruotsu in https://github.com/pepabo/gete/pull/83

## [v0.2.22](https://github.com/pepabo/gete/compare/v0.2.21...v0.2.22) - 2026-09-30

- Check token prefix overlap per agent, not across the registry by @haruotsu in https://github.com/pepabo/gete/pull/81

## [v0.2.21](https://github.com/pepabo/gete/compare/v0.2.20...v0.2.21) - 2026-09-15

- Bump Songmu/tagpr from 1.20.2 to 1.20.3 by @dependabot[bot] in https://github.com/pepabo/gete/pull/70
- Bump ruff from 0.16.5 to 0.16.6 by @dependabot[bot] in https://github.com/pepabo/gete/pull/71
- Bump types-pyyaml from 6.0.12.20260815 to 6.0.12.20260906 by @dependabot[bot] in https://github.com/pepabo/gete/pull/72
- Bump google-auth from 2.57.0 to 2.57.1 by @dependabot[bot] in https://github.com/pepabo/gete/pull/73

## [v0.2.20](https://github.com/pepabo/gete/compare/v0.2.19...v0.2.20) - 2026-09-10

- Bump Songmu/tagpr from 1.20.1 to 1.20.2 by @dependabot[bot] in https://github.com/pepabo/gete/pull/60
- Bump ruff from 0.16.4 to 0.16.5 by @dependabot[bot] in https://github.com/pepabo/gete/pull/61
- Update google-adk[mcp] requirement from <2.8,>=2.6 to >=2.6,<2.9 by @dependabot[bot] in https://github.com/pepabo/gete/pull/62
- Bump google-auth from 2.56.3 to 2.57.0 by @dependabot[bot] in https://github.com/pepabo/gete/pull/63
- Bump click from 8.4.2 to 8.5.0 by @dependabot[bot] in https://github.com/pepabo/gete/pull/64
- Replace Click's deprecated isolated_filesystem in the CLI tests by @haruotsu in https://github.com/pepabo/gete/pull/68

## [v0.2.19](https://github.com/pepabo/gete/compare/v0.2.18...v0.2.19) - 2026-09-09

- Say in the schema what a verified date records by @haruotsu in https://github.com/pepabo/gete/pull/66
- Mark slack-mcp verified and name the toggle it needs by @haruotsu in https://github.com/pepabo/gete/pull/65

## [v0.2.18](https://github.com/pepabo/gete/compare/v0.2.17...v0.2.18) - 2026-09-07

- Read Slack through its MCP server with the user's own token by @haruotsu in https://github.com/pepabo/gete/pull/58

## [v0.2.17](https://github.com/pepabo/gete/compare/v0.2.16...v0.2.17) - 2026-09-03

- Let two prefixless connections share an agent when one names its issuer by @haruotsu in https://github.com/pepabo/gete/pull/56
- Bump ruff from 0.16.3 to 0.16.4 by @dependabot[bot] in https://github.com/pepabo/gete/pull/51

## [v0.2.16](https://github.com/pepabo/gete/compare/v0.2.15...v0.2.16) - 2026-09-02

- Reset one authorization from the command line by @haruotsu in https://github.com/pepabo/gete/pull/53
- Let the model recover from a tool name it made up by @haruotsu in https://github.com/pepabo/gete/pull/54

## [v0.2.15](https://github.com/pepabo/gete/compare/v0.2.14...v0.2.15) - 2026-09-01

- Tell a refused token apart from a missing one by @haruotsu in https://github.com/pepabo/gete/pull/50

## [v0.2.14](https://github.com/pepabo/gete/compare/v0.2.13...v0.2.14) - 2026-08-31

- Accept the token Agent Engine forwards as ephemeral state by @haruotsu in https://github.com/pepabo/gete/pull/48

## [v0.2.13](https://github.com/pepabo/gete/compare/v0.2.12...v0.2.13) - 2026-08-31

- Let an openapi block name its own request root by @haruotsu in https://github.com/pepabo/gete/pull/46

## [v0.2.12](https://github.com/pepabo/gete/compare/v0.2.11...v0.2.12) - 2026-08-28

- Name freee's API root in the catalog by @haruotsu in https://github.com/pepabo/gete/pull/43
- Add freee-mcp, the hosted MCP server, to the catalog by @haruotsu in https://github.com/pepabo/gete/pull/44

## [v0.2.11](https://github.com/pepabo/gete/compare/v0.2.10...v0.2.11) - 2026-08-28

- Judge a JWT by its issuer, not its shape by @haruotsu in https://github.com/pepabo/gete/pull/41

## [v0.2.10](https://github.com/pepabo/gete/compare/v0.2.9...v0.2.10) - 2026-08-27

- Let an agent select scopes from a connection's menu by @haruotsu in https://github.com/pepabo/gete/pull/37
- Let a declaration reach into the body and count up what goes out by @haruotsu in https://github.com/pepabo/gete/pull/39
- Prune the description to the declared operations at packing time by @haruotsu in https://github.com/pepabo/gete/pull/40

## [v0.2.9](https://github.com/pepabo/gete/compare/v0.2.8...v0.2.9) - 2026-08-27

- Let a connection be written with PUT and PATCH by @haruotsu in https://github.com/pepabo/gete/pull/33
- Add the Zendesk connection to the catalog by @haruotsu in https://github.com/pepabo/gete/pull/34
- Declare tools from an OpenAPI description by @haruotsu in https://github.com/pepabo/gete/pull/35

## [v0.2.8](https://github.com/pepabo/gete/compare/v0.2.7...v0.2.8) - 2026-08-27

- Say which index an install from git resolves through by @haruotsu in https://github.com/pepabo/gete/pull/25
- Let a connection leave its root open until the installation names it by @haruotsu in https://github.com/pepabo/gete/pull/27
- Offer one reauthorization tool per connection, not per toolset by @haruotsu in https://github.com/pepabo/gete/pull/28
- Let a connection ask for PKCE by @haruotsu in https://github.com/pepabo/gete/pull/29
- Give a connection somewhere to say what a person must do first by @haruotsu in https://github.com/pepabo/gete/pull/30
- Let a connection be read with POST and with fixed headers by @haruotsu in https://github.com/pepabo/gete/pull/31
- Add the Notion MCP endpoint to the catalog by @haruotsu in https://github.com/pepabo/gete/pull/32

## [v0.2.7](https://github.com/pepabo/gete/compare/v0.2.6...v0.2.7) - 2026-08-26

- Document the way from an empty project to a listed agent by @haruotsu in https://github.com/pepabo/gete/pull/22
- Check token elimination per agent, not across the registry by @haruotsu in https://github.com/pepabo/gete/pull/24

## [v0.2.6](https://github.com/pepabo/gete/compare/v0.2.5...v0.2.6) - 2026-08-25

- Let a pattern replace matched digits with their count by @haruotsu in https://github.com/pepabo/gete/pull/19

## [v0.2.5](https://github.com/pepabo/gete/compare/v0.2.4...v0.2.5) - 2026-08-25

- Accept --external without the directory argument by @haruotsu in https://github.com/pepabo/gete/pull/17

## [v0.2.4](https://github.com/pepabo/gete/compare/v0.2.3...v0.2.4) - 2026-08-25

- Resolve packages through the malware-blocking mirror, by declaration by @haruotsu in https://github.com/pepabo/gete/pull/12
- Bump hashicorp/setup-terraform from 3.1.2 to 4.0.1 by @dependabot[bot] in https://github.com/pepabo/gete/pull/8
- Bump actions/checkout from 5.1.0 to 7.0.1 by @dependabot[bot] in https://github.com/pepabo/gete/pull/9
- Bump astral-sh/setup-uv from 7.6.0 to 10.0.1 by @dependabot[bot] in https://github.com/pepabo/gete/pull/10
- Verify ADK 2.7 and widen the pin to include it by @haruotsu in https://github.com/pepabo/gete/pull/15
- Close the gaps in the archive, redaction, and logging boundaries by @haruotsu in https://github.com/pepabo/gete/pull/14
- Post to Slack as a bot behind a declared shared credential by @haruotsu in https://github.com/pepabo/gete/pull/16

## [v0.2.3](https://github.com/pepabo/gete/compare/v0.2.2...v0.2.3) - 2026-08-24

- Pin workflow actions by commit, with Dependabot moving the pins by @haruotsu in https://github.com/pepabo/gete/pull/5
- Ask an owner to review the supply chain surface by @haruotsu in https://github.com/pepabo/gete/pull/6

## [v0.2.2](https://github.com/pepabo/gete/compare/v0.2.1...v0.2.2) - 2026-08-24

- Relock dependencies against pypi.org by @haruotsu in https://github.com/pepabo/gete/pull/3

## [v0.2.1](https://github.com/pepabo/gete/compare/v0.2.0...v0.2.1) - 2026-08-24

- Point at the repository's new home under pepabo by @haruotsu in https://github.com/pepabo/gete/pull/2

## [v0.1.1](https://github.com/haruotsu/gete/compare/v0.1.0...v0.1.1) - 2026-08-24

- Let policies choose the mask texts by @haruotsu in https://github.com/haruotsu/gete/pull/6
- Allow empty env values as declared knobs by @haruotsu in https://github.com/haruotsu/gete/pull/7
- Let connections declare the reauthorization prompt by @haruotsu in https://github.com/haruotsu/gete/pull/10

## [v0.0.1](https://github.com/haruotsu/gete/commits/v0.0.1) - 2026-08-24

- Ship gete inside the archive instead of pinning it from PyPI by @haruotsu in https://github.com/haruotsu/gete/pull/5

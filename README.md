# gete

Write an `agent.yaml`, and the agent is deployed to Agent Runtime
(Vertex AI Agent Engine), registered with Gemini Enterprise, and wired to
per-user authorizations.

People adding an agent do not write Python. Instructions live in Markdown;
connections and tools are declared in YAML. Python is only needed for tools
whose logic you implement yourself.

The name is "gate", Gemini flavoured: the gate agents walk through into
Gemini Enterprise.

## Status

0.1 is being assembled. The pieces below exist and are tested; the first
release follows once an existing installation runs on them unchanged.

## How it fits together

```
agent.yaml ──validate──▶ archive ──▶ Agent Engine ──register──▶ Gemini Enterprise
    │                      │              │                           │
gete.yaml            gete_entry.py   reasoning engine        authorization per
policies/*.yaml      agent.resolved  (Terraform module)       agent × connection
connections          requirements.txt                        registration → engine
```

- **Declarations** — `gete.yaml` (project, policies, connections) and one
  `agents/<name>/agent.yaml` per agent. JSON Schemas reject unknown keys.
- **Policies** — rules every agent gets from the outside: text put in front of
  the instruction, redaction of tool results, confirmation of writes. gete
  fixes the shape; the text is yours.
- **Connections** — external services read with the *user's* token, which
  Gemini Enterprise hands over per authorization. gete's client only sends a
  token to the hosts the connection declares, and only when it has the
  connection's shape. That guard covers builtin and MCP tools; a python tool
  is handed the caller's token to work with, so where the token goes from
  there is its code's doing — reviewing an agent's `src/` is reviewing that.
- **Shared credentials** — the opposite trust model, for writes that have no
  per-user token to ride on: one credential the agent holds, acting for
  whoever calls it. The tools and their guardrails ship with gete; a
  declaration can only switch them on.
- **Runtime** — builds the ADK agent from `agent.resolved.yaml`, carries the
  user's token to the tools (builtin, MCP, OpenAPI, python), redacts what
  comes back.
- **Delivery** — a deterministic archive, a Terraform module, and `register`
  for the parts Terraform has no resources for.

## Quick start

```sh
uv tool install "gete[cli] @ git+https://github.com/pepabo/gete"
gete init mail-triage          # gete.yaml, policies/example.yaml, agents/mail-triage/
$EDITOR agents/mail-triage/instruction.md
gete validate
gete run mail-triage           # talk to it locally
gete terraform                 # one module call per agent, under terraform/
gete register                  # once the engines exist: authorizations and the listing
```

The rest of the way — the GCP project, the Terraform root the generated module
calls need, and the one registration a person makes by hand — is in
[docs/quickstart.md](docs/quickstart.md). That install resolves from whatever
index your uv names, PyPI unless you say otherwise;
[the index it resolves from](docs/quickstart.md#the-index-this-resolves-from)
covers pointing it at a mirror.

## Commands

| Command | What it does | Touches GCP |
|---|---|---|
| `gete init [<engine>/]<name>` | Scaffold an agent (and the project if there is none); below an engine's directory when one is given | no |
| `gete validate [--check-secrets] [--import-check]` | Schemas and rules; optionally secrets' versions and a deployment-shaped import | `--check-secrets` reads |
| `gete run <name>` | Local conversation; tokens from `GETE_TOKEN_<CONNECTION>` | calls the model |
| `gete graph [name...]` | Mermaid diagram of agents, engines, tools, connections | no |
| `gete connections [id]` | Catalog plus your own; with an id, what a person must prepare | no |
| `gete archive <dir> [--out file]` | The tar.gz Agent Engine receives; `--external` for Terraform | no |
| `gete terraform [--out dir] [--check]` | Generate module calls; `--check` fails when stale | no |
| `gete access [name...]` | Who may use each registered agent, printed as `access:` blocks to paste | reads |
| `gete register [name...] [--reset-authorization <agent>-<connection>]` | Create/update authorizations, bring registrations in line; the flag resets one authorization and everyone approves it again | writes |

Exit codes: 0 on success, 1 when a check fails. `register` exits 0 when steps
remain for a person (they are written to `registration-notice.md`) and 1 only
when an agent could not be processed at all, when declared `access` could
not be put in place, or when an `agent.yaml` did not load. With names given,
an `agent.yaml` that did not load is printed but does not change the exit
code: a named agent that did not load is already refused as unknown.

## A project

```
gete.yaml
policies/
  finance.yaml
agents/
  mail-triage/
    agent.yaml
    instruction.md
  partner-review/
    agent.yaml
    instruction.md
    src/                     python tools, packaged with the agent
    requirements.txt         their extra dependencies
terraform/                   generated by `gete terraform`
```

See [`examples/minimal`](examples/minimal) for the smallest working project.

### agent.yaml

```yaml
name: partner-review
display_name: Quarterly partner review
description: Aggregates spend per partner from freee and drafts the review.
model: gemini-2.5-flash
instruction: ./instruction.md

connections: [freee]            # read with the user's own authorization

tools:
  - mcp:
      url: https://mcp.freee.example/mcp
      connection: freee         # the user's token rides along as Authorization
      allow: [get_deals, get_partners]
      effect: read
      does_not: Does not create, update, or approve anything.
  - python:
      ref: partner_review.agent:TOOLS
      effect: read
source: ./src

runtime:
  agent_engine:
    env: {FREEE_COMPANY_ID: "123456"}
    secret_env: {SOME_TOKEN: some-secret-name}   # names only; values stay in Secret Manager

registration:
  gemini_enterprise:
    engine: my-app_1234567890   # from the console URL; omit to deploy without listing
```

A plain `model` is called in the region the agent runs in. A model offered
only in another Vertex AI location, such as a preview model that lives only
in `global`, names that location:

```yaml
model:
  id: gemini-3-flash-preview
  location: global
```

Agent Engine sets `GOOGLE_CLOUD_LOCATION` to the agent's region, and a full
resource path in `model` still goes to that region's endpoint, so the
location is declared here instead.

The location is handed to the Gemini client, so `validate` refuses it for a
model ADK does not serve as Gemini. Such a model is always called on Vertex
AI, including under `gete run`: a `GOOGLE_API_KEY` for the Gemini Developer
API is not enough there, and the project comes from `GOOGLE_CLOUD_PROJECT`
and application default credentials.

Tools that do not say `effect: read` count as writes, which is what the
`has_write_tools` policies key on.

`allow` and `effect` are declared per `mcp:` block, so one server's reads and
writes are split by naming it twice — the same `url` and `connection`, two
lists of tool names, two effects. Where a server hands out one grant for both,
that is the only place an agent can say it means to read.

`params` fixes a tool's argument, as it does for an `openapi:` block:

```yaml
tools:
  - mcp:
      url: https://mcp.docs.example/mcp
      connection: docs
      allow: [search, fetch]
      effect: read
      params:
        search:
          scope: {value: team-handbook}   # searched within this scope only
      only:
        search: [query]                 # and nothing else the server takes
```

The argument is taken out of the schema the model is shown, and every call
carries the declared value over anything the model wrote, so a scope asked
for in the instruction and forgotten by the model cannot widen the search.
The tool names come out of `allow`, and `validate` holds them against it: a
misspelt name would otherwise fix nothing and leave the tool it meant
offered as it is. A server's schemas are listed while the agent runs, not
packed, so that is where each fixed argument is checked. A tool whose
schema no longer declares it — renamed on the server, say — is not offered,
and the log says which tool and argument, rather than the value riding
under a name the server ignores.

Fixing one argument leaves every other argument the tool takes, and some
may widen what the fixed one bounds, including one the server adds
later. `only` names the arguments the model may write, as it
does for an `openapi:` block. Everything else is taken out of the
schema the model is shown and dropped from each call, even when the model
writes it; a `params` value still rides, and `validate` refuses an argument
that is both listed and fixed. Because the schemas are listed live, naming
what goes out is what keeps a new argument from reaching the model before
anyone has declared it. An argument `only` names that the server does not
declare is logged, and the tool is still offered: nothing is opened up by
the miss. A tool whose schema requires an argument that `only` does not
list and `params` does not fix is not offered, and the log says which:
every call would go out without it, and the server would refuse each one.

With more than one engine, name them once in `gete.yaml` and let each agent
refer to one by name:

```yaml
# gete.yaml
gemini_enterprise:
  engines:
    sales: my-sales-app_1234567890
    support: my-support-app_1234567891
```

```yaml
# agents/partner-review/agent.yaml
registration:
  gemini_enterprise:
    engine: sales
```

Once the engines are named, every `engine` is one of the names: `validate`
refuses a name no engine carries, and refuses an id even when it is right,
since accepting both would let an id copied from the agent next door land on
the wrong engine unnoticed. Each id is written once, so a rebuilt engine is
one line, and `gete graph` and `gete register` say the name.

With the engines named, the tree itself can say where each agent is listed.
A directory below `agents/` that carries an engine's name holds the agents
listed in that engine, and they declare no `registration` block:

```
agents/
  sales/
    partner-review/agent.yaml    listed in sales
    mail-triage/agent.yaml       listed in sales
  support/
    ticket-digest/agent.yaml     listed in support
  local-only/agent.yaml          listed nowhere, as before
```

`gete init sales/partner-review` starts an agent there. The name still
matches the agent's own directory, so the module address, service account,
and archive do not change when an agent moves into a group: the generated
module call points at the new path, and nothing is recreated. Groups go one
level deep. A directory below `agents/` with no `agent.yaml` that names no
engine is reported by `validate` rather than stepped over, since a misspelt
engine would otherwise drop every agent below it from the project, and the
next apply would destroy them. A `registration` block inside a group is
accepted while it agrees with the directory, and reported once it does not.

### Who may use an agent

Whoever a registered agent's policy names under
`roles/discoveryengine.agentUser` may use it. An agent can declare them:

```yaml
access:
  users:
    - group:reviewers@example.com
    - user:someone@example.com
```

`gete register` then makes that binding name exactly these principals, right
after it brings the registration's authorizations in line. The owner and any
conditional binding stay as read, and the etag goes back with the write, so a
policy changed in the console meanwhile is refused rather than overwritten; a
policy read without an etag is not written at all. Write each principal the
way IAM does, with its prefix (`group:…`, `user:…`) and the address in
lowercase.

Without `access`, the policy is neither read nor written: users granted in
the console stay, and adopting a new gete version takes nobody's access away.
Declaring `access` replaces them, so look at what is there first:

```sh
gete access partner-review     # reads only; prints a block to paste
```

```yaml
# partner-review: registration 1234567890, sharing RESTRICTED, state ENABLED
#   left as is: roles/discoveryengine.agentOwner: user:owner@example.com
#   agent.yaml declares no access
access:
  users:
    - group:reviewers@example.com
```

A principal the policy holds but `access.users` cannot name, such as a
deleted user or `allUsers`, is printed as a `not declarable` comment instead
of in the block. `gete access` exits 1 when an agent could not be read.

The policy restricts only a registration shared with chosen users: sharing
scope `RESTRICTED`, or `SCOPE_UNSPECIFIED`, which behaves the same and is what
a registration that reports no scope has. A registration shared with
everyone, or still private to its creator, fails the agent with a line saying
so instead of a write that would restrict nothing. So does an owner listed among the users, which Gemini
Enterprise refuses, and so does a denied read or write. Any of these makes the
run exit 1: CD should not pass while the users in effect differ from the
declared ones. For the same reason, an agent.yaml that fails its schema fails
a run over every agent rather than being left out quietly, and access is not
written while two registrations point at the agent.

A new registration's notice says that the declared users are given access on
the next release, not by registering the agent: whoever registers it may read
only the notice.

The caller needs `discoveryengine.agents.getIamPolicy`, `setIamPolicy` and
`manage`, which `roles/discoveryengine.admin` holds, the role `gete register`
already needs. Access is set even while the registration's authorizations
wait on a person, since the policy does not depend on them. Until an agent is
registered at all, nobody can use it; its access waits, and the run says so.
A conditional agentUser binding is left as is, and the run names who it still
lets in.

`access` is a setting of the registration, not of the deployment: it stays
out of the archive, so changing the users does not redeploy the agent.

### Tools from an OpenAPI description

A service that publishes an OpenAPI description but runs no MCP server can be
declared without writing Python:

```yaml
tools:
  - openapi:
      spec: ./specs/helpdesk.yaml         # read at packing time, travels in the archive
      connection: helpdesk
      operations: [ListSearchResults, ShowTicket, ListTicketComments]
      effect: read
      does_not: Results are the caller's own view; not found is not proof of absence.
      params:
        ListSearchResults:
          query: {prefix: "type:ticket "}
          per_page: {value: 25}
      describe:
        ListSearchResults: Search tickets. The kind is fixed to tickets.
      omit:
        ListSearchResults: [results.fields]   # every search result, one by one
        ShowTicket:
          - ticket.fields                     # the custom fields again, under another name
          - path: ticket.custom_fields        # just the ones that hold no value
            where_empty: value
  - openapi:
      spec: ./specs/helpdesk.yaml
      connection: helpdesk
      operations: [UpdateTicket]
      effect: write
      only:
        UpdateTicket: [ticket_id, ticket.comment.body]   # all the model may write
      params:
        UpdateTicket:
          ticket.comment.public: {value: false}          # internal note, never mail
```

- **`operations` is required, never defaulted.** A published description
  holds far more than an agent means to expose — hundreds of operations is
  normal — and forgetting to choose must not mean offering everything.
  Operations are picked by `operationId`, which also becomes the tool's name.
- **Request URLs are built from the connection's `base_url`.** The
  description's own `servers` are never read: a published root may carry
  variables, a stale default, or another tenant. The client's destination
  check and token rules hold exactly as for every other request.
- **A block may name its own root with `base_url`.** A connection that
  spans several APIs — `google` lists one host per API and deliberately
  declares no root — leaves nothing to build URLs from, and rooting the
  whole installation in `gete.yaml` would point every block of that
  connection at one API. `base_url` on the block picks the API that block
  speaks to; `validate` holds it against the connection's `hosts` (below
  the path for a `host/path/` entry), so the ceiling does not move. Where
  both roots are declared, the block's wins.
- **`params` keeps what the code it replaces used to enforce.** `value`
  fixes a parameter and takes it out of what the model sees — its value is
  declared, so there is nothing left for the model to say. `prefix` and
  `suffix` wrap what the model writes; the declared text comes first, so
  nothing the model writes can displace it.
- **A dotted name reaches into the JSON body.** Services commonly nest what
  matters: whether a helpdesk comment goes out to the requester is a boolean
  two levels down. `ticket.comment.public: {value: false}` pins it there —
  the leaf disappears from what the model sees, and the declared value is
  written wherever its parent object is sent, overwriting anything found
  there and never conjuring the parent up. A name that matches a parameter
  literally keeps meaning that parameter.
- **`only` names what the model may write.** Published update operations
  accept the whole record — status, assignee, tags — when an agent is only
  meant to add a comment. Everything `only` leaves unlisted is taken out of
  the declaration and never sent, even smuggled into the arguments; a
  `params` value still rides. A name a parameter carries literally stays
  that parameter's, as with `params`. Counting up what goes out fails safe
  as the description grows: a new field stays unexposed until someone
  declares it.
- **`omit` keeps results down to what the agent reads.** A published record
  can carry far more than an agent needs — a helpdesk ticket may list its
  custom fields twice, under two names — and every part of a result is
  something the model may misread. A dotted path drops that part
  of the result, stepping through every array on the way, so
  `results.fields` drops it from each search result. With `where_empty`, the
  path names an array that stays, minus the elements whose key holds
  nothing: null, an empty string, an empty array or object, or no such key
  at all. `false` and `0` are values and stay, and so does an element that
  is no object. A result that does not carry the path is left as it came.
  `validate` refuses a path the success responses rule out — one through a
  value they declare as a scalar, or past an object that allows no other
  properties — but not one they merely leave undeclared: published response
  schemas routinely leave out fields the service sends. What is left passes
  the policies' redaction like every other result.
- **`describe` replaces the vendor's text.** Vendor descriptions are written
  for developers sitting next to the docs and often cite links a model
  cannot follow; `does_not` is appended to every tool, as with `mcp:`.
- **The description is fixed at packing time.** `gete archive` takes the
  file into the archive and the runtime reads it from there, so a vendor
  editing their published description changes nothing until someone
  re-archives deliberately.
- **The archive carries only what was declared.** Keep the vendor's
  original in the repo; `gete archive` prunes it to the declared
  operations, path-level parameters and every referenced component
  riding along. Cutting a description down by hand breaks quietly —
  path-level parameters fall away, a flattened `$ref` takes its arguments
  with it, and `validate` cannot tell such a description from one that
  never declared them — so the cutting is gete's job, and `validate` now
  also reports a `{placeholder}` in a path that no path parameter
  declares. The packing then holds the declaration against the pruned
  description, so a reference pruning cannot keep is refused before
  anything deploys.
- **Writes ride the same rails.** PUT, PATCH, and DELETE operations must
  sit in a block declared `effect: write`, which the confirmation policies
  key on, and results pass the same redaction as every other tool. A change
  that may already have been applied is never resent — for a DELETE, what
  it removed usually cannot be brought back, so a confirmation policy on
  write tools is worth having before declaring one.

### Connections

`gete connections` lists what ships: `freee`, `freee-mcp`, `google`, `github`,
`github-app`, `notion-mcp`, `slack-mcp`, and `zendesk`. Add your own or override a catalog
entry in `gete.yaml`:

```yaml
connections:
  github:
    base_url: https://api.github.example.com     # GitHub Enterprise
  internal-api:
    display_name: Internal API
    hosts: [api.internal.example.com]
    token_prefixes: []
    oauth:
      authorization_url: https://auth.internal.example.com/authorize
      token_url: https://auth.internal.example.com/token
      scopes: {read: Read internal data}
```

A `hosts` entry is an exact host name; nothing is matched by suffix. When one
host serves unrelated APIs side by side — `www.googleapis.com` carries Drive
and Calendar next to GCP's storage and compute — the entry can be scoped to a
path prefix, written `host/path/`, and requests must stay below that path.
A bare entry admits every path on its host, so declaring the same host bare
next to a scoped entry — or setting `base_url` on that host, which lists it
bare — is reported: the scoping would silently not happen.

A connection's `oauth.scopes` go to every agent that declares it, so they stay
a read-only minimum. Scopes under `oauth.optional_scopes` are a menu: an agent
gets one only by selecting it in its own declaration, and the selection lands
in that agent's own authorization, so consenting to one agent's writes grants
nothing to any other. A scope outside the menu is refused by `gete validate`.

```yaml
# agent.yaml
connections:
  - freee                       # the defaults only
  - id: google                  # the defaults plus a selection from the menu
    scopes: [https://www.googleapis.com/auth/spreadsheets]
```

`oauth.pkce: true` asks Gemini Enterprise to carry a code challenge through
the flow. An authorization server that requires PKCE refuses the code exchange
without one, and there is no other way to ask for it from a declaration.

`token_prefixes: []` says the service does not announce itself: a token is
taken as its own once no other connection's prefix matches it. A JWT is taken
only if its `iss` claim names the service's own host; one that names no
issuer is left to a connection declaring `issuer: optional` below. Two such
connections cannot be told apart, so an agent may hold only one of them.
Declaring a second one in `gete.yaml` is fine; naming both under one agent's
`connections` is what `gete validate` refuses.

The same goes for prefixes that overlap. A service that runs in more than one
place — github.com, and a GitHub Enterprise Server of your own — issues the
same token shapes from each, so the second one is a connection under its own
id, with a complete definition and the prefix its tokens carry:

```yaml
connections:
  github-ghes:
    display_name: GitHub Enterprise Server
    base_url: https://ghe.example.com/api/v3
    token_prefixes: [ghu_]
    oauth:
      authorization_url: https://ghe.example.com/login/oauth/authorize
      token_url: https://ghe.example.com/login/oauth/access_token
      scopes: {}
```

One agent declares `github` and another `github-ghes`, and each token goes
only to the hosts of the connection it arrived for. An agent naming both is
refused: a `ghu_` token would pass as either's. Leaving `token_prefixes` empty
is not a way around declaring the prefix — a connection that accepts tokens by
elimination refuses every token that carries a prefix declared anywhere in
the project or the catalog, whichever agent holds that connection.

Some services announce themselves without a prefix: their access tokens are
JWTs whose `iss` claim names the service's own host. `tokens.format: jwt` says
so, and gete holds the connection to it — a token that is not such a JWT is
refused, however little else claims it. In return the connection is no longer
accepted by elimination, and an agent may hold it next to one that is:

```yaml
connections:
  internal-billing:
    display_name: Internal Billing
    hosts: [billing.internal.example.com]
    tokens:
      format: jwt      # tokens are JWTs whose iss names this service
    oauth:
      authorization_url: https://auth.billing.example.com/authorize
      token_url: https://auth.billing.example.com/token
      scopes: {}
```

An agent may then write to `internal-billing` and read `internal-api` above,
which keeps the one place a token is taken by elimination. What the two may
not share is an issuer: one authorization server in front of both services
puts its host in either connection's tokens, and `gete validate` refuses that
pairing for the same reason it refuses two anonymous connections.

Some providers issue JWTs that name no issuer at all — Zendesk's carry only
`exp`. Such a token says nothing about whose it is, so neither elimination nor
the format alone takes it. `issuer: optional` says the connection's tokens may
name none:

```yaml
connections:
  zendesk:
    base_url: https://acme.zendesk.com
    tokens:
      format: jwt
      issuer: optional   # Zendesk's JWTs name no issuer
```

A JWT that does name an issuer is still held to the connection's own host.
An agent may hold Zendesk beside `internal-api` and beside `internal-billing`,
since neither takes a JWT naming no issuer, but not beside a second connection
declaring `issuer: optional`: nothing would tell their tokens apart.

Whether a provider issues such tokens can be a setting rather than a promise —
Zendesk does so only with token expiry turned on — so the declaration belongs
in `gete.yaml`, not in a catalog entry that would promise it for every
installation. Without it, every such token the connection is handed is
refused, and the log names the declaration to add. It cuts both ways: turn
that setting off and a token that is not a JWT is refused until the
declaration goes with it.

A service whose root moves with the installation — the tenant in a subdomain,
or a deployment you host — writes its URLs around `{base_url}`, and the
installation fills it in:

```yaml
connections:
  rooted-api:
    display_name: Rooted API
    hosts: []                       # the only host comes from base_url
    base_url: https://acme.example.com
    oauth:
      authorization_url: "{base_url}/oauth/authorizations/new"
      token_url: "{base_url}/oauth/tokens"
      scopes: {read: Read data}
```

Leave `base_url` out and nothing the connection declares is an address: no
host is added, and `gete validate` refuses it where an agent names it. That is
how a definition reaches the catalog without knowing a tenant. Writing a
stand-in host instead would put a name a stranger can register on the list of
places a user's token may be sent.

Some of what a connection needs is not gete's to do. The OAuth client is
registered by a person, at the provider, once; `setup` is where a connection
says so, and `gete connections <id>` prints it next to the secret names and the
redirect URI that registration asks for at the same moment:

```yaml
connections:
  internal-api:
    setup: |
      Register an OAuth client in the service's admin console.
      Put the client id and secret in Secret Manager under the names above.
      The consent screen is the service's own; it grants writing as well.
```

Prose, not a checklist. What matters most about a connection is often not a
step — what the consent screen actually grants, which providers hand out no way
to delete a client again — and no check can see any of it.

```
$ gete connections internal-api
internal-api  Internal API
  ...
  client id       ge-oauth-internal-api-client-id
  client secret   ge-oauth-internal-api-client-secret
  redirect uri    https://vertexaisearch.cloud.google.com/oauth-redirect

Before anyone can authorize:
  Register an OAuth client in the service's admin console.
  ...
```

Two texts reach end users, and an installation writes them in its own
language. `messages.reauthorization` is shown when no token for the connection
arrived: Gemini Enterprise holds no credential for the user yet, so approving
the connection there is what helps. `messages.rejected` is shown when a token
arrived and the service refused it. Approving again does not help then —
Gemini Enterprise shows its consent screen only while it holds no credential,
and it never asks the provider whether the one it holds is still good — so the
text sends the user to an operator, who resets the authorization:

```sh
gete register --reset-authorization <agent>-<connection>
```

That unlinks the authorization from the registration that holds it, deletes
it, and recreates and binds it in the same run; every user of that agent
approves the connection again. The name has to match a declared agent and one
of its connections, since the run deletes what it names. It is a command for
the day it is needed: left in a CD invocation, it would send every user back
to the consent screen on every release.

```yaml
connections:
  internal-api:
    messages:
      reauthorization: Approve Internal API in Gemini Enterprise and try again.
      rejected: Internal API refused the authorization; ask the operator to reset it.
```

Adding a connection to the catalog is one YAML file under
`src/gete/catalog/connections/`; the conformance tests check it.

### Connections gete issues tokens for

Some reads have no user's token behind them either: the agent is meant to
read the same repositories whoever calls it. `github-app` is a connection whose tokens gete issues itself, from
a GitHub App's private key, instead of receiving them from Gemini Enterprise.
Agents use it from `openapi` blocks (and python tools through gete's client)
exactly like any other connection — `operations`, `params`, `does_not`, and
the host check all apply as before:

```yaml
# gete.yaml
connections:
  github-app:
    base_url: https://ghe.example.com/api/v3   # leave out for github.com
    app:
      app_id: 123
      private_key_secret: ge-github-app-private-key
      # The ceiling of every token issued through this connection
      repositories: [example-org/requests]
      permissions: {issues: read}

# agent.yaml
connections: [github-app]
tools:
  - openapi:
      spec: ./specs/github.yaml
      connection: github-app
      effect: read
      operations: [SearchIssues, GetIssue, ListIssueComments]
      params:
        SearchIssues:
          q: {prefix: "repo:example-org/requests is:issue "}
```

For such a connection gete:

- signs an RS256 App JWT from `app_id` and the key, backdated a minute and
  valid for less than ten, and finds the installation through the first of
  `repositories` the App is installed on
  (`GET /repos/{owner}/{repo}/installation`);
- asks for an installation token narrowed to `repositories` and
  `permissions`, and reuses it in the process until a few minutes before
  its `expires_at`;
- creates no Gemini Enterprise authorization and offers no reauthorization
  tool. A missing key, or GitHub refusing to issue a token, is reported to
  the user as text;
- delivers the key like `secret_env`: `private_key_secret` reaches the
  deployment as `GETE_APP_KEY_GITHUB_APP`, which the agent cannot set
  itself. The App ID and the ceiling travel in the resolved declaration.
  `gete run` reads the PEM from the same variable. When the agent is built,
  before its own modules are imported, gete takes the variable out of the
  environment and keeps the key to itself;
- draws the connection in `gete graph` marked `(bot)`, like a shared
  credential.

`repositories` must share one owner, since a token comes from one
installation. `permissions` is required: left out, a token would carry
everything the installation was granted. Whoever can call the agent acts as
the App within that ceiling, whatever they could reach on GitHub
themselves, so keep it to what the agent's tools read. `mcp` blocks cannot
use an app connection yet.

The ceiling binds the tokens gete issues, not the key. Python tools run in
the same process as gete, and code that goes looking for the key there can
find it and issue a token with the installation's whole grant. Taking it out
of the environment keeps it away from tools reading their settings and from
processes they start; it is not a sandbox. Grant the App itself no more than
the agents holding the connection may do, and review the python tools of
those agents as code that holds the key.

### Shared credentials

A connection reads with the caller's token. Some writes have no such token
to ride on — posting to Slack from an agent nobody has authorized is one —
so gete also ships tools that act with a credential the agent holds.
Whoever can call the agent acts through that credential; the tools
and their guardrails ship with gete, and a declaration can only name them:

```yaml
# agent.yaml
shared_credentials: [slack_post]

# gete.yaml — the secret is named once for the project
shared_credentials:
  slack_post:
    token_secret: slack-bot-token    # Secret Manager secret holding the xoxb- token
```

`slack_post` previews a post, posts it as the bot once the user approved,
and reads a single linked message — never the channel around it. The fence
moves with the destination: a public channel takes inviting the bot, a
private channel takes its ID in the agent's `SLACK_ALLOWED_PRIVATE_CHANNELS`
env, and direct messages are never posted to. Text the policies' redact
patterns would change is refused rather than masked, and who posted where is
logged — never what. Declaring the credential counts as `has_write_tools`,
and policies can key on `has_shared_credentials`.

Delivery wires `token_secret` into the deployment's `secret_env`; the agent
neither writes nor can change which secret the credential comes from. The
Slack app behind the token needs a bot user with `chat:write`,
`channels:read`, `groups:read`, `channels:history`, and `groups:history` —
and not `chat:write.public`, which would let the bot past the invitation
fence. Locally, `gete run` reads the token from `SLACK_BOT_TOKEN`.

## Development

```sh
uv sync --all-extras
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run mypy
```

The version is derived from git tags (`hatch-vcs`); it is not written in
`pyproject.toml`. Everything in this repository is written in English.

## License

Apache-2.0

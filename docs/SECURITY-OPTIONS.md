# Securing DocFlow and ChartFlow

This document is the same in both repositories. [DocFlow](https://github.com/royles/RAGFramework) and [ChartFlow](https://github.com/royles/ChartFramework) share one architecture, so one security design should cover both. It sets out the options that were compared, then the [decision](#decision) and what was built.

## Three ways in, one process

Each app is a single FastAPI process on `127.0.0.1:$CDSW_APP_PORT`, behind the Cloudera AI application proxy. It serves three kinds of caller:

| Surface | Callers | Path | What they need |
| --- | --- | --- | --- |
| UX | People, in a browser | `/`, `/api/*` from the UI | Single sign-on, a session, roles |
| REST API | Automation: pipelines, schedulers, scripts | `/api/*` | Non-interactive machine credentials, scopes, rotation |
| MCP | AI agents and agent harnesses | `/mcp` (Streamable HTTP) | Credentials an MCP client can obtain or hold, per-tool scopes, a clear audience |

```mermaid
flowchart LR
  people[People] --> ux["UX: browser session"]
  automation[Automation] --> api["REST: /api"]
  agents[Agents] --> mcp["MCP: /mcp"]
  ux --> authLayer[SharedAuthLayer]
  api --> authLayer
  mcp --> authLayer
  authLayer --> authz["Roles and scopes"]
  authz --> service["backend/service.py"]
  service --> audit["Audit log with identity"]
```

All three already end in the same functions in `backend/service.py`. That is the right place to enforce one policy: authenticate at the edge of the process, turn every caller into the same `Principal` (who, which roles or scopes, which surface), and check it before each service call.

### Where both apps were before this work

- Sign-in comes from the Cloudera AI application proxy only. Inside the app every request is trusted the same way.
- Admin pages (Models, Advanced, data source or Google Drive credentials) are open to anyone who can reach the app.
- `/mcp` checks the Host header against loopback, `CDSW_MASTER_IP` and an allow-list, which stops DNS rebinding but is not authentication.
- Model keys, warehouse passwords and OAuth tokens are stored in `data/` with owner-only file permissions, and the API never returns them.
- The audit log records the access path (UI, API or MCP) but not who asked.

## Guidance this draws on

- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/): sessions, access control, and the stored-secrets requirements.
- [OWASP API Security Top 10 (2023)](https://owasp.org/API-Security/): broken object-level and function-level authorisation, resource consumption, SSRF.
- [OAuth 2.1 (draft)](https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/) and [OpenID Connect](https://openid.net/specs/openid-connect-core-1_0.html): authorization code with PKCE for people, client credentials for machines.
- [OAuth 2.0 for Browser-Based Applications](https://datatracker.ietf.org/doc/draft-ietf-oauth-browser-based-apps/): keep tokens on the server and give the browser a cookie (the backend-for-frontend pattern).
- [MCP Authorization specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) (2025-06-18 and 2025-11-25). The MCP server is an OAuth resource server. It publishes [Protected Resource Metadata (RFC 9728)](https://datatracker.ietf.org/doc/html/rfc9728) and answers 401 with `WWW-Authenticate` pointing to it. Clients send a [resource indicator (RFC 8707)](https://datatracker.ietf.org/doc/html/rfc8707), and the server must reject tokens not issued for its own audience. It must never pass a client's token through to another service. The [MCP security best practices](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices) cover confused deputies, session hijacking and token passthrough.
- [NIST SP 800-207](https://csrc.nist.gov/pubs/sp/800/207/final) (zero trust): authenticate and authorise every request, whatever network it comes from.

## Options

### Option 1: Cloudera AI perimeter only

The Cloudera AI application proxy authenticates everyone, and the app trusts it.

- **UX:** CDP single sign-on through the proxy. The app reads the signed-in user from the identity header the proxy forwards (`Remote-User`; check which header your Cloudera AI version sends) and maps CDP groups to roles.
- **REST API and MCP:** callers use Cloudera AI API keys that are allowed to access applications, sent to the application URL.
- **Pros:** almost no new code, and sign-in, MFA and offboarding come from CDP.
- **Cons:**
  - Only works on Cloudera AI.
  - Access is all or nothing: anyone allowed into the application can use every tool.
  - Agents need CDP credentials, which many MCP harnesses cannot obtain, and the key is broader than the app.
  - There are no per-tool scopes.
  - The identity header is only trustworthy while the app listens on loopback behind the proxy.

### Option 2: Platform sign-in for people, app-issued API keys for automation and agents

Like Option 1 for people, plus keys the app itself issues for machines.

- **UX:** the platform header (on Cloudera AI) or OIDC (elsewhere).
- **REST API and MCP:** an admin issues personal or service keys on a new Access page. Each key has:
  - A visible prefix (`dfk_...` or `cfk_...`).
  - A stored SHA-256 hash, never the key itself. The key is shown once.
  - Scopes, an owner, an expiry, a last-used time, and revocation.
  - Clients send it as `Authorization: Bearer <key>`.
- **Pros:**
  - Works with every MCP client today, because a static header is the one thing they all support.
  - Each automation and agent gets its own credential and audit trail.
  - No dependency on an identity provider.
- **Cons:**
  - The app owns key lifecycle, rotation and storage.
  - Machine access has no central revocation or conditional access.
  - Keys are long-lived bearer secrets, so expiry and scoping matter.

### Option 3: Standards-based OIDC and OAuth 2.1

The app becomes an OIDC client for people and an OAuth resource server for automation and agents, against your identity provider.

- **UX:** authorization code flow with PKCE, handled on the server. The browser gets only an HttpOnly, Secure, SameSite session cookie, with CSRF protection.
- **REST API:** OAuth client-credentials access tokens (JWT). They are verified against the provider's JWKS for issuer, audience (the app's URL), expiry and scopes.
- **MCP:** follows the MCP Authorization specification:
  - Serves `/.well-known/oauth-protected-resource`, naming the authorization server and the scopes.
  - Answers 401 with `WWW-Authenticate: Bearer resource_metadata="..."`, and 403 `insufficient_scope` for step-up.
  - Accepts only tokens whose audience is this app.
  - Clients register with Client ID Metadata Documents or dynamic client registration, where the provider supports them.
- **Pros:**
  - Matches current industry guidance and the MCP specification.
  - Central MFA, conditional access and revocation.
  - Short-lived tokens, and real identities for people and agents in the audit log.
  - Agents act for a named user with only the scopes granted.
- **Cons:**
  - Needs an OIDC provider (for example Microsoft Entra ID, Okta, Keycloak or Ping).
  - MCP client support for the OAuth flow varies by harness.
  - On Cloudera AI, either let the app handle sign-in itself or make sure the proxy passes the `Authorization` header through. Either way, confirm it with your platform team.

### Option 4: Gateway-delegated

A gateway in front of the apps (Apache Knox, an API gateway, or oauth2-proxy) does all authentication. It forwards a signed header or JWT that the app verifies.

- **Pros:** one place for policy across many apps, and the apps stay simple.
- **Cons:**
  - More infrastructure to run.
  - It does not fit the Cloudera AI application model, where the platform proxy already sits in front.
  - The app still needs roles and scopes, and gateway support for MCP is uneven.

### Comparison

| | Option 1 | Option 2 | Option 3 | Option 4 |
| --- | --- | --- | --- | --- |
| UX sign-in | CDP SSO | CDP SSO or OIDC | OIDC with PKCE | Gateway |
| REST API | CDP API key | App key, scoped | OAuth client credentials | Gateway token |
| MCP | CDP API key | App key, scoped | MCP OAuth (spec) | Gateway token |
| Per-tool scopes | No | Yes | Yes | Yes, in the app |
| Works off Cloudera AI | No | Yes | Yes | Yes |
| Needs an identity provider | No | No | Yes | Yes |
| Effort | Low | Medium | High | Medium, plus infrastructure |

## Recommendation

Build one pluggable auth layer, shared by both apps and selected with `AUTH_MODE`:

- `platform`: Option 1 for people.
- `apikey`: Option 2 for automation and agents.
- `oidc`: Option 3.

Modes can be combined. A request is accepted if any enabled method authenticates it. Every method produces the same `Principal`, and the same role and scope checks and audit fields apply whichever way the caller came in.

The suggested order:

1. **Now:** `platform` plus `apikey`. This works on Cloudera AI today, separates people from machines, gives each agent its own scoped, revocable key, and puts identity in the audit log.
2. **Next:** `oidc` once an identity provider is chosen. Start with the MCP surface, following the specification (Protected Resource Metadata, audience checks, scopes), because that is where agents act for people. Then move the REST API to client credentials, and keep API keys for clients that cannot do OAuth.

## Baseline controls, whichever option is chosen

**Roles and scopes**

| Role | Can |
| --- | --- |
| `viewer` | Ask questions, see charts or answers, rate them |
| `analyst` | Also explore data, run queries, upload or import documents |
| `admin` | Also change models, credentials, data sources, Advanced settings and access keys |

MCP tools and REST routes declare the scope they need. The scopes are `read`, `query`, `chart`, `ingest`, `judge` and `admin`, and they map onto the roles.

**Every request**

- Check object-level access (OWASP API1): a caller only sees the knowledge bases or data sources they are allowed to see.
- Record the caller in the audit log (user or client id, surface and method), along with what is recorded today.
- Rate-limit per identity, and cap request and tool-input sizes and query time.

**Browser**

- Use HttpOnly, Secure, SameSite cookies, with CSRF tokens for cookie-authenticated writes.
- Set a strict CORS policy (same origin only), a Content Security Policy and standard security headers.

**Secrets**

- Prefer Cloudera AI project or user secrets and environment variables over files in `data/`, because anyone with project access can read the project filesystem.
- Never log secrets or tokens.
- Store API keys only as hashes.

**MCP**

- Keep the Host and Origin checks.
- Bind MCP sessions to the authenticated principal.
- Never forward a client's token to a warehouse, model or other API.
- Treat tool output as untrusted input to the calling agent.

**ChartFlow**

- Connect with a read-only warehouse account. The SQL guard is a second line of defence, not the first.
- As an advanced option, query as the end user, so warehouse row and column policies (Ranger) apply to each person. This can use Impala or Trino impersonation, or a token exchange for the user. A client's token must never be passed straight through.

**DocFlow**

- Add access control per knowledge base.
- Keep the SSRF guard on web import (`DOCFLOW_URL_ALLOW_PRIVATE` off by default).
- Treat retrieved document text as untrusted, because a document can carry a prompt injection.
- Keep Google Drive tokens per user with the read-only scope.

## Decision

The answers that set the design:

1. **Cloudera AI and other platforms.** So the apps do their own sign-in rather than relying on the Cloudera AI proxy, and the proxy header is an optional extra.
2. **No identity provider yet.** So each app has its own users and acts as its own OAuth 2.1 authorization server for MCP. The token checks are written so an external provider can be added later without changing the rest of the app.
3. **Independent.** Each repository carries its own copy of `backend/security/`, identical apart from `config.py` (the app name, the environment prefix and the admin-only routes), with its own `security.db`. Neither app needs the other. Each surface can be used on its own: a user can have MCP access without the web app, and so on.
4. **Roles by surface.** `ux`, `api` and `mcp` say where a user may connect, and `admin` allows the settings pages and user management.
5. **Pass the user through MCP to the backend.** This matters most. The agent's user is carried from the MCP token into every tool call, and on a ChartFlow data source with do-as switched on, into the warehouse.
6. **Separation of duty between users.** Knowledge bases and data sources have an owner and are private or public. Admins see and manage all of them; other users see their own and the public ones, and change only their own. Items from before this existed belong to the first admin and are public.

### What was built

```mermaid
flowchart LR
  agent[AgentHarness] -->|"1. POST /mcp, no token"| mcp401["401 + resource_metadata"]
  agent -->|"2. register, authorize, PKCE"| oauthServer["Built-in OAuth 2.1 server"]
  person[Person] -->|"signs in on the app's page"| oauthServer
  oauthServer -->|"3. access token, audience mcp"| agent
  agent -->|"4. Bearer token"| middleware[SecurityMiddleware]
  middleware -->|"Principal chris-royles"| tools["MCP tools"]
  tools --> service["backend/service.py"]
  service -->|"service account + do-as user"| warehouse["Impala or Trino"]
```

- **Web app:** user name and password (scrypt hashes), an HttpOnly SameSite session cookie, a CSRF token on every change, and lockout after repeated failures.
- **REST API:** bearer tokens for the `api` audience, made on the Access page. They are random and stored as SHA-256 hashes, with an expiry, a last-used time and revocation. Admins can make them for service accounts that have no password.
- **MCP:** bearer tokens for the `mcp` audience. They come either from MCP sign-in (Protected Resource Metadata, dynamic client registration, the authorization code flow with PKCE S256, resource indicators, and rotating refresh tokens) or from a token made on the Access page, for harnesses that can only send a fixed header.
- **Identity in every call:** a middleware turns the token or session into a `Principal`. The tools and the service layer read it, so the same user is recorded in the audit log, owns the chats and answers, and is used for do-as.
- **Do-as (ChartFlow):** per data source. Impala gets `impala.doas.user` on each session, and Trino gets `X-Trino-User`, while the data source's account authenticates. The caller's token is never forwarded, as the MCP specification requires; only the verified user name is passed, and only to a warehouse that has been told to trust the account for delegation.
- **Ownership and sharing:** every knowledge base (DocFlow) and data source (ChartFlow) records its `owner` and a `visibility` of `private` or `public`. New ones are private to the user who made them.

  | | Admin | Owner | Another user |
  | --- | --- | --- | --- |
  | Private item | See, use, change, delete, hand to another user | See, use, change, delete | Nothing: it is reported as not found |
  | Public item | See, use, change, delete, hand to another user | See, use, change, delete | See and use (ask, search, query, chart) |

  The rule is applied at three layers, so one mistake does not expose an item. The store puts it in the SQL of every catalog read and write (`security.visible_sql()` and `security.owned_sql()`), so a row the caller may not see is never returned or changed. The service and the REST API answer 404 for items the caller may not see and 403 for changes they may not make, and MCP tools return the same errors. The UI shows only what the API allows: settings and document or table changes appear only for items the user can change.
- **The app's own credentials stay with admins.** Some sources sign in as the app rather than as anything the user typed: ChartFlow's `CDW_PASSWORD` and `CDW_JWT` fallbacks and Cloudera AI data connections, and DocFlow's Google Drive connection. Only data sources owned by an admin use them, and only admins can import from Google Drive, so a user cannot reach data through the app's identity. A public ChartFlow data source without do-as lets everyone query with its account; the form says so.
- **DocFlow:** the same sign-in, roles, tokens, MCP OAuth and ownership. Qdrant has no per-user identity, so there is no do-as; access is decided per knowledge base by the rules above, before any vector search.

### Identity provider suggestions, for later

Nothing has to be added now. When single sign-on or central offboarding is wanted:

| Option | Fits when | Notes |
| --- | --- | --- |
| Cloudera AI proxy header | People already sign in to CDP | Set `<PREFIX>_TRUSTED_USER_HEADER`. Covers the web app only; agents keep using MCP sign-in or tokens. |
| [Keycloak](https://www.keycloak.org/) | You want to run your own, open source | Supports dynamic client registration, which suits MCP clients. It can federate LDAP or Active Directory. |
| Microsoft Entra ID | The organisation uses Microsoft 365 | Strong for people. MCP clients need a registered app, because Entra does not offer open dynamic registration. |
| Okta, Auth0 or Ping | Already licensed | Dynamic registration is available on some plans. |

Moving to one of these means checking its JWTs in `backend/security/middleware.py` (issuer, audience = this app's `/mcp` or `/api`, expiry, scopes) and pointing the protected-resource metadata at it. The roles, the `Principal`, ownership and do-as stay as they are.

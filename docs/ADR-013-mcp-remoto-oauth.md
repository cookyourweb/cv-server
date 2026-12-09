# ADR-013: Remote MCP server with its own OAuth authorization server

**Status:** Accepted (code done, NOT live: the flag is off and nothing has been deployed) · 9 Dec 2026
**Scope:** `cv-server`, package `mcp_remoto/`, migrations `0008_mcp_oauth` and `0009_trabajos_cv`, `api.py` (lifespan and mount), `Procfile`, `Dockerfile`, `requirements.txt` (`mcp==2.3.0`). Builds on ADR-010 (quota) and does not change its rules.

> **For whoever picks this up (person or AI):** this document fixes WHY the remote MCP
> authenticates the way it does and WHY long CV generations run outside the request. Do not
> replace the opaque tokens with a shared Bearer token "to make it simpler", and do not
> `await` the job's future inside the tool handler: the SDK cancels the handler when the
> client disconnects, and that would cancel the generation. How to switch it on and off:
> `docs/RUNBOOK-mcp-remoto.md`. Working notes of the change: `openspec/changes/mcp-remoto-oauth/`.

---

## Context

`/generar-cv` only accepts the machine key plus an email in the body. That works for n8n but
not for an MCP client (claude.ai, Claude Code, OpenCode), and the machine key must never
leave the server. The owner wanted invited users to generate a tailored CV from those clients
with a Google login, following the MCP authorization spec of 2026-07-28 ("the best option
even if it takes longer", 8 Dec 2026).

Two constraints shape everything:

- **Render free plan.** 512 MB of RAM, the service sleeps (about 50 s to wake), and a CV takes
  1 to 2 minutes. MCP clients drop long calls.
- **The core is synchronous** (`generar_cv_core`, `googleapiclient` is not thread-safe) and
  the quota (ADR-010) must charge once per CV, never twice for a retry.

## Decision

1. **Own OAuth authorization server inside cv-server**, built on the pieces of the `mcp` SDK
   2.3.0 (`OAuthAuthorizationServerProvider`, routes, bearer middleware). Metadata: PRM
   (RFC 9728) and AS metadata. PKCE S256 is mandatory.
2. **Google is only the upstream identity.** The user signs in with Google (code flow with
   PKCE, the panel's client ID plus a client secret), `autenticacion.verificar_token` checks
   the ID token as it already does for the panel, and the existing invited list decides who
   gets in. Not invited: `access_denied`, no code issued. A Google token is never valid on
   `/mcp`.
3. **Opaque tokens, stored only as a SHA-256 hash.** 256 bits, prefixes `cvmcp_at_` and
   `cvmcp_rt_` (so a leak can be spotted). Access 1 h; refresh 30 days that rotates on every
   use, with a family: reusing a rotated refresh revokes the whole family. The authorization
   code is exchanged atomically (a second exchange fails and revokes the family).
   **Audience = the MCP URL** (`MCP_URL_PUBLICA` + `/mcp`); a different `resource` is
   `invalid_target`, and `validate_token_resource=True` rejects tokens of another audience.
4. **Clients: CIMD plus pre-registration; DCR behind a flag, off.** Pre-registered:
   claude.ai, Claude Code, OpenCode (`MCP_CLIENTES`, secrets by reference to an env var, never
   in the database). CIMD (client ID is an https URL with the metadata) is fetched with SSRF
   defences: https and port 443 only, no redirects, every resolved IP must be global, 3 s / 5 s
   timeouts, 64 KB cap, `client_id` must equal the URL. DCR (`MCP_DCR_ACTIVO`) is off and, if
   switched on, only accepts public clients. A consent page of our own (client name, host it
   will return to, `__Host-` cookie, own `state`) always appears, against confused-deputy.
5. **Transport:** stateless Streamable HTTP at `/mcp`, mounted in `api.py` only when
   `MCP_REMOTO_ACTIVO=1` (fail closed: with the flag on but no database, URL, Google secret or
   fingerprint secret, nothing is mounted and the missing NAME is logged). `Origin` present and
   not listed: 403; `Host` not listed: 421; no token or a wrong one: 401 with `WWW-Authenticate`
   pointing at the PRM. By default no browser `Origin` is allowed (claude.ai connects from its
   server, without `Origin`).
6. **Long calls.** `generar_cv` creates a row in `trabajos_cv` and hands the work to an
   executor of ONE thread with a queue of 3 (`ocupado` when full). The tool waits in a hybrid
   way: it polls the state every second up to `MCP_ESPERA_SEGUNDOS` (20 by default), sends
   progress every 5 s and then answers `en_curso` with the job id. It never awaits the future.
   `consultar_cv` (no id: last 5 in 48 h) recovers the result. Idempotency by fingerprint
   `HMAC-SHA256(MCP_HUELLA_SECRETO, user, company, role, description, language)` with
   normalised text: the same request while running is the same job; the same request within
   30 min after success returns the same link without charging. A job stores the id of its
   quota reservation (`al_reservar`, on top of the ADR-010 refund fix); at most one reservation
   per job. A 30 s heartbeat plus a sweep at start (only heartbeats stopped for 3 min) and on
   SIGTERM (this instance only) mark `interrumpido` and give the units back
   (`cuota.cerrar_interrumpida`). Retention: `listo` 7 days, `fallido`/`rechazado`/
   `interrumpido` 24 h, lazy cleanup, no cron. The description is never stored.
7. **Render free plan accepted**, with clear messaging instead of a paid plan or keep-alive:
   the tool description warns about the cold start (about 50 s) and the 1-2 minutes, and says
   to call `consultar_cv` if the answer is `en_curso`.
8. **Option A (owner's decision, 9 Dec):** the MCP only generates for users who exist in
   Notion (`generar_cv_core` gives 404 otherwise; the tool answers `sin_perfil_notion` without
   touching the quota). Supporting Neon-only invitees is another change.
9. **Render starts with uvicorn** (`uvicorn api:app ... --workers 1 --timeout-graceful-shutdown 20`),
   because the MCP needs an ASGI server and gunicorn's `--timeout 120` could kill a generation.
   One worker only: the executor and the rate limits live in memory.
10. **Identity comes only from the token.** `subject` is `usuarios.id`; the mailbox used to
    generate is resolved per call (the user's primary mailbox). An `email` argument is ignored.

### ADR-010 amendment (already applied)

Units are given back when the model answered but the CV or letter was not delivered (DOCX or
Drive failure): the row goes `completada` to `fallida`, keeping its real cost so the EUR cap
still counts it (commit `d4782c3`). It is already written in ADR-010 rule 4, so ADR-010 was
not touched again. The remote MCP relies on it: an interrupted job gives its units back the
same way.

## Alternatives rejected

| Alternative | Why not |
|---|---|
| Personal Bearer token (a long-lived secret pasted into the client) | Not the standard flow claude.ai connectors speak; a leaked token is full access until someone notices; no per-client consent, no rotation, no audience. |
| Google as the authorization server directly | Google does not issue tokens for our resource nor support CIMD/DCR for these clients; the audience would not be ours and the invited-list check would have no place to live. |
| FastMCP Google proxy | Hides the token and consent logic in a proxy we cannot test or constrain; more dependency surface for a one-person project, and it does not give us the invited-list and consent behaviour above. |
| Managed AS (Auth0, Clerk, ...) | A new vendor, cost and another place holding user identities, for two tools and a handful of invitees. |
| MCP Tasks extension, for now | The SDK 2.3.0 does not ship it and clients do not rely on it yet. It can be a later layer on top of `trabajos_cv`. |
| JWT access tokens | Cannot be revoked before they expire; key management adds nothing with one server. |
| `await` the job's future in the handler | The SDK cancels the handler on disconnect, which would cancel the job. |
| Keep-alive or a paid Render plan | Out of scope; the cold start is accepted and announced. |

## Consequences

- **Good:** invited users connect from claude.ai, Claude Code or OpenCode with their Google
  account; the machine key never leaves the server; a client that drops the call can recover the
  CV without paying twice; with the flag off nothing changes in production.
- **Cost:** security-critical code of our own (about 3k lines over 14 PRs). Mitigated by pure,
  unit-tested logic, abuse tests and mutation testing on every security task.
- **Browser MCP clients are not supported.** CORS is not opened on `/mcp` or the OAuth routes;
  claude.ai, Claude Code and OpenCode call from a server or natively.
- **Single instance.** Executor, queue and rate limits (6 `generar_cv` and 60 `consultar_cv`
  per user and hour, `MCP_LIMITE_GENERACIONES_HORA`) are in memory; scaling out needs a rethink.
- **RAM:** about 112 MB with the SDK loaded, of 512 MB.
- **`MCP_HUELLA_SECRETO` must never change** once in use: it changes every fingerprint, so
  running jobs and the 30-minute no-charge window stop matching.
- **Cold start:** about 50 s waking plus 1-2 minutes generating. A client that gives up sooner
  must use `consultar_cv`.
- The SDK prepends `Error executing tool <name>: ` to the text of a `ToolError`; the Spanish
  catalogue text follows intact.

## SDK 2.3.0 gaps and workarounds

| Gap in the SDK | Workaround |
|---|---|
| `/token` ignores `resource` | `endurecer_rutas` layer of the provider validates it (`invalid_target`). |
| AS metadata does not announce `client_id_metadata_document_supported` | Own metadata route that does; a test detects if the SDK changes. |
| `validate_redirect_uri` is exact match only | Subclass of the client model accepting any port on loopback (RFC 8252 7.3) with the same path. |
| No code-reuse detection | Atomic exchange in the store; reuse revokes the family. |
| `/revoke` requires a `client_secret` key even if empty; `RevocationOptions` must be enabled | Enabled when mounting; the test covers it. |
| Raising inside `with motor.begin()` rolls back the family revocation | Raise outside the transaction. |
| Client disconnect cancels the tool handler | Decoupled executor, never awaiting the future. |
| Starlette does not run the lifespan of a mounted app | The `api.py` lifespan enters `session_manager.run()` (once per instance). |
| `ClientAuthenticator` compares the secret in clear | Pre-registered secrets live in env vars; DCR clients are public only. |
| `sse_starlette` logs each chunk at DEBUG (link and job id) | `montar` pins its level to INFO. Do not lower it. |
| No Tasks extension | Out of scope. |

## Threat model (summary)

| Threat | Mitigation |
|---|---|
| Confused deputy | Own consent page per client, `__Host-` cookie bound to the request, own `state` |
| Token theft | Opaque, hash only, 1 h access, rotating refresh with family revocation, bound audience, `/revoke`, never logged |
| Token passthrough | `validate_token_resource=True`; a Google token is never valid |
| SSRF through CIMD | Decision 4 |
| Open redirect | Exact `redirect_uri` (loopback: any port, same path); errors without a valid URI do not redirect |
| Code replay | Atomic exchange, 5 min TTL, family revocation, PKCE S256 |
| IDOR on jobs | `WHERE id AND usuario_id`; someone else's id gives the same "No encuentro ese trabajo." |
| DNS rebinding | `Host` and `Origin` allow-lists |
| Cost abuse | ADR-010 quota, per-user rate limit, queue of 3, idempotent fingerprint |
| Log leaks | `uvicorn.access` filter drops the query string; no ids, tokens or offers in logs (tested) |

## How to turn it off

Set `MCP_REMOTO_ACTIVO=0` (or remove it) and redeploy: `/mcp` and the OAuth routes disappear
and the rest stays as it is. To cut access at once, `DELETE FROM mcp_tokens` revokes every
token. Migrations 0008 and 0009 are additive and have a `downgrade`. The Render Start Command
can go back to `gunicorn server:app --bind 0.0.0.0:$PORT --timeout 120`. Full steps in the
runbook.

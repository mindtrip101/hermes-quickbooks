# Intuit OAuth 2.0 flow

This connector uses Intuit’s **authorization-code** OAuth 2.0 flow for the QuickBooks Online Accounting API. Hermes never sees Intuit passwords, Client Secrets, access tokens, or refresh tokens.

Official Intuit references:

- [OAuth 2.0](https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/oauth-2.0)
- [Accounting API](https://developer.intuit.com/app/developer/qbo/docs/learn/explore-the-quickbooks-online-api)

Humans complete setup. Do not paste secrets into chat, tickets, git, or Hermes prompts.

## What this flow authorizes

| Item | Value |
| --- | --- |
| Grant | Authorization code, then refresh token |
| Authorize URL | `https://appcenter.intuit.com/connect/oauth2` |
| Token URL | `https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer` |
| Scope | `com.intuit.quickbooks.accounting` only |
| Sandbox API | `https://sandbox-quickbooks.api.intuit.com` |
| Production API | `https://quickbooks.api.intuit.com` |
| Default redirect | `http://localhost:14112/oauth/callback` |

Do not add Payments, Payroll, or OpenID scopes unless you are building a different product. This connector requests Accounting access only.

## 1. Create the Intuit app

1. Sign in at [https://developer.intuit.com](https://developer.intuit.com).
2. Create an app for **QuickBooks Online and Payments**.
3. Enable **Com.intuit.quickbooks.accounting**.
4. Keep Development keys and Production keys separate.

| Key set | Companies it can open |
| --- | --- |
| Development | Intuit sandbox sample companies |
| Production | Live QuickBooks Online companies |

Development keys cannot read a live company. Production keys cannot be used against sandbox samples.

## 2. Register the redirect URI

The redirect URI on the Intuit app must match `QBO_REDIRECT_URI` exactly.

Development / sandbox:

```text
http://localhost:14112/oauth/callback
```

Rules:

- Use the hostname `localhost`, not `127.0.0.1`.
- Do not add a trailing slash.
- Development may use HTTP on `localhost`. Production redirect URIs must be HTTPS hostnames.

A supported Production option is Intuit’s OAuth 2.0 Playground redirect:

```text
https://developer.intuit.com/v2/OAuth2Playground/RedirectUrl
```

After Playground consent, import `code` / tokens with the operator CLI. See [README](../README.md).

## 3. Store Client ID and Client Secret as files

Create mode-`600` files under `QBO_SECRETS_DIR` (default `./secrets`). Values stay in those files.

| File | Contents |
| --- | --- |
| `sandbox_client_id` | Development Client ID |
| `sandbox_client_secret` | Development Client Secret |
| `production_client_id` | Production Client ID |
| `production_client_secret` | Production Client Secret |
| `adapter_token` | Hermes → connector shared secret |
| `operator_token` | CLI / OAuth start / approve / execute secret |

Placeholder layout only (do not commit real values):

```sh
mkdir -p secrets data
chmod 700 secrets data
install -m 600 /dev/stdin secrets/sandbox_client_id      # paste Development Client ID, then Ctrl-D
install -m 600 /dev/stdin secrets/sandbox_client_secret  # paste Development Client Secret, then Ctrl-D
openssl rand -hex 32 | install -m 600 /dev/stdin secrets/adapter_token
openssl rand -hex 32 | install -m 600 /dev/stdin secrets/operator_token
```

`config/tenants.yaml` holds display names and environment (`sandbox` or `production`). It must not contain secrets.

## 4. Authorization-code sequence

```text
Operator                Connector                 Browser                  Intuit
   |                        |                        |                       |
   | qbo auth-url           |                        |                       |
   |----------------------->|                        |                       |
   | authorize_url + state  |                        |                       |
   |<-----------------------|                        |                       |
   | open URL               |                        |                       |
   |----------------------------------------------->|                       |
   |                        |                        | consent + company pick|
   |                        |                        |---------------------->|
   |                        |  GET /oauth/callback?code&state&realmId        |
   |                        |<-----------------------|<----------------------|
   |                        | POST token URL (authorization_code)            |
   |                        |----------------------------------------------->|
   |                        | access_token + refresh_token                   |
   |                        |<-----------------------------------------------|
   |                        | write data/tenants/<id>/tokens.json mode 600   |
```

Steps:

1. Start the connector (`docker compose up -d --build` or the Python service).
2. Request an authorize URL with the operator token:

```sh
export QBO_SECRETS_DIR="$PWD/secrets"
python3 src/hermes_qbo/cli.py auth-url --tenant company_a
```

3. Open `authorize_url` in **your** browser. Sign in at Intuit if asked. Pick the sandbox sample company or the live company that belongs to that tenant.
4. Intuit redirects to `QBO_REDIRECT_URI` with `code`, `state`, and `realmId`.
5. The connector checks `state` (single use, 10 minute TTL), exchanges the code at the token URL with HTTP Basic Client ID/Secret, and stores the token set.

Never send an Intuit password to Hermes or to this connector. If a tool returns `reauthorization_required`, rerun `qbo auth-url` in a browser.

One Intuit login can own several companies. Authorize once per company / tenant. The same `realmId` cannot be attached to two tenants.

## 5. Token storage and rotation

Tokens are written to:

```text
$QBO_DATA_DIR/tenants/<tenant_id>/tokens.json
```

Default data dir is `/data` in Docker and `./data` on a developer machine. The file mode is `600`. The directory is gitignored.

Stored fields include `access_token`, `refresh_token`, expiry timestamps, `realm_id`, `environment`, and optional `company_name`. Health checks and tool envelopes return public status only (`oauth: valid|expired|missing`). They never return token values.

Lifetimes (Intuit defaults):

| Token | Typical lifetime | Connector behavior |
| --- | --- | --- |
| Access token | about 60 minutes | Refreshed automatically when fewer than 120 seconds remain, or after an API `401` |
| Refresh token | about 100 days | **Rotates** on each successful refresh; the new refresh token replaces the old one on disk |

If refresh fails, tools return `reauthorization_required` instead of retrying forever. Run `qbo auth-url` again.

`ensure_access` path:

1. Load `tokens.json` for the tenant.
2. If the access token is still valid, use it.
3. Otherwise POST `grant_type=refresh_token` to the token URL.
4. Persist the rotated access and refresh tokens.
5. If Intuit rejects the refresh token, raise `reauthorization_required`.

## 6. Safe sandbox / dry-run testing

Use this path before any live company:

1. Put **Development** keys in `sandbox_client_id` and `sandbox_client_secret`.
2. Keep `QUICKBOOKS_ENV=sandbox` and `QBO_ALLOW_PRODUCTION_WRITES=false`.
3. Point the tenant `environment` at `sandbox` in `config/tenants.yaml`.
4. Complete browser OAuth against a **sandbox sample company**.
5. Confirm `python3 src/hermes_qbo/cli.py health` shows `oauth: valid` and a company name, with no tokens in the JSON.
6. Exercise read tools (`qbo_get_company_info`, `qbo_search_customers`, reports).
7. Stage a draft (`qbo_create_invoice_draft`). Confirm `posted_to_quickbooks` is false until an operator runs approve **and** execute.

Production posting stays held unless `QBO_ALLOW_PRODUCTION_WRITES=true` **and** an operator executes. Default is held.

### Offline tests (no Intuit account)

The pytest suite never uses real Client IDs, secrets, realm IDs, or live HTTP. `tests/conftest.py` installs `httpx.MockTransport` and blocks `httpx.HTTPTransport`. Placeholder values such as `cid`, `csecret`, `realm-1`, and `access-aaa` exist only inside the temporary test directory.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
ruff check src tests mcp
pytest
```

GitHub Actions runs the same lint and pytest commands on every pull request. CI does not load `.env` files or Intuit credentials.

## 7. What not to do

- Do not commit `secrets/*`, `tokens.json`, `.env`, or `data/`.
- Do not put Client Secrets or tokens in README examples, issues, or agent prompts.
- Do not ask a user to type an Intuit password into Hermes.
- Do not point Development keys at a live company, or Production keys at a sandbox sample.
- Do not enable production writes for a dry run.

If OAuth fails, check redirect URI exact match, key set (Development vs Production), and that the browser picked the intended company. Then restart `qbo auth-url`.

# Security and privacy

- **Transport**: All requests use HTTPS to `https://api.napper.app` via Home Assistant's shared `aiohttp.ClientSession`.
- **Token lifecycle**: Refresh tokens are rotated under an `asyncio.Lock` and persisted into the Home Assistant config entry before the refreshed ID token is used. Permanent refresh errors raise `ConfigEntryAuthFailed` to trigger Home Assistant's reauth flow.
- **Redaction**: `diagnostics.py` strips tokens, emails, user IDs, device IDs, baby names, baby IDs, and log comments. Debug logs never print bearer headers, OTP codes, or raw payloads.
- **Static analysis**: CI runs Gitleaks secret scanning, Bandit, Ruff, CodeQL (`python` and `actions`), and SonarCloud quality gates.

See [SECURITY.md](../../SECURITY.md) for vulnerability reporting.

# Contributor guidance

- Keep the integration self-contained in `custom_components/napper` with no external daemon requirements.
- Keep `custom_components/napper/api/` and `custom_components/napper/state.py` free of Home Assistant imports where practical so API and state-machine logic stay independently testable.
- Never log email addresses, ID tokens, refresh tokens, baby IDs/names, comments, or raw API response bodies. Redact all credentials and family PII in `diagnostics.py` and logs.
- Always use Home Assistant's shared `aiohttp.ClientSession` (`async_get_clientsession`), serialize token refreshes with an `asyncio.Lock`, and persist rotated `id_token`/`refresh_token` pairs before relying on them.
- Always URL-encode `comment` on write (`urllib.parse.quote(comment, safe="")`) and decode on read (`urllib.parse.unquote`), enforce the `BED_TIME` post-midnight rule (`startMinutesAfterMidnight`), ignore `skipped: true` logs for state derivation, and sort events by event `start` (not `createdAt`).
- Respect `baby.isOwner` for owner-only endpoints (such as caregiver passes) so shared caregiver accounts never fail updates.
- Keep public code, comments, and documentation in English; provide UI translations in `strings.json`, `translations/en.json`, and `translations/pt-BR.json`.
- Run `pytest`, `ruff check .`, `ruff format --check .`, and `bandit -r custom_components/napper` before finishing any change.

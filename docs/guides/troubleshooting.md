# Troubleshooting

## Authentication expired or OTP rejected

- Request a fresh OTP via Home Assistant's **Reauthenticate** prompt.
- If Napper returns HTTP `429`, wait for the cooldown period before requesting another OTP.

## Schedule times look off

- Make sure Home Assistant's configured time zone matches the timezone used on your mobile device in the Napper app.
- Schedule predictions come from `GET /today/{babyId}/{now}` and update immediately after sleep logs are written through `napper.*` actions.

## Shared caregiver accounts

- Shared caregiver accounts (`isOwner: false`) can read and log all baby-care events normally. Owner-only endpoints (such as caregiver pass management) are intentionally not called.

## Gathering diagnostics safely

Use Home Assistant's **Download diagnostics** button on the Napper config entry. Diagnostics automatically redact tokens, emails, user IDs, device IDs, baby names, and free-text comments. Always review the output before sharing it publicly.

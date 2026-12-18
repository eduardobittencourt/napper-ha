# Security policy

Report credential exposure or authentication vulnerabilities through
[GitHub private vulnerability reporting](https://github.com/eduardobittencourt/napper-ha/security/advisories/new).
Do not open a public issue with tokens, OTP codes, account emails, exploit details,
or family data. Describe the affected version, impact, and reproduction using
synthetic data.

Security fixes target the latest published integration release. Development
snapshots have no separate maintenance guarantee. This volunteer project does
not promise a response deadline.

## Credentials and session handling

- Email OTP codes are transient login inputs and are never persisted.
- Home Assistant stores the authenticated ID token, refresh token, and generated
  device UUID in its config entry. Treat Home Assistant backups and `.storage`
  as sensitive data.
- Rotated token pairs are persisted immediately during refresh under an async
  lock before retrying authenticated requests.
- Raw API responses, bearer tokens, refresh tokens, account emails, user IDs,
  baby IDs, baby names, and free-text log comments must never appear in logs or
  diagnostics. Diagnostics expose only redacted metadata and operational counts.

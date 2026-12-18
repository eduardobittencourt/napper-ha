# Configuration

## Initial setup (Email + OTP)

1. Navigate to **Settings -> Devices & services -> Add integration -> Napper**.
2. Enter your Napper account email address. Napper sends a one-time login code to your inbox.
3. Enter the OTP code in the second step.
4. Home Assistant discovers every baby accessible to the account (both owned and shared caregiver profiles) and creates one device per baby.

## Reauthentication

Napper rotates refresh tokens periodically. The integration persists rotated tokens automatically, and triggers Home Assistant's built-in **Reauthenticate** flow if a session is revoked or expired.

## Options

Open **Configure** on the Napper config entry to adjust:

- **Fast polling interval** (default: `60` seconds; range: `30`–`3600` seconds). Secondary endpoints (growth measurements, sleep patterns, schedule alternatives, routines, sleep cues, and nap transitions) refresh on a slower 15-minute cadence and automatically refresh on demand after write actions.

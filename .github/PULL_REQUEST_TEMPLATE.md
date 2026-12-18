## Change

Describe the problem and the resulting behavior. Link the relevant issue, if any.

## Validation

List checks performed and their results. For live Napper or Home Assistant tests,
describe only the observed behavior without exposing account data or baby identifiers.

- [ ] No tokens, OTP codes, account emails, baby identifiers, or private API payloads are included.
- [ ] Documentation and translations (`strings.json`, `en.json`, `pt-BR.json`) reflect the change, where applicable.
- [ ] Local tests (`pytest --cov-fail-under=90`), lint (`ruff`), security (`bandit`), and repository checks (`scripts/check_repository.py`) pass.

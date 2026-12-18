# Testing

All tests are offline and use 100% synthetic, sanitized fixtures.

## Local commands

```bash
pytest --cov-fail-under=90
node --test tests/test_release_gate.cjs
python scripts/check_repository.py
ruff check .
ruff format --check .
bandit -r custom_components/napper
```

## Coverage policy

Branch coverage is enabled in `pyproject.toml`. CI enforces `--cov-fail-under=90` and uploads both Python (`coverage.xml`) and JavaScript (`coverage-js.lcov`) coverage reports to SonarCloud.

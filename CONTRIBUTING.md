# Contributing

Contributions are welcome. Keep public code, commit messages, and technical
documentation in English. Issues and discussions in English or Portuguese are
both welcome.

## Development setup

1. Create a Python 3.14 virtual environment and install test/lint tools.
2. Run the local verification checks before opening a pull request:

```bash
ruff check .
ruff format --check .
bandit -r custom_components/napper
python scripts/check_repository.py
node --test tests/test_release_gate.cjs
pytest --cov-fail-under=90
```

## Privacy and synthetic fixtures

- Never commit real Napper tokens, account emails, baby IDs, baby names,
  birthdays, or captured private API responses.
- All unit and integration tests must use synthetic, sanitized fixtures and run
  offline without hitting `api.napper.app`.

## Pull requests and quality gates

- Target `main` via pull request. Repository settings and workflows enforce
  required checks (`CI`, `HACS`, `Hassfest`, `CodeQL`, `SonarQube scan`, and
  `CodeRabbit`); do not bypass checks or weaken assertions to make CI pass.
- Follow [AGENTS.md](AGENTS.md), [CI and analysis](docs/development/ci.md), and
  [release preparation](docs/development/releasing.md).

By participating, follow the [Code of Conduct](CODE_OF_CONDUCT.md). Contribute
only work you are authorized to publish under the project's [license](LICENSE).

# Contributing

This document describes how changes are proposed, reviewed and released.

## Workflow

1. **Open an issue** for each planned change, using the *Task* or *Bug report*
   template. The issue holds the technical detail: affected files, message
   contracts, test cases and acceptance criteria.
2. **Create a branch from `main`**, one per issue:

   | Prefix | Use |
   |---|---|
   | `feat/` | New behaviour |
   | `fix/` | Bug fix |
   | `refactor/` | Internal change with no behaviour change |
   | `docs/` | Documentation only |
   | `test/` | Tests only |
   | `chore/` | Tooling, dependencies, CI, build |

   Example: `fix/mqtt-resubscribe`.
3. **Open a pull request** with the template filled in, and link the issue
   with `Closes #N`. Keep pull requests reviewable in one sitting (as a guide,
   under 400 changed lines).
4. **Merge with squash** once CI is green. The squash commit title follows
   Conventional Commits.

`main` is protected: every change goes through a pull request.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(optional scope): <short summary in the imperative>
```

Types: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`.
A breaking change adds `!` after the type (`feat!: …`) and explains it in the body.

## Tests

- **New or changed behaviour is test-driven.** The branch shows it: first a
  `test: …` commit with a failing test that describes the behaviour, then the
  `feat: …` or `fix: …` commit that makes it pass. Refactor afterwards with
  the tests green.
- **Before refactoring untested code, characterize it.** Write tests that pin
  down what the code does today, including known limitations, and keep them
  green through the refactor. When a later change fixes a limitation, its
  characterization test is updated in the same pull request, on purpose.
- Tests for the shared package live in `common/tests/`; tests for the
  services live in `tests/`, which loads each service with
  `load_service_module` (see `tests/conftest.py`).

## Architecture decisions

Any change that affects the architecture (a new component, a protocol, a
storage choice, a message contract) needs an
[Architecture Decision Record](docs/adr/README.md) in the same pull request.
A change that contradicts an accepted ADR adds a new ADR that supersedes it;
existing ADRs are never rewritten.

## Versioning and releases

The project follows [Semantic Versioning](https://semver.org/).

- `0.x` versions are pre-stable: MQTT messages and the API may change incompatibly between minor versions.
- `v0.1.0` is the version delivered for the course.
- Each completed roadmap phase is released as the next minor version (`v0.2.0`, `v0.3.0`, …).
- `v1.0.0` marks the first stable release. From then on, incompatible changes bump the major version.

A phase is complete when CI is green, `docker compose up` starts cleanly and
the reference scenario runs. Every release updates [`CHANGELOG.md`](CHANGELOG.md).

## Development setup

```bash
make install    # uv sync --all-packages && uv run pre-commit install
```

Every commit then runs the same checks as CI:

| Check | Command |
|---|---|
| Lint (ruff) | `uv run ruff check .` |
| Format (ruff) | `uv run ruff format .` |
| Types (mypy) | `scripts/typecheck.sh` |
| Lockfile in sync | `uv lock --check` |

Tests are not a pre-commit hook, to keep commits fast; run them with
`uv run pytest`.

## Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every pull
request and on every push to `main`:

| Job | What it checks |
|---|---|
| Lint, types and tests | `uv lock --check`, ruff (lint and format) and mypy on the whole repository, and `pytest` |
| Docker images build | `docker compose build` for every service |

Both jobs must pass before a pull request can be merged. Actions are pinned
to a commit SHA, with the version in a comment. Run the same checks locally
with `make check`.

[`.github/workflows/images.yml`](.github/workflows/images.yml) builds every
service image for `linux/amd64` and `linux/arm64`. On pull requests that
touch the build it only builds; on `main` it publishes `:edge` and
`:sha-<commit>`, and on a version tag `:X.Y.Z`, `:X.Y` and `:latest`, to
`ghcr.io/carlarubesp/autonomous-greenhouse-<service>`.

To run every hook on the whole repository: `uv run pre-commit run --all-files`.

## Running the project

```bash
docker compose up --build
```

See the [README](README.md) for local (non-Docker) instructions.

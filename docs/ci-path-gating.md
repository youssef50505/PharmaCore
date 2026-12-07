# Which jobs a CI run has to cover

Every pull request used to spend the same full matrix: the backend suites, the Postgres suite, the compose smoke test,
the desktop build. A one-line change under `docs/` took the same runners as a change to the sale path, and with a
dozen pull requests open the queue, not the code, decided when anything landed.

`ci.yml` now asks one question before any job takes a runner: does this diff have anything under `backend/`,
`frontend/`, `desktop/`, or a docker file to cover? The `changes` job answers it, and each heavy job asks for the flag
it cares about.

## What runs when

| Changed paths | backend (py3.12 + py3.13), Postgres suite, migration drill | frontend, frontend-tests, e2e | desktop, desktop-resilience | compose-smoke |
| --- | --- | --- | --- | --- |
| `backend/` | runs | skipped | skipped | runs |
| `frontend/` | skipped | runs | skipped | skipped |
| `desktop/` | runs | skipped | runs | runs |
| `deploy/`, `docker/`, a docker file | runs | skipped | runs | runs |
| `docs/`, `*.md` only | skipped | skipped | skipped | skipped |
| anything else, or a `.github/` workflow change | runs | runs | runs | runs |

## It fails open

A path that is not positively known to be unable to affect a build sets `run_all`, and every job runs. Only `docs/`,
`*.md`, `LICENSE`, `.gitignore` and `CODEOWNERS` are treated as irrelevant. A new top-level directory, a root
`pyproject.toml`, a workflow file: all of them run everything.

A push to `main` and the nightly run always answer `run_all`. "main is green" has to mean the whole matrix ran on that
commit.

## Where the rule lives

`backend/scripts/ci_changed_paths.py` holds the classification. `classify` is a pure function of the path list, so the
tests drive it directly rather than through git, and a change to the rule comes with a test that says which paths move
which flag.

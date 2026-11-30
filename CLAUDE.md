# Claude-specific instructions for working on the website-related code

## Read AGENTS.md

This file is Claude-specific instructions. All agents should follow AGENTS.md

## After every task

A task ends whenever the user indicates they will be reviewing the work, whether in the
initial request or in a follow-up. Until then, iterate freely. Once they have indicated
it, run every check below before handing the work over, and do not hand it over until
all of them pass. Fix what a check finds at its cause: never by disabling a rule
globally or per file, and never by hiding a type error. A single unavoidable case gets a
targeted `# noqa: CODE` on that line and a mention in the reply.

1. **Format code.** `uv run ruff format .`
1. **Lint.** `uv run ruff check --fix .` must end with "All checks passed!".
1. **Format docstrings.** `uv run docformatter -i src docs tests`, then
   `uv run ruff format --check .` and `uv run docformatter --check src docs tests` must
   both pass, so that neither formatter undoes the other.
1. **Type-check.** `uv run mypy` must report no issues, across `src`, `tests` and `docs`.
1. **Test.** `uv run pytest --doctest-modules src tests` must pass. Anything checked by
   hand during the task, in a sandbox or otherwise, becomes a test in `tests/` under the
   folder of the package it exercises.
1. **Build the docs.** `uv run sphinx-build -W docs site/tools` must succeed with no
   warnings; every cross-reference has to resolve.
1. **Link docstrings.** `uv run docstring-links src` must report "0 link(s) possible".
   If it reports more, run it with `--write`, then repeat steps 1 to 6.
1. **Review docstrings.** Every docstring added or changed in the task is reviewed out of
   context: `uv run docstring-review bundle <paths>` writes the review file, a fresh
   agent with no other context judges it, and `uv run docstring-review apply` writes the
   accepted rewrites back. Do at most two rounds, with a new reviewer each round, and
   name in the reply any docstring still being rewritten after the second.
1. **Dry-run before real runs.** Any command that changes a remote or the working tree
   (`safe-static-sync provision`, `sync`, `resolve`, `merge`, `scrub`) is run with
   `--dry-run` first, with its output saved under `tmp/`, and is run for real only when
   asked.
1. **Check the page source.** `npm run check` must pass; `npm run fix` applies the
   formatting and the safe lint fixes. Biome reads only `site/index.html`
   (`biome.json`), so generated output under `site/tools` is never touched.
1. **Look at page changes.** A change to `site/index.html` is screenshotted in headless
   Chrome at wide, medium and narrow widths, and the screenshots are read before the
   change is reported.

# brunobeltran.com

The static site lives in `site/`.

## safe-static-sync

`site/images/` and `site/files/` are an append-only static file store: use
them as normal folders on any computer, then run the sync to publish. Every
version of every file is kept forever, locally and on the website, and
tracked in one small text log, `site/.history.jsonl`.

The full design is the package docstring: `src/safe_static_sync/__init__.py`.

    uv sync
    uv run python -c "import safe_static_sync; help(safe_static_sync)"

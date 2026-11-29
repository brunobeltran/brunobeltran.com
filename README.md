# brunobeltran.com

The static site lives in `site/`.

## safe-static-sync

`site/images/` and `site/files/` are an append-only static file store: use
them as normal folders on any computer, then run the sync to publish. Every
version of every file is kept forever, locally and on the website, and
tracked in one small text log, `site/.history.jsonl`.

The full design is the package docstring: `src/safe_static_sync/__init__.py`.

To read it as a web page, with its diagrams rendered:

    uv run sphinx-build docs tmp/docs/html
    xdg-open tmp/docs/html/safe-static-sync.html

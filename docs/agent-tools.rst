###########
agent-tools
###########

.. automodule:: agent_tools
   :members:

.. automodule:: agent_tools.docstring_review
   :members:

Markdown review
===============

Open a browser preview of a local Markdown file::

    uv run markdown-review safe-static-sync-review.md

Select text in Preview and choose **Comment on selection**. If the rendered
selection is ambiguous, select the same range in Source. Threads remain in a
panel beside the document. Use **Reload** to see new replies or a changed file.
The server listens on loopback and stops with Ctrl+C.

An agent can read the threads and reply by message ID::

    uv run markdown-review safe-static-sync-review.md --list
    uv run markdown-review safe-static-sync-review.md --reply ID --author Claude --message 'Proposed fix'

Commit the ``<document>.md.comments/`` directory to share the review through
Git. Each JSON file is one immutable comment or reply. Replies name their
parent and thread IDs, so independent replies normally merge as new files.
Keep the Markdown and its comments directory together when renaming it.

A thread records the SHA-256 of the original Markdown bytes, a half-open
UTF-8 byte range, the exact quoted source, and its surrounding context. On
reload, the tool can relocate a quote with matching context. An uncertain
match stays visible in the sidebar without a highlight. The proof of concept
reviews one file at a time and renders Markdown text, tables, and code.
Embedded HTML, diagrams, and linked files are outside its preview scope.


"""
Sphinx configuration for the brunobeltran.com documentation site.

Build with ``uv run sphinx-build docs tmp/docs/html``.
"""

project = "brunobeltran.com"
extensions = ["sphinx.ext.autodoc", "sphinxcontrib.mermaid"]
html_theme = "furo"

# The extension's default squeezes every diagram into a 500px-tall box.
mermaid_height = "auto"

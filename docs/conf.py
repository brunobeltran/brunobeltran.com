"""
Sphinx configuration for the brunobeltran.com documentation site.

Build with ``uv run sphinx-build -W docs site/tools``, which puts the pages where the
website serves them, at ``/tools``.
"""

project = "brunobeltran.com"
extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.intersphinx",
    "sphinx.ext.napoleon",
    "sphinxcontrib.mermaid",
]
html_theme = "furo"

# Every cross-reference must resolve, here or in one of the inventories below.
nitpicky = True

autodoc_member_order = "bysource"
autodoc_typehints = "description"

# Names that appear in rendered signatures and have no page anywhere: the
# generated type stubs for boto3's clients, which exist only for the type
# checker, and the pieces of the ``Field(discriminator=...)`` call that
# ``RemoteSettings`` is defined with.
nitpick_ignore = [
    ("py:class", "S3Client"),
    ("py:class", "DynamoDBClient"),
    ("py:class", "FieldInfo"),
    ("py:class", "NoneType"),
]

# ``model_config`` is pydantic's own attribute and carries pydantic's docstring.
autodoc_default_options = {"exclude-members": "model_config"}

# Where a reference to something outside this repository links to.
intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "pydantic": ("https://docs.pydantic.dev/latest", None),
    "boto3": ("https://boto3.amazonaws.com/v1/documentation/api/latest", None),
    "botocore": ("https://botocore.amazonaws.com/v1/documentation/api/latest", None),
    "pytest": ("https://docs.pytest.org/en/stable", None),
}

# The extension's default squeezes every diagram into a 500px-tall box.
mermaid_height = "auto"

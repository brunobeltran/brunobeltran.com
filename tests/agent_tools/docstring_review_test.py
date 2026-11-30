from pathlib import Path

import pytest

from agent_tools.docstring_review import bundle, python_files

DOCUMENTED = '''"""
A module.
"""


def answer() -> int:
    """
    Give the answer.
    """
    return 42
'''


@pytest.fixture
def package(tmp_path: Path) -> Path:
    (tmp_path / "nested").mkdir()
    (tmp_path / "top.py").write_text(DOCUMENTED)
    (tmp_path / "nested" / "inner.py").write_text(DOCUMENTED)
    (tmp_path / "notes.txt").write_text("not Python")
    return tmp_path


def test_a_folder_stands_for_every_python_file_beneath_it(package: Path) -> None:
    assert python_files([package]) == [
        package / "nested" / "inner.py",
        package / "top.py",
    ]


def test_a_file_stands_for_itself(package: Path) -> None:
    assert python_files([package / "top.py"]) == [package / "top.py"]


def test_files_and_folders_mix(package: Path) -> None:
    assert python_files([package / "top.py", package / "nested"]) == [
        package / "nested" / "inner.py",
        package / "top.py",
    ]


def test_a_path_that_does_not_exist_is_an_error(package: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"absent\.py"):
        python_files([package / "absent.py"])


def test_bundling_one_file_gives_only_its_docstrings(package: Path) -> None:
    file = package / "top.py"
    bundled = bundle([file])
    assert f"## {file}\n" in bundled
    assert f"## {file}::answer\n" in bundled
    assert "inner.py" not in bundled

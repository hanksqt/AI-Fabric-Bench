"""afb.agent and afb.sampler run inside bare containers: standard library only (spec 4.2)."""

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).parents[2] / "src"
SAMPLER_PYTHON = (3, 10)


def module_file(name):
    base = SRC / Path(*name.split("."))
    return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")


def imports(path):
    """(top level or afb.* module names) imported anywhere in a file."""
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path}: relative import"
            yield node.module
            for alias in node.names:
                if module_file(f"{node.module}.{alias.name}").exists():
                    yield f"{node.module}.{alias.name}"


def closure(package):
    """Every afb file the modules of a package pull in, and every other module they import."""
    todo, files, outside = sorted((SRC / "afb" / package).glob("*.py")), set(), set()
    while todo:
        path = todo.pop()
        if path in files:
            continue
        files.add(path)
        for name in imports(path):
            if name.split(".")[0] == "afb":
                parts = name.split(".")
                todo += [module_file(".".join(parts[: i + 1])) for i in range(len(parts))]
            else:
                outside.add(name.split(".")[0])
    return files, outside


@pytest.mark.parametrize("package", ["agent", "sampler"])
def test_only_the_standard_library_is_imported(package):
    if not (SRC / "afb" / package).exists():
        pytest.skip(f"afb.{package} is built in a later phase")
    files, outside = closure(package)
    assert files
    assert outside <= sys.stdlib_module_names, sorted(outside - sys.stdlib_module_names)


def test_the_sampler_parses_as_python_3_10():
    if not (SRC / "afb/sampler").exists():
        pytest.skip("afb.sampler is built in a later phase")
    for path in closure("sampler")[0]:
        ast.parse(path.read_text(), feature_version=SAMPLER_PYTHON)


def test_the_rule_would_catch_an_outside_import():
    assert "netsniff" in closure("pcap")[1] - sys.stdlib_module_names

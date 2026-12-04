"""The generic boefje image contains only what images/generic.Dockerfile copies into it.

The unit tests import the plugins from the full source tree, so a boefje that imports a
module the image lacks passes every test and still fails each task in production with
"No runnable module found".
"""

import ast
import re
from fnmatch import fnmatch
from pathlib import Path

BUILD_CONTEXT = Path(__file__).parent.parent
DOCKERFILE = BUILD_CONTEXT / "images" / "generic.Dockerfile"


def _copies() -> list[tuple[Path, Path]]:
    """The (source, destination) of every COPY, both relative to the build context."""
    copies = re.findall(r"^COPY (?:--\S+ )*(\S+) (\S+)$", DOCKERFILE.read_text(), re.MULTILINE)
    return [(Path(source), Path(destination)) for source, destination in copies]


def _ignored_names() -> list[str]:
    dockerignore = DOCKERFILE.with_name(DOCKERFILE.name + ".dockerignore").read_text()
    return [line.rsplit("/", 1)[-1] for line in dockerignore.splitlines() if line.strip()]


def _files_in_image() -> dict[Path, Path]:
    """Every file of the image that comes from this repository, by its path in the image."""
    ignored = _ignored_names()
    files = {}
    for source, destination in _copies():
        root = BUILD_CONTEXT / source
        for path in [root] if root.is_file() else sorted(root.rglob("*")):
            if path.is_file() and not any(fnmatch(part, name) for part in path.parts for name in ignored):
                files[destination / path.relative_to(root)] = path
    return files


def _module_file(module: str) -> Path | None:
    """The file of a module of this repository, relative to the build context."""
    for candidate in (Path(*module.split(".")).with_suffix(".py"), Path(*module.split(".")) / "__init__.py"):
        if (BUILD_CONTEXT / candidate).is_file():
            return candidate
    return None


def _first_party_imports(source: Path) -> set[Path]:
    modules = set()
    for node in ast.walk(ast.parse(source.read_text())):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
            # `from package import name` imports a submodule if `name` is one.
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return {module_file for module in modules if (module_file := _module_file(module))}


def test_generic_image_contains_every_module_its_boefjes_import():
    files = _files_in_image()
    assert files, f"No COPY instructions found in {DOCKERFILE}"

    missing = {
        f"{image_path} imports {imported}, which the image does not contain"
        for image_path, source in files.items()
        if source.suffix == ".py"
        for imported in _first_party_imports(source)
        if imported not in files
    }

    assert not missing, "\n".join(sorted(missing))

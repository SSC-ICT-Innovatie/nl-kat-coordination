"""A shared boefje image contains only what its Dockerfile in images/ copies into it.

The unit tests import the plugins from the full source tree, so a boefje that imports a
module the image lacks passes every test and still fails each task in production with
"No runnable module found". A boefje whose `oci_image` names an image that does not
contain it is worse: the worker falls back to another boefje of that image and runs that.
"""

import ast
import json
import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

BUILD_CONTEXT = Path(__file__).parent.parent
PLUGINS = BUILD_CONTEXT / "boefjes" / "plugins"
DOCKERFILES = [BUILD_CONTEXT / "images" / "generic.Dockerfile", BUILD_CONTEXT / "images" / "ssh.Dockerfile"]

shared_images = pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda dockerfile: dockerfile.name)


def _copies(dockerfile: Path) -> list[tuple[Path, Path]]:
    """The (source, destination) of every COPY, both relative to the build context."""
    copies = re.findall(r"^COPY (?:--\S+ )*(\S+) (\S+)$", dockerfile.read_text(), re.MULTILINE)
    return [(Path(source), Path(destination)) for source, destination in copies]


def _oci_image(dockerfile: Path) -> str:
    """The image a Dockerfile builds: the `oci_image` of the boefjes that run in it."""
    return re.search(r"^ARG OCI_IMAGE=(\S+)$", dockerfile.read_text(), re.MULTILINE).group(1)


def _ignored_names(dockerfile: Path) -> list[str]:
    dockerignore = dockerfile.with_name(dockerfile.name + ".dockerignore").read_text()
    return [line.rsplit("/", 1)[-1] for line in dockerignore.splitlines() if line.strip()]


def _files_in_image(dockerfile: Path) -> dict[Path, Path]:
    """Every file of the image that comes from this repository, by its path in the image."""
    ignored = _ignored_names(dockerfile)
    files = {}
    for source, destination in _copies(dockerfile):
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


@shared_images
def test_image_contains_every_module_its_boefjes_import(dockerfile):
    files = _files_in_image(dockerfile)
    assert files, f"No COPY instructions found in {dockerfile}"

    missing = {
        f"{image_path} imports {imported}, which the image does not contain"
        for image_path, source in files.items()
        if source.suffix == ".py"
        for imported in _first_party_imports(source)
        if imported not in files
    }

    assert not missing, "\n".join(sorted(missing))


@shared_images
def test_image_contains_exactly_the_boefjes_that_name_it(dockerfile):
    oci_image = _oci_image(dockerfile)

    named = {
        definition.parent.name
        for definition in PLUGINS.glob("*/boefje.json")
        if json.loads(definition.read_text()).get("oci_image") == oci_image
    }
    copied = {source.name for source, _ in _copies(dockerfile) if (BUILD_CONTEXT / source / "boefje.json").is_file()}

    assert named, f"No boefje has {oci_image} as its oci_image"
    assert copied == named

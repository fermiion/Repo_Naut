"""Bounded metadata, build-system, dependency, and documentation inspection."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

Record = dict[str, Any]

_MAX_META_BYTES = 65536
_DOC_FILES = (
    "README.md",
    "CONTRIBUTING.md",
    ".github/CONTRIBUTING.md",
    "docs/CONTRIBUTING.md",
    "SECURITY.md",
    ".github/SECURITY.md",
    "AGENTS.md",
    "CODEOWNERS",
    ".github/CODEOWNERS",
    "CODE_OF_CONDUCT.md",
    "LICENSE",
    "LICENSE.md",
    "CHANGELOG.md",
)
_BUILD_MARKERS: tuple[tuple[str, str, str], ...] = (
    ("pyproject.toml", "pyproject", "pip/uv"),
    ("setup.py", "setuptools", "pip"),
    ("setup.cfg", "setuptools", "pip"),
    ("package.json", "npm/node", "npm"),
    ("Cargo.toml", "cargo", "cargo"),
    ("go.mod", "go-modules", "go"),
    ("pom.xml", "maven", "maven"),
    ("CMakeLists.txt", "cmake", "cmake"),
    ("Makefile", "make", "make"),
)


def _read_bounded(root: Path, relative: str) -> bytes | None:
    root_resolved = root.resolve()
    path = root_resolved / relative
    try:
        if path.is_symlink() or not path.is_file():
            return None
        resolved = path.resolve()
        if not resolved.is_relative_to(root_resolved) or resolved != path:
            return None
        if path.stat().st_size > _MAX_META_BYTES:
            return None
        return path.read_bytes()
    except OSError:
        return None


def _dep_name(spec: str) -> str:
    match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)", spec)
    return match.group(1).lower() if match else ""


def inspect_metadata(root: Path, frameworks: list[str]) -> Record:
    """Summarize build systems, package managers, dependencies, entry points, and docs."""
    build_systems: list[str] = []
    package_managers: set[str] = set()
    dependencies: set[str] = set()
    entry_points: dict[str, str] = {}
    test_frameworks: set[str] = set(frameworks) & {"pytest", "unittest"}
    project_info: Record = {}

    for filename, builder, manager in _BUILD_MARKERS:
        if _read_bounded(root, filename) is not None or (
            filename == "Makefile" and (root / filename).is_file()
        ):
            if builder not in build_systems:
                build_systems.append(builder)
            package_managers.add(manager)

    raw_pyproject = _read_bounded(root, "pyproject.toml")
    if raw_pyproject is not None:
        try:
            data = tomllib.loads(raw_pyproject.decode("utf-8", errors="replace"))
        except tomllib.TOMLDecodeError:
            data = {}
        project = data.get("project")
        if isinstance(project, dict):
            for key in ("name", "version", "requires-python"):
                val = project.get(key)
                if isinstance(val, str):
                    project_info[key] = val[:128]
            deps = project.get("dependencies")
            if isinstance(deps, list):
                for entry in deps[:200]:
                    if isinstance(entry, str) and (name := _dep_name(entry)):
                        dependencies.add(name)
            scripts = project.get("scripts")
            if isinstance(scripts, dict):
                for k, v in list(scripts.items())[:50]:
                    if isinstance(k, str) and isinstance(v, str):
                        entry_points[k] = v[:200]
        build_sys = data.get("build-system")
        if isinstance(build_sys, dict) and isinstance(build_sys.get("build-backend"), str):
            project_info["build_backend"] = build_sys["build-backend"][:128]
        tool = data.get("tool")
        if isinstance(tool, dict):
            if "pytest" in tool:
                test_frameworks.add("pytest")
            project_info["configured_tools"] = sorted(k for k in tool if isinstance(k, str))[:20]

    for req_file in ("requirements.txt", "requirements-dev.txt"):
        raw_req = _read_bounded(root, req_file)
        if raw_req is None:
            continue
        package_managers.add("pip")
        for line in raw_req.decode("utf-8", errors="replace").splitlines()[:300]:
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "-")):
                continue
            if name := _dep_name(stripped):
                dependencies.add(name)

    raw_pkg = _read_bounded(root, "package.json")
    if raw_pkg is not None:
        try:
            pkg = json.loads(raw_pkg.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            pkg = {}
        if isinstance(pkg, dict):
            for section in ("dependencies", "devDependencies"):
                block = pkg.get(section)
                if isinstance(block, dict):
                    for k in list(block)[:200]:
                        if isinstance(k, str):
                            dependencies.add(k)
            scripts = pkg.get("scripts")
            if isinstance(scripts, dict) and "test" in scripts:
                test_frameworks.add("npm-test")

    if (_read_bounded(root, "uv.lock")) is not None:
        package_managers.add("uv")

    docs_present = [rel for rel in _DOC_FILES if _read_bounded(root, rel) is not None]
    workflows: list[str] = []
    wf_dir = root / ".github" / "workflows"
    try:
        if wf_dir.is_dir() and not wf_dir.is_symlink():
            for child in sorted(wf_dir.iterdir()):
                if child.suffix in {".yml", ".yaml"} and child.is_file() and not child.is_symlink():
                    workflows.append(child.relative_to(root).as_posix())
    except OSError:
        pass

    return {
        "project": project_info,
        "build_systems": build_systems,
        "package_managers": sorted(package_managers),
        "test_frameworks": sorted(test_frameworks),
        "dependencies": sorted(dependencies)[:200],
        "entry_points": entry_points,
        "docs_present": docs_present,
        "workflows": workflows[:50],
        "security_policy_present": any(
            d in {"SECURITY.md", ".github/SECURITY.md"} for d in docs_present
        ),
        "agents_md_present": "AGENTS.md" in docs_present,
        "codeowners_present": any(d in {"CODEOWNERS", ".github/CODEOWNERS"} for d in docs_present),
    }

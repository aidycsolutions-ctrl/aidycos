"""Disparar la compilación de AidyC en GitHub Actions desde AidyShip."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .github_auth import run_gh
from .publish import _remote_slug

DEFAULT_OWNER = "aidycsolutions-ctrl"
DEFAULT_REPO = "Aidyc"
WORKFLOW = "main.yml"


@dataclass(frozen=True)
class BuildProfile:
    name: str
    owner: str
    repo: str
    branch: str = "main"
    workflow: str = WORKFLOW

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"


@dataclass
class CompileResult:
    ok: bool
    version: str
    padres: list[str]
    linux: bool
    detail: str


def normalize_version(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise ValueError("Indica la versión (ej: v35.0).")
    text = re.sub(r"\s+", "", text)
    if not text.lower().startswith("v"):
        text = "v" + text
    if not re.fullmatch(r"v[0-9][A-Za-z0-9._-]*", text):
        raise ValueError(f"Versión no válida: {text}")
    return "v" + text[1:]


def normalize_padres(padres: list[str] | None, *, todos: bool) -> list[str]:
    if todos:
        return ["todos"]
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in padres or []:
        value = str(item).strip()
        if not value:
            continue
        key = value.lower()
        if key in seen:
            continue
        if key == "todos":
            return ["todos"]
        seen.add(key)
        cleaned.append(value)
    if not cleaned:
        raise ValueError("Elige al menos un padre, o marca «todos».")
    return cleaned


def detect_build_profile(repo: Path | str) -> BuildProfile | None:
    root = Path(repo).expanduser().resolve()
    if not root.is_dir():
        return None
    name = root.name.lower().replace("_", "-")
    slug = _remote_slug(root)
    owner = os.environ.get("AIDYSHIP_AIDYC_OWNER", DEFAULT_OWNER).strip() or DEFAULT_OWNER
    repo_name = os.environ.get("AIDYSHIP_AIDYC_REPO", DEFAULT_REPO).strip() or DEFAULT_REPO
    if slug and "/" in slug:
        owner_part, repo_part = slug.split("/", 1)
        owner, repo_name = owner_part, repo_part
    looks_aidyc = name in {"aidyc", "aidyc-desktop"} or slug.endswith("/aidyc") or slug.rstrip("/").endswith("/aidyc.git")
    if not looks_aidyc:
        return None
    return BuildProfile(name="AidyC", owner=owner, repo=repo_name)


def _unexpected_inputs(text: str) -> bool:
    lowered = (text or "").lower()
    return "unexpected" in lowered and "input" in lowered


def _workflow_inputs(profile: BuildProfile) -> tuple[set[str] | None, str]:
    """Read workflow_dispatch inputs from the selected workflow on GitHub."""
    try:
        result = run_gh(
            ["workflow", "view", profile.workflow, "--repo", profile.slug, "--yaml"],
            timeout=25.0,
        )
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)
    content = (result.stdout or "").strip()
    if result.returncode != 0:
        return None, (result.stderr or content or "No se pudo leer el workflow.").strip()
    # The action input keys are direct children of the YAML `inputs:` mapping.
    import re

    event = re.search(r"(?ms)^  workflow_dispatch:\s*\n(.*?)(?=^[^\s#]|\Z)", content)
    if not event:
        return set(), "El workflow no declara workflow_dispatch."
    inputs = re.search(r"(?m)^    inputs:\s*$\n((?:^      [^\n]*\n|^\s*\n)*)", event.group(1))
    if not inputs:
        return set(), "El workflow no declara inputs para workflow_dispatch."
    names = set(re.findall(r"(?m)^      ([A-Za-z0-9_-]+):\s*$", inputs.group(1)))
    return names, ""


def _dispatch(profile: BuildProfile, fields: dict[str, str]) -> tuple[bool, str]:
    args = [
        "workflow",
        "run",
        profile.workflow,
        "--repo",
        profile.slug,
        "--ref",
        profile.branch,
    ]
    for key, value in fields.items():
        args.extend(["-f", f"{key}={value}"])
    try:
        result = run_gh(args, timeout=45.0)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    text = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
    if result.returncode != 0:
        return False, text or "No se pudo disparar el workflow."
    return True, text or f"Workflow {profile.workflow} disparado."


def compile_aidyc(
    repo: Path | str,
    version: str,
    *,
    padres: list[str] | None = None,
    todos: bool = False,
    linux: bool = True,
    profile: BuildProfile | None = None,
) -> CompileResult:
    profile = profile or detect_build_profile(repo)
    if profile is None:
        return CompileResult(False, "", [], linux, "Este repositorio no es AidyC.")
    try:
        tag = normalize_version(version)
        dest = normalize_padres(padres, todos=todos)
    except ValueError as exc:
        return CompileResult(False, "", [], linux, str(exc))

    fields = {
        "version": tag,
        "padres": ",".join(dest),
        "build_linux": "true" if linux else "false",
    }
    inputs, input_error = _workflow_inputs(profile)
    if inputs is None:
        return CompileResult(False, tag, dest, linux, f"No se pudo validar el workflow: {input_error}")
    missing = sorted(set(fields) - inputs)
    if missing:
        return CompileResult(
            False,
            tag,
            dest,
            linux,
            "El workflow remoto aún no admite: " + ", ".join(missing) + ". No se inició ninguna compilación.",
        )
    ok, detail = _dispatch(profile, fields)
    if not ok:
        if _unexpected_inputs(detail):
            detail = "El workflow rechazó los parámetros de padres/Linux. No se inició ninguna compilación. " + detail
        return CompileResult(False, tag, dest, linux, detail)
    dest_txt = "todos" if dest == ["todos"] else ", ".join(dest)
    linux_txt = "Windows + Linux" if linux else "solo Windows"
    return CompileResult(
        True,
        tag,
        dest,
        linux,
        f"Compilación {tag} enviada ({linux_txt}) para {dest_txt}. Mira GitHub Actions.",
    )

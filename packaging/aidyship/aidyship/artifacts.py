"""Espacio de artifacts de GitHub Actions: medir y liberar.

GitHub cuenta todos los artifacts de la cuenta (todos sus repos) contra una
cuota: 500 MB en el plan Free, 2 GB en Pro. Si se llena, ``upload-artifact``
falla con «Artifact storage quota has been hit» y la compilación se cae.

Las Releases NO cuentan para esa cuota, así que borrar artifacts viejos de
compilaciones ya publicadas no pierde ninguna versión.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from .github_auth import run_gh

DEFAULT_QUOTA_MB = 500  # GitHub Free
DEFAULT_NEXT_MB = 100  # si no hay compilaciones previas para estimar
MB = 1024 * 1024


@dataclass(frozen=True)
class Artifact:
    repo: str
    id: int
    name: str
    size: int
    created_at: str  # ISO 8601, ordena bien como texto

    @property
    def size_mb(self) -> float:
        return self.size / MB


@dataclass
class StorageReport:
    owner: str
    quota: int
    next_size: int
    artifacts: list[Artifact] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def used(self) -> int:
        return sum(a.size for a in self.artifacts)

    @property
    def free(self) -> int:
        return max(0, self.quota - self.used)

    @property
    def fits_next(self) -> bool:
        return self.used + self.next_size <= self.quota

    def summary(self) -> str:
        pct = (self.used / self.quota * 100) if self.quota else 0
        text = (
            f"Artifacts en GitHub: {self.used / MB:.0f} de {self.quota / MB:.0f} MB "
            f"({pct:.0f} %), {len(self.artifacts)} guardado(s). "
            f"La próxima compilación ocupa ~{self.next_size / MB:.0f} MB"
        )
        if self.fits_next:
            return text + ": hay espacio."
        return text + ": NO cabe."


@dataclass
class CleanupPlan:
    to_delete: list[Artifact]
    used_after: int
    fits_after: bool

    @property
    def freed(self) -> int:
        return sum(a.size for a in self.to_delete)

    def describe(self) -> str:
        if not self.to_delete:
            return "No hay compilaciones viejas que borrar."
        names = ", ".join(a.name for a in self.to_delete[:8])
        if len(self.to_delete) > 8:
            names += f" y {len(self.to_delete) - 8} más"
        return f"Borrar {len(self.to_delete)} artifact(s) viejo(s) ({self.freed / MB:.0f} MB): {names}."


def quota_bytes(quota_mb: int | None = None) -> int:
    if quota_mb and quota_mb > 0:
        return int(quota_mb) * MB
    raw = os.environ.get("AIDYSHIP_ARTIFACT_QUOTA_MB", "").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 0
    return (value if value > 0 else DEFAULT_QUOTA_MB) * MB


def _owner_repos(owner: str) -> tuple[list[str], str]:
    result = run_gh(
        ["repo", "list", owner, "--limit", "500", "--json", "nameWithOwner", "--jq", ".[].nameWithOwner"],
        timeout=40.0,
    )
    if result.returncode != 0:
        return [], (result.stderr or result.stdout or "No se pudo listar los repos.").strip()
    return [line.strip() for line in (result.stdout or "").splitlines() if line.strip()], ""


def list_artifacts(slug: str) -> tuple[list[Artifact], str]:
    """Artifacts vigentes (no expirados) de un repo."""
    result = run_gh(
        [
            "api",
            "--paginate",
            f"repos/{slug}/actions/artifacts?per_page=100",
            "--jq",
            ".artifacts[] | select(.expired | not) | [.id, .name, .size_in_bytes, .created_at] | @tsv",
        ],
        timeout=60.0,
    )
    if result.returncode != 0:
        return [], f"{slug}: " + (result.stderr or result.stdout or "error").strip()
    items: list[Artifact] = []
    for line in (result.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        try:
            items.append(Artifact(slug, int(parts[0]), parts[1], int(parts[2]), parts[3]))
        except ValueError:
            continue
    return items, ""


def _estimate_next(artifacts: list[Artifact], build_repo: str, prefix: str) -> int:
    """Tamaño probable de la próxima compilación: el mayor de las 3 últimas."""
    own = [
        a
        for a in artifacts
        if a.repo.lower() == build_repo.lower() and a.name.lower().startswith(prefix.lower())
    ]
    own.sort(key=lambda a: a.created_at, reverse=True)
    if not own:
        return DEFAULT_NEXT_MB * MB
    return max(a.size for a in own[:3])


def storage_report(
    owner: str,
    build_repo: str,
    *,
    prefix: str = "AidyC-",
    quota_mb: int | None = None,
) -> StorageReport:
    """Suma los artifacts de todos los repos de ``owner`` (la cuota es por cuenta)."""
    report = StorageReport(owner=owner, quota=quota_bytes(quota_mb), next_size=DEFAULT_NEXT_MB * MB)
    repos, err = _owner_repos(owner)
    if err:
        report.errors.append(err)
    # GitHub no distingue mayúsculas en los nombres: Aidyc y aidyc son el mismo repo.
    if build_repo.lower() not in {r.lower() for r in repos}:
        repos.append(build_repo)
    for slug in repos:
        items, err = list_artifacts(slug)
        if err:
            report.errors.append(err)
        report.artifacts.extend(items)
    report.next_size = _estimate_next(report.artifacts, build_repo, prefix)
    return report


def plan_cleanup(report: StorageReport, *, keep: int = 1, all_but_keep: bool = False) -> CleanupPlan:
    """Elige los artifacts más viejos a borrar.

    Por defecto borra solo lo justo para que quepa la próxima compilación.
    Con ``all_but_keep`` borra todo menos los ``keep`` más recientes.
    Siempre conserva al menos los ``keep`` más recientes de la cuenta.
    """
    keep = max(0, keep)
    ordered = sorted(report.artifacts, key=lambda a: a.created_at)  # viejos primero
    candidates = ordered[: max(0, len(ordered) - keep)]
    used = report.used
    chosen: list[Artifact] = []
    for art in candidates:
        if not all_but_keep and used + report.next_size <= report.quota:
            break
        chosen.append(art)
        used -= art.size
    return CleanupPlan(chosen, used, used + report.next_size <= report.quota)


def delete_artifacts(items: list[Artifact]) -> tuple[list[Artifact], list[str]]:
    """Borra los artifacts; devuelve (los que sí se borraron, errores)."""
    deleted: list[Artifact] = []
    errors: list[str] = []
    for art in items:
        result = run_gh(["api", "-X", "DELETE", f"repos/{art.repo}/actions/artifacts/{art.id}"], timeout=30.0)
        if result.returncode == 0:
            deleted.append(art)
        else:
            errors.append(f"{art.name}: " + (result.stderr or result.stdout or "error").strip())
    return deleted, errors


RECALC_NOTE = (
    "GitHub recalcula la cuota cada 6-12 horas: hasta entonces puede seguir "
    "diciendo que está llena aunque ya se borró."
)

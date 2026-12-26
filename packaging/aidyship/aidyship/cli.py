"""aidyship CLI."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import add_favorite, load_config
from .gitops import find_git_root, repo_status
from .github_auth import (
    auth_status,
    login_in_this_terminal,
    logout,
    setup_git_credentials,
    start_login_flow,
)
from .artifacts import RECALC_NOTE, delete_artifacts, plan_cleanup, storage_report
from .compile import compile_aidyc, detect_build_profile
from .licenses import fetch_negocios, filter_negocios
from .publish import deploy_only, detect_deploy_profile, publish_repo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aidyship",
        description="Commit y push rápido a GitHub en Linux",
    )
    parser.add_argument("--version", action="version", version=f"aidyship {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ui", help="Abrir la ventana gráfica")
    sub.add_parser("status", help="Estado de la sesión GitHub")
    sub.add_parser("login", help="Iniciar sesión de GitHub (terminal + navegador)")
    sub.add_parser("logout", help="Cerrar sesión de GitHub")
    p_repo = sub.add_parser("repo", help="Mostrar estado git de una carpeta")
    p_repo.add_argument("path", nargs="?", default=".", help="Ruta del repo")
    p_add = sub.add_parser("add-favorite", help="Añadir un repo a favoritos")
    p_add.add_argument("path", help="Ruta del repo")
    p_pub = sub.add_parser("publish", help="Publicar (commit+push); --deploy también despliega")
    p_pub.add_argument("path", nargs="?", default=".", help="Ruta del repo")
    p_pub.add_argument("-m", "--message", default="", help="Mensaje de commit")
    p_pub.add_argument("--deploy", action="store_true", help="Tras el push, deploy remoto")
    p_dep = sub.add_parser("deploy", help="Solo deploy remoto (AidyC-web / PythonAnywhere)")
    p_dep.add_argument("path", nargs="?", default=".", help="Ruta del repo")
    p_build = sub.add_parser("compile", help="Compilar AidyC en GitHub Actions")
    p_build.add_argument("path", nargs="?", default=".", help="Ruta del repo Aidyc")
    p_build.add_argument("-v", "--version", required=True, help="Versión (ej: v35.0)")
    p_build.add_argument("--padres", default="", help="Padres separados por coma")
    p_build.add_argument("--todos", action="store_true", help="Publicar la versión para todos")
    p_build.add_argument("--linux", action=argparse.BooleanOptionalAction, default=True, help="También Linux")
    p_build.add_argument(
        "--limpiar", action="store_true", help="Si no hay espacio en GitHub, borrar artifacts viejos antes"
    )
    p_space = sub.add_parser("espacio", help="Espacio de artifacts en GitHub (y liberarlo)")
    p_space.add_argument("path", nargs="?", default=".", help="Ruta del repo Aidyc")
    p_space.add_argument("--limpiar", action="store_true", help="Borrar lo justo para que quepa la próxima compilación")
    p_space.add_argument("--todo", action="store_true", help="Con --limpiar: borrar todo menos los más recientes")
    p_space.add_argument("--conservar", type=int, default=1, help="Artifacts recientes a conservar (por defecto 1)")
    p_space.add_argument("--cuota-mb", type=int, default=0, help="Cuota de la cuenta en MB (Free=500, Pro=2048)")
    p_search = sub.add_parser("padres", help="Buscar padres/licencias en AidyC-web (MySQL)")
    p_search.add_argument("query", nargs="?", default="", help="Texto a filtrar")
    p_search.add_argument("--server", default="", help="URL de AidyC-web")

    args = parser.parse_args(argv)

    if args.cmd == "ui":
        from .ui import run_ui

        return run_ui()

    if args.cmd == "status":
        session = auth_status()
        if session.logged_in:
            print(f"Conectado como @{session.login}" if session.login else "Conectado a GitHub")
            return 0
        print(session.detail or "Sin sesión de GitHub.", file=sys.stderr)
        return 1

    if args.cmd == "login":
        if sys.stdin.isatty():
            ok, detail = login_in_this_terminal()
        else:
            ok, detail = start_login_flow()
        print(detail)
        return 0 if ok else 1

    if args.cmd == "logout":
        ok, detail = logout()
        print(detail)
        return 0 if ok else 1

    if args.cmd == "repo":
        status = repo_status(args.path)
        if not status.ok:
            print(status.error, file=sys.stderr)
            return 1
        print(f"{status.root}")
        print(f"rama: {status.branch or '?'}  upstream: {status.upstream or '—'}")
        if status.ahead or status.behind:
            print(f"ahead {status.ahead} / behind {status.behind}")
        print(f"cambios: {len(status.files)}")
        for item in status.files:
            print(f"  {item.status} {item.path}")
        return 0

    if args.cmd == "add-favorite":
        root = find_git_root(args.path)
        if root is None:
            print("No es un repositorio git.", file=sys.stderr)
            return 1
        cfg = add_favorite(load_config(), root)
        setup_git_credentials()
        print(f"Favorito: {root}")
        print(f"Total: {len(cfg.favorites)}")
        return 0

    if args.cmd == "publish":
        root = find_git_root(args.path)
        if root is None:
            print("No es un repositorio git.", file=sys.stderr)
            return 1
        profile = detect_deploy_profile(root)
        result = publish_repo(
            root,
            args.message,
            deploy=bool(args.deploy),
            profile=profile,
        )
        print(result.detail)
        if args.deploy:
            return 0 if result.pushed and result.deployed else 1
        return 0 if result.pushed else 1

    if args.cmd == "deploy":
        root = find_git_root(args.path)
        if root is None:
            print("No es un repositorio git.", file=sys.stderr)
            return 1
        ok, detail = deploy_only(root)
        print(detail)
        return 0 if ok else 1

    if args.cmd == "padres":
        try:
            items = fetch_negocios(args.server)
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        for item in filter_negocios(items, args.query):
            print(item.label)
        return 0

    if args.cmd == "espacio":
        root = find_git_root(args.path)
        profile = detect_build_profile(root) if root else None
        if profile is None:
            print("Este repo no es AidyC.", file=sys.stderr)
            return 1
        report = storage_report(profile.owner, profile.slug, quota_mb=args.cuota_mb or None)
        for err in report.errors:
            print(f"aviso: {err}", file=sys.stderr)
        print(report.summary())
        for art in sorted(report.artifacts, key=lambda a: a.created_at, reverse=True):
            print(f"  {art.created_at[:10]}  {art.size_mb:6.0f} MB  {art.repo}  {art.name}")
        if not args.limpiar:
            if not report.fits_next:
                print("Usa --limpiar para borrar los más viejos.")
            return 0 if report.fits_next else 1
        plan = plan_cleanup(report, keep=args.conservar, all_but_keep=args.todo)
        print(plan.describe())
        if not plan.to_delete:
            return 0 if report.fits_next else 1
        deleted, errors = delete_artifacts(plan.to_delete)
        for err in errors:
            print(f"error: {err}", file=sys.stderr)
        print(f"Borrados {len(deleted)} de {len(plan.to_delete)}. Quedan ~{plan.used_after / 1048576:.0f} MB.")
        print(RECALC_NOTE)
        return 0 if not errors else 1

    if args.cmd == "compile":
        root = find_git_root(args.path)
        if root is None:
            print("No es un repositorio git.", file=sys.stderr)
            return 1
        profile = detect_build_profile(root)
        if profile is None:
            print("Este repo no es AidyC.", file=sys.stderr)
            return 1
        report = storage_report(profile.owner, profile.slug)
        print(report.summary())
        if not report.fits_next:
            if args.limpiar:
                plan = plan_cleanup(report)
                print(plan.describe())
                deleted, errors = delete_artifacts(plan.to_delete)
                for err in errors:
                    print(f"error: {err}", file=sys.stderr)
                print(f"Borrados {len(deleted)}. {RECALC_NOTE}")
            else:
                print("Aviso: sin espacio para el artifact. Usa --limpiar para borrar los viejos.", file=sys.stderr)
        padres = [part.strip() for part in args.padres.split(",") if part.strip()]
        result = compile_aidyc(
            root,
            args.version,
            padres=padres,
            todos=bool(args.todos) or not padres,
            linux=bool(args.linux),
        )
        print(result.detail)
        return 0 if result.ok else 1

    parser.error(f"comando desconocido: {args.cmd}")
    return 2

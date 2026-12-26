"""GTK window for AidyShip: GitHub login + fast commit/push."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .barra import bar_for, load_prueba, probar_en_barra, quitar_prueba
from .branding import apply_aidyship_branding, load_logo_pixbuf
from .artifacts import RECALC_NOTE, MB, StorageReport, delete_artifacts, plan_cleanup, storage_report
from .compile import BuildProfile, compile_aidyc, detect_build_profile
from .config import ShipConfig, add_favorite, load_config, remove_favorite, save_config
from .licenses import Negocio, fetch_negocios, filter_negocios
from .gitops import (
    ChangedFile,
    RepoStatus,
    commit,
    find_git_root,
    pull,
    push,
    repo_status,
    short_diff,
    stage_paths,
)
from .github_auth import (
    GitHubSession,
    auth_status,
    logout,
    setup_git_credentials,
    DEVICE_URL,
    DeviceLogin,
)
from .publish import DeployProfile, deploy_only, detect_deploy_profile, publish_repo

TEAL = "#0B3D4A"
MINT = "#3DDC97"
BG = "#F4F7F8"
SIDE = "#E8EEF0"


def _install_style() -> None:
    # Dark desktop themes leave light fg on our light panels unless we pin ink.
    css = Gtk.CssProvider()
    css.load_from_data(
        f"""
        window.aidyship, window.aidyship * {{
            color: #102027;
        }}
        window.aidyship {{ background: {BG}; }}
        .ship-header {{ background: {TEAL}; color: #ffffff; padding: 12px 14px; }}
        .ship-header label {{ color: #ffffff; }}
        .ship-header button {{ color: #ffffff; }}
        .ship-side {{ background: {SIDE}; color: #102027; }}
        .ship-side label {{ color: #102027; }}
        .ship-card {{ padding: 10px; color: #102027; }}
        .ship-muted {{ color: #5b6b73; font-size: 11px; }}
        .ship-status-ok {{ color: {TEAL}; font-weight: bold; }}
        .ship-status-bad {{ color: #a33; font-weight: bold; }}
        .ship-primary {{ background: {TEAL}; color: #ffffff; padding: 8px 12px; border-radius: 4px; }}
        .ship-primary label {{ color: #ffffff; }}
        .ship-accent {{ background: {MINT}; color: {TEAL}; padding: 8px 12px; border-radius: 4px; }}
        .ship-accent label {{ color: {TEAL}; }}
        .ship-deploy {{ background: #c45c26; color: #ffffff; padding: 8px 12px; border-radius: 4px; }}
        .ship-deploy label {{ color: #ffffff; }}
        .ship-diff {{ font-family: monospace; font-size: 11px; color: #102027; }}
        window.aidyship entry, window.aidyship textview, window.aidyship textview text {{
            background: #ffffff;
            color: #102027;
            caret-color: #102027;
        }}
        window.aidyship expander, window.aidyship expander title {{ color: #102027; }}

        /* Dark themes paint lists and buttons dark: pin light surfaces too. */
        window.aidyship scrolledwindow, window.aidyship viewport {{
            background-color: #ffffff;
        }}
        .ship-side scrolledwindow, .ship-side viewport,
        .ship-side list, .ship-side row {{
            background-color: #ffffff;
            background-image: none;
        }}
        .ship-side scrolledwindow {{ border: 1px solid #c9d5da; border-radius: 6px; }}
        .ship-side row {{ padding: 6px 8px; border-bottom: 1px solid #edf1f3; }}
        .ship-side row label {{ color: #102027; }}
        .ship-side row .ship-muted {{ color: #5b6b73; }}
        .ship-side row:hover {{ background-color: #e3f6ee; }}
        .ship-side row:selected, .ship-side row:selected:hover {{ background-color: {TEAL}; }}
        .ship-side row:selected label, .ship-side row:selected .ship-muted {{ color: #ffffff; }}

        window.aidyship button {{
            background-color: #ffffff;
            background-image: none;
            border: 1px solid #b9c7cd;
            border-radius: 4px;
            box-shadow: none;
            text-shadow: none;
            color: #102027;
            -gtk-icon-shadow: none;
        }}
        window.aidyship button label {{ color: #102027; }}
        window.aidyship button:hover {{ background-color: #e3f6ee; border-color: {TEAL}; }}
        window.aidyship button:active {{ background-color: #cfeee0; }}
        window.aidyship button:disabled {{ background-color: #eef2f3; border-color: #d5dee2; }}
        window.aidyship button:disabled label {{ color: #8c9aa0; }}

        window.aidyship .ship-header button {{
            background-color: rgba(255, 255, 255, 0.10);
            border-color: rgba(255, 255, 255, 0.45);
        }}
        window.aidyship .ship-header button:hover {{ background-color: rgba(255, 255, 255, 0.22); }}
        window.aidyship .ship-header button label {{ color: #ffffff; }}

        window.aidyship button.ship-primary {{ background-color: {TEAL}; border-color: {TEAL}; }}
        window.aidyship button.ship-primary:hover {{ background-color: #12586a; }}
        window.aidyship button.ship-primary label {{ color: #ffffff; }}
        window.aidyship button.ship-accent {{ background-color: {MINT}; border-color: #2fbf80; }}
        window.aidyship button.ship-accent:hover {{ background-color: #5fe6ab; }}
        window.aidyship button.ship-accent label {{ color: {TEAL}; }}
        window.aidyship button.ship-deploy {{ background-color: #c45c26; border-color: #a94d1f; }}
        window.aidyship button.ship-deploy:hover {{ background-color: #d96b31; }}
        window.aidyship button.ship-deploy label {{ color: #ffffff; }}
        window.aidyship button.ship-primary:disabled,
        window.aidyship button.ship-accent:disabled,
        window.aidyship button.ship-deploy:disabled {{ background-color: #dfe6e8; border-color: #d5dee2; }}
        window.aidyship button.ship-primary:disabled label,
        window.aidyship button.ship-accent:disabled label,
        window.aidyship button.ship-deploy:disabled label {{ color: #8c9aa0; }}

        window.aidyship check {{
            background-color: #ffffff;
            background-image: none;
            border: 1px solid #8fa3ab;
            color: {TEAL};
        }}
        window.aidyship check:checked {{ background-color: {TEAL}; color: #ffffff; border-color: {TEAL}; }}
        window.aidyship paned > separator {{ background-color: #c9d5da; min-height: 1px; }}
        window.aidyship dialog, window.aidyship messagedialog {{ background: {BG}; }}
        """.encode("utf-8")
    )
    screen = Gtk.Window().get_screen()
    Gtk.StyleContext.add_provider_for_screen(
        screen,
        css,
        Gtk.STYLE_PROVIDER_PRIORITY_USER,
    )


class ShipWindow(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(title="AidyShip")
        self.set_default_size(960, 720)
        self.set_border_width(0)
        self.get_style_context().add_class("aidyship")
        apply_aidyship_branding(self)

        self.cfg: ShipConfig = load_config()
        self.session = GitHubSession(logged_in=False)
        self.repo: Path | None = None
        self.deploy_profile: DeployProfile | None = None
        self.build_profile: BuildProfile | None = None
        self._negocios: list[Negocio] = []
        self._selected_padres: set[str] = set()
        self.status = RepoStatus(root=Path("."))
        self._file_checks: dict[str, Gtk.CheckButton] = {}
        self._busy = False
        self._auth_poll_id = 0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.get_style_context().add_class("ship-header")
        root.pack_start(header, False, False, 0)

        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        logo_pixbuf = load_logo_pixbuf(32)
        if logo_pixbuf is not None:
            logo = Gtk.Image.new_from_pixbuf(logo_pixbuf)
            brand_box.pack_start(logo, False, False, 0)
        brand = Gtk.Label(label="AidyShip")
        brand.set_xalign(0)
        brand.set_markup("<span size='large'><b>AidyShip</b></span>")
        brand_box.pack_start(brand, False, False, 0)
        header.pack_start(brand_box, True, True, 0)

        self.auth_label = Gtk.Label(label="Comprobando GitHub…")
        self.auth_label.set_xalign(1)
        header.pack_start(self.auth_label, False, False, 0)

        self.btn_login = Gtk.Button(label="Conectar GitHub")
        self.btn_login.connect("clicked", self._on_login)
        header.pack_start(self.btn_login, False, False, 0)

        self.btn_logout = Gtk.Button(label="Cerrar sesión")
        self.btn_logout.connect("clicked", self._on_logout)
        header.pack_start(self.btn_logout, False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        root.pack_start(body, True, True, 0)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        side.set_size_request(240, -1)
        side.set_margin_top(10)
        side.set_margin_bottom(10)
        side.set_margin_start(10)
        side.set_margin_end(6)
        side.get_style_context().add_class("ship-side")
        body.pack_start(side, False, False, 0)

        side_title = Gtk.Label(label="Repositorios")
        side_title.set_xalign(0)
        side_title.set_markup("<b>Repositorios</b>")
        side.pack_start(side_title, False, False, 0)

        scroll_fav = Gtk.ScrolledWindow()
        scroll_fav.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        side.pack_start(scroll_fav, True, True, 0)
        self.fav_list = Gtk.ListBox()
        self.fav_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.fav_list.connect("row-activated", self._on_favorite_activated)
        scroll_fav.add(self.fav_list)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        side.pack_start(btn_row, False, False, 0)
        self.btn_add = Gtk.Button(label="Añadir…")
        self.btn_add.connect("clicked", self._on_add_repo)
        btn_row.pack_start(self.btn_add, True, True, 0)
        self.btn_remove = Gtk.Button(label="Quitar")
        self.btn_remove.connect("clicked", self._on_remove_repo)
        btn_row.pack_start(self.btn_remove, True, True, 0)

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        main.set_margin_top(10)
        main.set_margin_bottom(10)
        main.set_margin_start(6)
        main.set_margin_end(10)
        body.pack_start(main, True, True, 0)

        self.repo_meta = Gtk.Label(label="Elige o añade un repositorio")
        self.repo_meta.set_xalign(0)
        self.repo_meta.set_line_wrap(True)
        main.pack_start(self.repo_meta, False, False, 0)

        tools = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        main.pack_start(tools, False, False, 0)
        self.btn_refresh = Gtk.Button(label="Actualizar")
        self.btn_refresh.connect("clicked", lambda *_: self.refresh_repo())
        tools.pack_start(self.btn_refresh, False, False, 0)
        self.btn_pull = Gtk.Button(label="Pull")
        self.btn_pull.connect("clicked", self._on_pull)
        tools.pack_start(self.btn_pull, False, False, 0)
        self.btn_select_all = Gtk.Button(label="Marcar todo")
        self.btn_select_all.connect("clicked", lambda *_: self._set_all_checks(True))
        tools.pack_start(self.btn_select_all, False, False, 0)
        self.btn_select_none = Gtk.Button(label="Desmarcar")
        self.btn_select_none.connect("clicked", lambda *_: self._set_all_checks(False))
        tools.pack_start(self.btn_select_none, False, False, 0)
        # Solo en el checkout de trabajo de Jugoo (otro worktree de la barra).
        self.btn_test_bar = Gtk.Button(label="Probar en la barra")
        self.btn_test_bar.set_tooltip_text(
            "Junta los commits de esta rama en la barra Jugoo que usa AidyCOS y la reinicia"
        )
        self.btn_test_bar.get_style_context().add_class("ship-accent")
        self.btn_test_bar.connect("clicked", self._on_test_bar)
        tools.pack_start(self.btn_test_bar, False, False, 0)
        self.btn_undo_bar = Gtk.Button(label="Quitar prueba")
        self.btn_undo_bar.set_tooltip_text("Devuelve la barra a como estaba antes de probar")
        self.btn_undo_bar.connect("clicked", self._on_undo_bar)
        tools.pack_start(self.btn_undo_bar, False, False, 0)
        self.bar_target: Path | None = None

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        main.pack_start(paned, True, True, 0)

        files_scroll = Gtk.ScrolledWindow()
        files_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        paned.pack1(files_scroll, resize=True, shrink=False)
        self.files_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.files_box.set_margin_top(4)
        self.files_box.set_margin_bottom(4)
        files_scroll.add(self.files_box)

        diff_scroll = Gtk.ScrolledWindow()
        diff_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        paned.pack2(diff_scroll, resize=True, shrink=True)
        self.diff_view = Gtk.TextView()
        self.diff_view.set_editable(False)
        self.diff_view.set_cursor_visible(False)
        self.diff_view.set_wrap_mode(Gtk.WrapMode.NONE)
        self.diff_view.get_style_context().add_class("ship-diff")
        self.diff_buffer = self.diff_view.get_buffer()
        diff_scroll.add(self.diff_view)
        paned.set_position(280)

        msg_label = Gtk.Label(label="Mensaje de commit")
        msg_label.set_xalign(0)
        main.pack_start(msg_label, False, False, 0)
        self.message = Gtk.Entry()
        self.message.set_placeholder_text("Describe el cambio…")
        main.pack_start(self.message, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        main.pack_start(actions, False, False, 0)
        self.btn_commit = Gtk.Button(label="Commit")
        self.btn_commit.get_style_context().add_class("ship-primary")
        self.btn_commit.connect("clicked", lambda *_: self._run_commit(push_after=False))
        actions.pack_start(self.btn_commit, False, False, 0)
        self.btn_commit_push = Gtk.Button(label="Commit + Push")
        self.btn_commit_push.get_style_context().add_class("ship-accent")
        self.btn_commit_push.connect("clicked", lambda *_: self._run_commit(push_after=True))
        actions.pack_start(self.btn_commit_push, False, False, 0)

        self.btn_publish = Gtk.Button(label="Publicar")
        self.btn_publish.set_tooltip_text("Commit (si hay cambios) + push a GitHub, como en AidyCAI")
        self.btn_publish.connect("clicked", lambda *_: self._run_publish(deploy=False))
        actions.pack_start(self.btn_publish, False, False, 0)
        self.btn_publish_deploy = Gtk.Button(label="Publicar + Deploy")
        self.btn_publish_deploy.get_style_context().add_class("ship-deploy")
        self.btn_publish_deploy.set_tooltip_text("Publicar y desplegar en PythonAnywhere (AidyC-web)")
        self.btn_publish_deploy.connect("clicked", lambda *_: self._run_publish(deploy=True))
        actions.pack_start(self.btn_publish_deploy, False, False, 0)
        self.btn_deploy = Gtk.Button(label="Deploy")
        self.btn_deploy.set_tooltip_text("Solo deploy remoto (sin commit nuevo)")
        self.btn_deploy.connect("clicked", self._on_deploy_only)
        actions.pack_start(self.btn_deploy, False, False, 0)
        self._set_deploy_buttons_visible(False)

        self.compile_box = Gtk.Expander(label="Compilar AidyC")
        self.compile_box.set_expanded(False)
        main.pack_start(self.compile_box, False, False, 0)
        compile_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        compile_inner.set_margin_top(6)
        self.compile_box.add(compile_inner)

        compile_hint = Gtk.Label(
            label="Destinatarios desde las licencias/bases MySQL de AidyC-web. No hace falta abrir GitHub."
        )
        compile_hint.set_xalign(0)
        compile_hint.set_line_wrap(True)
        compile_hint.get_style_context().add_class("ship-muted")
        compile_inner.pack_start(compile_hint, False, False, 0)

        ver_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        compile_inner.pack_start(ver_row, False, False, 0)
        ver_lbl = Gtk.Label(label="Versión")
        ver_row.pack_start(ver_lbl, False, False, 0)
        self.version_entry = Gtk.Entry()
        self.version_entry.set_placeholder_text("v35.0")
        if self.cfg.last_compile_version:
            self.version_entry.set_text(self.cfg.last_compile_version)
        ver_row.pack_start(self.version_entry, True, True, 0)
        self.chk_linux = Gtk.CheckButton(label="También Linux (.deb)")
        self.chk_linux.set_active(self.cfg.last_linux)
        ver_row.pack_start(self.chk_linux, False, False, 0)

        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        compile_inner.pack_start(search_row, False, False, 0)
        self.padre_search = Gtk.Entry()
        self.padre_search.set_placeholder_text("Buscar negocio o padre…")
        self.padre_search.connect("changed", lambda *_: self._render_padres())
        search_row.pack_start(self.padre_search, True, True, 0)
        self.btn_reload_padres = Gtk.Button(label="Buscar en MySQL")
        self.btn_reload_padres.connect("clicked", self._on_reload_padres)
        search_row.pack_start(self.btn_reload_padres, False, False, 0)

        dest_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        compile_inner.pack_start(dest_row, False, False, 0)
        self.chk_todos = Gtk.CheckButton(label="Todos los padres")
        self.chk_todos.set_active(True)
        self.chk_todos.connect("toggled", self._on_todos_toggled)
        dest_row.pack_start(self.chk_todos, False, False, 0)
        self.padres_summary = Gtk.Label(label="Destino: todos")
        self.padres_summary.set_xalign(0)
        self.padres_summary.get_style_context().add_class("ship-muted")
        dest_row.pack_start(self.padres_summary, True, True, 0)

        padres_scroll = Gtk.ScrolledWindow()
        padres_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        padres_scroll.set_min_content_height(140)
        compile_inner.pack_start(padres_scroll, True, True, 0)
        self.padres_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        padres_scroll.add(self.padres_box)

        space_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        compile_inner.pack_start(space_row, False, False, 0)
        self.space_label = Gtk.Label(label="Espacio en GitHub: sin revisar.")
        self.space_label.set_xalign(0)
        self.space_label.set_line_wrap(True)
        self.space_label.get_style_context().add_class("ship-muted")
        space_row.pack_start(self.space_label, True, True, 0)
        self.btn_space = Gtk.Button(label="Revisar espacio")
        self.btn_space.set_tooltip_text(
            "Mide los artifacts guardados en GitHub y, si no cabe otra compilación, ofrece borrar los más viejos."
        )
        self.btn_space.connect("clicked", self._on_check_space)
        space_row.pack_start(self.btn_space, False, False, 0)

        self.btn_compile = Gtk.Button(label="Compilar AidyC")
        self.btn_compile.get_style_context().add_class("ship-deploy")
        self.btn_compile.connect("clicked", self._on_compile)
        compile_inner.pack_start(self.btn_compile, False, False, 0)
        self._padre_checks: dict[str, Gtk.CheckButton] = {}
        self._set_compile_visible(False)
        # Keep the compile section header on-screen below the repository actions.
        main.reorder_child(self.compile_box, 2)

        self.notice = Gtk.Label(label="")
        self.notice.set_xalign(0)
        self.notice.set_line_wrap(True)
        self.notice.get_style_context().add_class("ship-muted")
        main.pack_start(self.notice, False, False, 0)

        self.connect("destroy", Gtk.main_quit)
        self._rebuild_favorites()
        self._set_notice("Listo.")
        self.refresh_auth()
        if self.cfg.last_repo:
            self.open_repo(self.cfg.last_repo)
        elif self.cfg.favorites:
            self.open_repo(self.cfg.favorites[0])

    def _set_notice(self, text: str, *, ok: bool | None = None) -> None:
        self.notice.set_text(text)
        ctx = self.notice.get_style_context()
        ctx.remove_class("ship-status-ok")
        ctx.remove_class("ship-status-bad")
        if ok is True:
            ctx.add_class("ship-status-ok")
        elif ok is False:
            ctx.add_class("ship-status-bad")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (
            self.btn_login,
            self.btn_logout,
            self.btn_add,
            self.btn_remove,
            self.btn_refresh,
            self.btn_pull,
            self.btn_commit,
            self.btn_commit_push,
            self.btn_publish,
            self.btn_publish_deploy,
            self.btn_deploy,
            self.btn_select_all,
            self.btn_select_none,
            self.btn_compile,
            self.btn_space,
            self.btn_reload_padres,
            self.btn_test_bar,
            self.btn_undo_bar,
        ):
            widget.set_sensitive(not busy)

    def _sync_bar_buttons(self) -> None:
        for widget, visible in (
            (self.btn_test_bar, self.bar_target is not None),
            (self.btn_undo_bar, self.bar_target is not None and load_prueba() is not None),
        ):
            widget.set_no_show_all(not visible)
            if visible:
                widget.show()
            else:
                widget.hide()

    def _on_test_bar(self, *_args) -> None:
        if self._busy or self.repo is None or self.bar_target is None:
            return
        repo = self.repo
        self._set_busy(True)
        self._set_notice("Probando en la barra…")

        def work() -> None:
            ok, detail = probar_en_barra(repo)
            GLib.idle_add(self._finish_bar_op, ok, detail)

        threading.Thread(target=work, daemon=True).start()

    def _on_undo_bar(self, *_args) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._set_notice("Quitando la prueba de la barra…")

        def work() -> None:
            ok, detail = quitar_prueba()
            GLib.idle_add(self._finish_bar_op, ok, detail)

        threading.Thread(target=work, daemon=True).start()

    def _finish_bar_op(self, ok: bool, detail: str) -> bool:
        self._set_busy(False)
        self._set_notice(detail, ok=ok)
        self._sync_bar_buttons()
        if ok:
            self._notify(detail)
        return False

    def _set_deploy_buttons_visible(self, visible: bool) -> None:
        for widget in (self.btn_publish, self.btn_publish_deploy, self.btn_deploy):
            if visible:
                widget.show()
            else:
                widget.hide()

    def _set_compile_visible(self, visible: bool) -> None:
        self.compile_box.set_no_show_all(not visible)
        if visible:
            # show_all: si la sección estaba oculta cuando la ventana hizo
            # show_all(), sus hijos nunca se mostraron y el expander se abriría vacío.
            self.compile_box.show_all()
        else:
            self.compile_box.hide()

    def _on_reload_padres(self, *_args) -> None:
        if self._busy:
            return
        self.btn_reload_padres.set_sensitive(False)
        self._set_notice("Consultando licencias y bases de AidyC-web…")

        def work() -> None:
            try:
                items = fetch_negocios(self.cfg.server_url)
                GLib.idle_add(self._apply_padres, items, "Padres actualizados.", True)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._apply_padres, [], f"No se pudieron cargar los padres: {exc}", False)

        threading.Thread(target=work, daemon=True).start()

    def _apply_padres(self, items: list[Negocio], message: str, ok: bool) -> bool:
        self._negocios = items
        self.btn_reload_padres.set_sensitive(not self._busy)
        self._render_padres()
        self._set_notice(message, ok=ok)
        return False

    def _render_padres(self) -> None:
        for child in list(self.padres_box.get_children()):
            self.padres_box.remove(child)
        self._padre_checks.clear()
        for item in filter_negocios(self._negocios, self.padre_search.get_text()):
            check = Gtk.CheckButton(label=item.label)
            check.set_active(item.padre in self._selected_padres)
            check.set_sensitive(not self.chk_todos.get_active())
            check.connect("toggled", self._on_padre_toggled, item.padre)
            self._padre_checks[item.padre] = check
            self.padres_box.pack_start(check, False, False, 0)
        if not self._padre_checks:
            label = "No hay resultados." if self._negocios else "Pulsa «Buscar en MySQL» para cargar los padres."
            empty = Gtk.Label(label=label)
            empty.set_xalign(0)
            empty.get_style_context().add_class("ship-muted")
            self.padres_box.pack_start(empty, False, False, 0)
        self.padres_box.show_all()
        self._update_padres_summary()

    def _on_padre_toggled(self, check: Gtk.CheckButton, padre: str) -> None:
        if check.get_active():
            self._selected_padres.add(padre)
        else:
            self._selected_padres.discard(padre)
        self._update_padres_summary()

    def _on_todos_toggled(self, *_args) -> None:
        all_parents = self.chk_todos.get_active()
        for check in self._padre_checks.values():
            check.set_sensitive(not all_parents)
        self._update_padres_summary()

    def _update_padres_summary(self) -> None:
        if self.chk_todos.get_active():
            self.padres_summary.set_text(f"Destino: todos ({len(self._negocios)} encontrados)")
        else:
            self.padres_summary.set_text(f"Destino: {len(self._selected_padres)} padre(s) seleccionado(s)")

    def _on_compile(self, *_args) -> None:
        if self._busy:
            return
        if self.repo is None or self.build_profile is None:
            self._set_notice("Selecciona el repositorio AidyC para compilar.", ok=False)
            return
        if not self.session.logged_in:
            self._set_notice("Conecta GitHub antes de iniciar la compilación.", ok=False)
            return
        version = self.version_entry.get_text().strip()
        linux = self.chk_linux.get_active()
        todos = self.chk_todos.get_active()
        parents = sorted(self._selected_padres)
        self._set_busy(True)
        self._set_notice("Revisando el espacio en GitHub…")
        profile = self.build_profile

        def check() -> None:
            try:
                report = storage_report(profile.owner, profile.slug)
            except Exception as exc:  # noqa: BLE001
                report = None
                GLib.idle_add(self._set_notice, f"No se pudo medir el espacio ({exc}); compilo igual.")
            if report is not None:
                GLib.idle_add(self._show_space, report)
            if report is None or report.fits_next:
                self._start_compile(version, linux, todos, parents)
            else:
                GLib.idle_add(self._ask_cleanup, report, (version, linux, todos, parents))

        threading.Thread(target=check, daemon=True).start()

    def _start_compile(self, version: str, linux: bool, todos: bool, parents: list[str], prefix: str = "") -> None:
        """Run from a worker thread."""
        GLib.idle_add(self._set_notice, "Validando el workflow e iniciando la compilación…")
        self._compile_prefix = prefix

        def work() -> None:
            try:
                result = compile_aidyc(
                    self.repo,
                    version,
                    padres=parents,
                    todos=todos,
                    linux=linux,
                    profile=self.build_profile,
                )
                GLib.idle_add(self._finish_compile, result, version, linux)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._finish_compile_error, str(exc))

        work()

    # --- Espacio de artifacts en GitHub ---------------------------------

    def _show_space(self, report: StorageReport) -> bool:
        self.space_label.set_text(report.summary())
        ctx = self.space_label.get_style_context()
        ctx.remove_class("ship-status-ok")
        ctx.remove_class("ship-status-bad")
        ctx.add_class("ship-status-ok" if report.fits_next else "ship-status-bad")
        return False

    def _on_check_space(self, *_args) -> None:
        if self._busy or self.build_profile is None:
            return
        if not self.session.logged_in:
            self._set_notice("Conecta GitHub para revisar el espacio.", ok=False)
            return
        self._set_busy(True)
        self._set_notice("Revisando el espacio en GitHub…")
        profile = self.build_profile

        def work() -> None:
            try:
                report = storage_report(profile.owner, profile.slug)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._finish_op_simple, False, f"No se pudo medir el espacio: {exc}")
                return
            GLib.idle_add(self._after_check_space, report)

        threading.Thread(target=work, daemon=True).start()

    def _after_check_space(self, report: StorageReport) -> bool:
        self._show_space(report)
        if report.fits_next:
            self._finish_op_simple(True, report.summary())
        else:
            self._ask_cleanup(report, None)
        return False

    def _finish_op_simple(self, ok: bool, detail: str) -> bool:
        self._set_busy(False)
        self._set_notice(detail, ok=ok)
        return False

    def _ask_cleanup(self, report: StorageReport, pending: tuple | None) -> bool:
        """Ask before deleting old artifacts. ``pending`` = compile args to run after."""
        plan = plan_cleanup(report)
        lines = [report.summary(), ""]
        if plan.to_delete:
            lines.append(plan.describe())
            lines.append("Las versiones publicadas (Releases) no se tocan: solo se borra la copia de respaldo.")
        else:
            lines.append("No hay artifacts viejos que se puedan borrar.")
        if report.errors:
            lines.append("")
            lines.append("Avisos: " + "; ".join(report.errors[:3]))
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text="No queda espacio en GitHub para otra compilación",
        )
        dialog.format_secondary_text("\n".join(lines))
        dialog.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        if pending is not None:
            dialog.add_button("Compilar igual", Gtk.ResponseType.NO)
        if plan.to_delete:
            label = "Borrar viejos y compilar" if pending is not None else "Borrar viejos"
            dialog.add_button(label, Gtk.ResponseType.YES)
            dialog.set_default_response(Gtk.ResponseType.YES)
        response = dialog.run()
        dialog.destroy()

        if response == Gtk.ResponseType.YES:
            self._set_notice(f"Borrando {len(plan.to_delete)} artifact(s) viejo(s)…")

            def work() -> None:
                deleted, errors = delete_artifacts(plan.to_delete)
                freed = sum(a.size for a in deleted) / MB
                msg = f"Borrados {len(deleted)} artifact(s) ({freed:.0f} MB). {RECALC_NOTE}"
                if errors:
                    msg += " Errores: " + "; ".join(errors[:3])
                after = StorageReport(report.owner, report.quota, report.next_size,
                                      [a for a in report.artifacts if a not in deleted])
                GLib.idle_add(self._show_space, after)
                if pending is not None:
                    self._start_compile(*pending, prefix=msg + " ")
                else:
                    GLib.idle_add(self._finish_op_simple, not errors, msg)

            threading.Thread(target=work, daemon=True).start()
        elif response == Gtk.ResponseType.NO and pending is not None:
            threading.Thread(target=self._start_compile, args=pending, daemon=True).start()
        else:
            self._finish_op_simple(False, "Compilación cancelada." if pending else report.summary())
        return False

    def _finish_compile(self, result, version: str, linux: bool) -> bool:
        self._set_busy(False)
        if result.ok:
            self.cfg.last_compile_version = version
            self.cfg.last_linux = linux
            save_config(self.cfg)
        prefix = getattr(self, "_compile_prefix", "")
        self._compile_prefix = ""
        self._set_notice(prefix + result.detail, ok=result.ok)
        if result.ok:
            self._notify(result.detail)
        return False

    def _finish_compile_error(self, message: str) -> bool:
        self._set_busy(False)
        self._set_notice(f"No se pudo iniciar la compilación: {message}", ok=False)
        return False

    def refresh_auth(self) -> None:
        def work() -> None:
            try:
                session = auth_status()
            except Exception as exc:  # noqa: BLE001 — show any auth probe failure in UI
                session = GitHubSession(logged_in=False, detail=str(exc))
            GLib.idle_add(self._apply_auth, session)

        threading.Thread(target=work, daemon=True).start()
        # Don't leave "Comprobando…" forever if gh hangs.
        GLib.timeout_add_seconds(8, self._auth_timeout)

    def _auth_timeout(self) -> bool:
        if self.auth_label.get_text() == "Comprobando GitHub…":
            self.auth_label.set_text("Sin respuesta de gh")
            self.btn_login.show()
            self.btn_logout.hide()
        return False

    def _apply_auth(self, session: GitHubSession) -> bool:
        self.session = session
        if session.logged_in:
            label = f"@{session.login}" if session.login else "GitHub conectado"
            self.auth_label.set_text(label)
            self.btn_login.hide()
            self.btn_logout.show()
            threading.Thread(target=setup_git_credentials, daemon=True).start()
        else:
            self.auth_label.set_text("Sin sesión de GitHub")
            self.btn_login.show()
            self.btn_logout.hide()
        return False

    def _on_login(self, *_args) -> None:
        """GitHub device login inside the window: no terminal needed."""
        dialog = Gtk.Dialog(title="Conectar GitHub", transient_for=self, modal=True)
        dialog.set_default_size(440, -1)
        box = dialog.get_content_area()
        box.set_spacing(12)
        box.set_border_width(18)

        intro = Gtk.Label(
            label="1. Copia este código.\n2. Pulsa «Abrir GitHub», pégalo y autoriza.\n"
            "AidyShip se conectará solo cuando termines."
        )
        intro.set_xalign(0)
        intro.set_line_wrap(True)
        box.pack_start(intro, False, False, 0)

        code_label = Gtk.Label()
        code_label.set_selectable(True)
        code_label.set_markup("<span size='xx-large' font_family='monospace'><b>…</b></span>")
        box.pack_start(code_label, False, False, 0)

        state_label = Gtk.Label(label="Pidiendo código a GitHub…")
        state_label.set_xalign(0)
        state_label.set_line_wrap(True)
        state_label.set_selectable(True)
        box.pack_start(state_label, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_copy = Gtk.Button(label="Copiar código")
        btn_open = Gtk.Button(label="Abrir GitHub")
        btn_open.get_style_context().add_class("suggested-action")
        btn_cancel = Gtk.Button(label="Cancelar")
        btn_copy.set_sensitive(False)
        btn_open.set_sensitive(False)
        buttons.pack_start(btn_copy, False, False, 0)
        buttons.pack_start(btn_open, False, False, 0)
        buttons.pack_end(btn_cancel, False, False, 0)
        box.pack_start(buttons, False, False, 0)

        current = {"code": "", "url": DEVICE_URL, "done": False}
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)

        def copy_code(*_a) -> None:
            if current["code"]:
                clipboard.set_text(current["code"], -1)
                state_label.set_text("Código copiado. Pégalo en la página de GitHub.")

        def open_github(*_a) -> None:
            copy_code()
            try:
                Gtk.show_uri_on_window(dialog, current["url"], Gdk.CURRENT_TIME)
            except GLib.Error:
                subprocess.Popen(["xdg-open", current["url"]], start_new_session=True)
            state_label.set_text("Esperando a que autorices en el navegador…")

        def show_code(code: str, url: str) -> bool:
            current["code"], current["url"] = code, url
            code_label.set_markup(
                f"<span size='xx-large' font_family='monospace'><b>{GLib.markup_escape_text(code)}</b></span>"
            )
            btn_copy.set_sensitive(True)
            btn_open.set_sensitive(True)
            state_label.set_text(f"Abre {url} y pega el código.")
            open_github()
            return False

        def finish(ok: bool, text: str) -> bool:
            current["done"] = True
            if ok:
                dialog.destroy()
                self._set_notice("GitHub conectado.", ok=True)
                self.refresh_auth()
            else:
                state_label.set_text(text)
                btn_copy.set_sensitive(False)
                btn_open.set_sensitive(False)
                btn_cancel.set_label("Cerrar")
            return False

        flow = DeviceLogin(
            on_code=lambda c, u: GLib.idle_add(show_code, c, u),
            on_done=lambda ok, t: GLib.idle_add(finish, ok, t),
        )

        def close(*_a) -> None:
            if not current["done"]:
                flow.cancel()
            dialog.destroy()

        btn_copy.connect("clicked", copy_code)
        btn_open.connect("clicked", open_github)
        btn_cancel.connect("clicked", close)
        dialog.connect("delete-event", lambda *_a: (close(), True)[1])
        dialog.show_all()

        ok, detail = flow.start()
        if not ok:
            finish(False, detail)

    def _poll_auth(self) -> bool:
        session = auth_status()
        self._apply_auth(session)
        if session.logged_in:
            self._set_notice(f"Conectado como @{session.login}", ok=True)
            self._auth_poll_id = 0
            return False
        return True

    def _on_logout(self, *_args) -> None:
        ok, detail = logout()
        self._set_notice(detail, ok=ok)
        self.refresh_auth()

    def _rebuild_favorites(self) -> None:
        for child in list(self.fav_list.get_children()):
            self.fav_list.remove(child)
        for path in self.cfg.favorites:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_start(8)
            box.set_margin_end(8)
            name = Path(path).name or path
            title = Gtk.Label(label=name)
            title.set_xalign(0)
            title.set_ellipsize(Pango.EllipsizeMode.END)
            title.set_markup(f"<b>{GLib.markup_escape_text(name)}</b>")
            sub = Gtk.Label(label=path)
            sub.set_xalign(0)
            sub.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            sub.get_style_context().add_class("ship-muted")
            box.pack_start(title, False, False, 0)
            box.pack_start(sub, False, False, 0)
            row.add(box)
            row._aidyship_path = path  # type: ignore[attr-defined]
            self.fav_list.add(row)
        self.fav_list.show_all()

    def _on_favorite_activated(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        path = getattr(row, "_aidyship_path", None)
        if path:
            self.open_repo(path)

    def _on_add_repo(self, *_args) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Elegir repositorio git",
            parent=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN,
            Gtk.ResponseType.OK,
        )
        if self.cfg.last_repo:
            dialog.set_current_folder(self.cfg.last_repo)
        response = dialog.run()
        chosen = dialog.get_filename() if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not chosen:
            return
        root = find_git_root(chosen)
        if root is None:
            self._set_notice("Esa carpeta no es un repositorio git.", ok=False)
            return
        self.cfg = add_favorite(self.cfg, root)
        self._rebuild_favorites()
        self.open_repo(root)

    def _on_remove_repo(self, *_args) -> None:
        row = self.fav_list.get_selected_row()
        if row is None:
            self._set_notice("Selecciona un favorito para quitar.")
            return
        path = getattr(row, "_aidyship_path", None)
        if not path:
            return
        self.cfg = remove_favorite(self.cfg, path)
        self._rebuild_favorites()
        if self.repo and str(self.repo) == path:
            self.repo = None
            self.deploy_profile = None
            self.build_profile = None
            self._set_deploy_buttons_visible(False)
            self._set_compile_visible(False)
            self.bar_target = None
            self._sync_bar_buttons()
            self.repo_meta.set_text("Elige o añade un repositorio")
            self._clear_files()
        self._set_notice("Favorito eliminado.")

    def open_repo(self, path: Path | str) -> None:
        root = find_git_root(path)
        if root is None:
            self._set_notice(f"No es un repo git: {path}", ok=False)
            return
        self.repo = root
        self.deploy_profile = detect_deploy_profile(root)
        self.build_profile = detect_build_profile(root)
        self._set_deploy_buttons_visible(bool(self.deploy_profile and self.deploy_profile.can_deploy))
        self._set_compile_visible(self.build_profile is not None)
        self.bar_target = bar_for(root)
        self._sync_bar_buttons()
        if self.build_profile is not None and not self._negocios:
            self._on_reload_padres()
        self.cfg.last_repo = str(root)
        if str(root) not in self.cfg.favorites:
            self.cfg = add_favorite(self.cfg, root)
            self._rebuild_favorites()
        else:
            save_config(self.cfg)
        self.refresh_repo()

    def refresh_repo(self) -> None:
        if self.repo is None:
            return
        repo = self.repo

        def work() -> None:
            status = repo_status(repo)
            GLib.idle_add(self._apply_status, status)

        self._set_notice("Consultando git…")
        threading.Thread(target=work, daemon=True).start()

    def _apply_status(self, status: RepoStatus) -> bool:
        self.status = status
        if not status.ok:
            self.repo_meta.set_text(status.error)
            self._clear_files()
            self._set_notice(status.error, ok=False)
            return False
        bits = [str(status.root), status.branch or "sin rama"]
        if status.upstream:
            bits.append(f"↑{status.ahead} ↓{status.behind} · {status.upstream}")
        bits.append(f"{len(status.files)} cambio(s)")
        if self.deploy_profile and self.deploy_profile.can_deploy:
            bits.append(f"deploy {self.deploy_profile.deploy_host}")
        if self.build_profile:
            bits.append(f"compilar {self.build_profile.slug}")
        self.repo_meta.set_text("  ·  ".join(bits))
        self._render_files(status.files)
        self._set_notice("Estado actualizado.", ok=True)
        return False

    def _clear_files(self) -> None:
        for child in list(self.files_box.get_children()):
            self.files_box.remove(child)
        self._file_checks.clear()
        self.diff_buffer.set_text("")

    def _render_files(self, files: list[ChangedFile]) -> None:
        self._clear_files()
        if not files:
            empty = Gtk.Label(label="Sin cambios locales")
            empty.set_xalign(0)
            empty.get_style_context().add_class("ship-muted")
            self.files_box.pack_start(empty, False, False, 0)
            self.files_box.show_all()
            return
        for item in files:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            check = Gtk.CheckButton()
            check.set_active(True)
            self._file_checks[item.path] = check
            label = Gtk.Label(label=f"{item.status}  {item.path}")
            label.set_xalign(0)
            label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            btn = Gtk.Button(label="Diff")
            btn.connect("clicked", self._on_diff, item.path)
            row.pack_start(check, False, False, 0)
            row.pack_start(label, True, True, 0)
            row.pack_start(btn, False, False, 0)
            self.files_box.pack_start(row, False, False, 0)
        self.files_box.show_all()

    def _set_all_checks(self, active: bool) -> None:
        for check in self._file_checks.values():
            check.set_active(active)

    def _selected_paths(self) -> list[str]:
        return [path for path, check in self._file_checks.items() if check.get_active()]

    def _on_diff(self, _btn: Gtk.Button, path: str) -> None:
        if self.repo is None:
            return
        repo = self.repo

        def work() -> None:
            text = short_diff(repo, path)
            GLib.idle_add(self.diff_buffer.set_text, text)

        self.diff_buffer.set_text(f"Cargando diff de {path}…")
        threading.Thread(target=work, daemon=True).start()

    def _run_commit(self, *, push_after: bool) -> None:
        if self._busy:
            return
        if self.repo is None:
            self._set_notice("Abre un repositorio primero.", ok=False)
            return
        if push_after and not self.session.logged_in:
            self._set_notice("Conecta GitHub antes de hacer push.", ok=False)
            return
        paths = self._selected_paths()
        message = self.message.get_text()
        repo = self.repo
        self._set_busy(True)
        self._set_notice("Preparando commit…")

        def work() -> None:
            ok, detail = stage_paths(repo, paths)
            if not ok:
                GLib.idle_add(self._finish_op, False, detail)
                return
            ok, detail = commit(repo, message)
            if not ok:
                GLib.idle_add(self._finish_op, False, detail)
                return
            if push_after:
                ok, detail = push(repo)
                GLib.idle_add(self._finish_op, ok, detail, True)
                return
            GLib.idle_add(self._finish_op, True, detail, True)

        threading.Thread(target=work, daemon=True).start()

    def _on_pull(self, *_args) -> None:
        if self._busy or self.repo is None:
            return
        if not self.session.logged_in:
            self._set_notice("Conecta GitHub antes de hacer pull.", ok=False)
            return
        repo = self.repo
        self._set_busy(True)
        self._set_notice("Haciendo pull…")

        def work() -> None:
            ok, detail = pull(repo)
            GLib.idle_add(self._finish_op, ok, detail, False)

        threading.Thread(target=work, daemon=True).start()

    def _run_publish(self, *, deploy: bool) -> None:
        if self._busy or self.repo is None:
            return
        if not self.session.logged_in:
            self._set_notice("Conecta GitHub antes de publicar.", ok=False)
            return
        if deploy and not (self.deploy_profile and self.deploy_profile.can_deploy):
            self._set_notice("Este repo no tiene deploy (AidyC-web).", ok=False)
            return
        message = self.message.get_text()
        paths = self._selected_paths()
        repo = self.repo
        profile = self.deploy_profile
        self._set_busy(True)
        self._set_notice("Publicando + deploy…" if deploy else "Publicando…")

        def work() -> None:
            result = publish_repo(
                repo,
                message,
                paths=paths,
                deploy=deploy,
                profile=profile,
            )
            ok = result.pushed and (result.deployed if deploy else True)
            GLib.idle_add(self._finish_op, ok, result.detail, result.committed)

        threading.Thread(target=work, daemon=True).start()

    def _on_deploy_only(self, *_args) -> None:
        if self._busy or self.repo is None:
            return
        if not (self.deploy_profile and self.deploy_profile.can_deploy):
            self._set_notice("Este repo no tiene deploy (AidyC-web).", ok=False)
            return
        repo = self.repo
        profile = self.deploy_profile
        self._set_busy(True)
        self._set_notice("Desplegando en PythonAnywhere…")

        def work() -> None:
            ok, detail = deploy_only(repo, profile=profile)
            GLib.idle_add(self._finish_op, ok, detail, False)

        threading.Thread(target=work, daemon=True).start()

    def _finish_op(self, ok: bool, detail: str, clear_message: bool = False) -> bool:
        self._set_busy(False)
        self._set_notice(detail, ok=ok)
        if ok and clear_message:
            self.message.set_text("")
        if ok:
            self.refresh_repo()
            self._notify(detail)
        return False

    def _notify(self, body: str) -> None:
        try:
            import subprocess

            subprocess.Popen(
                [
                    "notify-send",
                    "--app-name=AidyShip",
                    "--icon=aidyship",
                    "AidyShip",
                    body[:180] or "Listo",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


def run_ui() -> int:
    _install_style()
    apply_aidyship_branding()
    win = ShipWindow()
    win.show_all()
    # Hide logout until we know auth state.
    if not win.session.logged_in:
        win.btn_logout.hide()
    win._set_deploy_buttons_visible(bool(win.deploy_profile and win.deploy_profile.can_deploy))
    win._sync_bar_buttons()
    Gtk.main()
    return 0

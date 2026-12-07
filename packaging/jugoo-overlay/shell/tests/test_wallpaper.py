"""Desktop wallpaper install/copy and backend apply (mocked processes).

AidyCOS overlay version: copies are named ``current.<hash>.<ext>``.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from shell.settings.schema import settings_by_key
from shell.settings.wallpaper import (
    WallpaperService,
    current_installed_wallpaper,
    install_wallpaper,
)


class FakeProcess:
    def __init__(self, command, **_kwargs) -> None:
        self.command = list(command)
        self.pid = 4242
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout=None) -> int:
        return 0

    def kill(self) -> None:
        self.terminated = True


def _hyprctl_recorder(bucket: list[list[str]]):
    def runner(args: list[str]) -> subprocess.CompletedProcess[str]:
        bucket.append(list(args))
        return subprocess.CompletedProcess(["hyprctl", *args], 0, "", "")

    return runner


def test_install_wallpaper_copies_and_replaces(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    dest = tmp_path / "wallpapers"
    source = tmp_path / "nebula.jpg"
    source.write_bytes(b"jpeg-1")
    installed = install_wallpaper(source, dest)
    assert installed.name.startswith("current.") and installed.suffix == ".jpg"
    assert installed.read_bytes() == b"jpeg-1"
    assert current_installed_wallpaper(dest) == installed

    replacement = tmp_path / "orion.png"
    replacement.write_bytes(b"png-2")
    installed2 = install_wallpaper(replacement, dest)
    assert installed2.suffix == ".png"
    assert installed2.read_bytes() == b"png-2"
    assert not installed.exists()
    assert list(dest.glob("current.*")) == [installed2]


def test_same_extension_choice_gets_a_new_path(tmp_path: Path) -> None:
    """Switching between two JPGs must change the stored path (re-apply)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    dest = tmp_path / "wallpapers"
    first = tmp_path / "a.jpg"
    second = tmp_path / "b.jpg"
    first.write_bytes(b"jpeg-a")
    second.write_bytes(b"jpeg-b")
    installed_a = install_wallpaper(first, dest)
    installed_b = install_wallpaper(second, dest)
    assert installed_a != installed_b
    assert installed_b.read_bytes() == b"jpeg-b"
    assert list(dest.glob("current.*")) == [installed_b]
    # Re-applying the installed copy keeps it untouched.
    assert install_wallpaper(installed_b, dest) == installed_b
    assert installed_b.read_bytes() == b"jpeg-b"


def test_switch_starts_new_swaybg_before_stopping_old(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    first.write_bytes(b"png-a")
    second.write_bytes(b"png-b")
    events: list[str] = []
    started: list[FakeProcess] = []
    deferred: list = []

    def popen(command, **kwargs):
        process = FakeProcess(command, **kwargs)
        process.pid = 5000 + len(started)
        events.append(f"start {Path(command[2]).read_bytes().decode()}")
        started.append(process)
        return process

    service = WallpaperService(
        dest_dir=tmp_path / "wallpapers",
        pid_file=tmp_path / "wallpaper.pid",
        which=lambda name: "/usr/bin/swaybg" if name == "swaybg" else None,
        popen=popen,
        hyprctl=_hyprctl_recorder([]),
        defer=lambda _delay, callback: deferred.append(callback),
    )
    assert service.configure(path=str(first), fill="crop").active
    assert service.configure(path=str(second), fill="crop").active
    assert events == ["start png-a", "start png-b"]
    # The old swaybg is only retired after the new one is running.
    assert not started[0].terminated
    assert len(deferred) == 1
    deferred[0]()
    assert started[0].terminated
    assert not started[1].terminated
    assert (tmp_path / "wallpaper.pid").read_text().strip() == str(started[1].pid)


def test_install_wallpaper_rejects_unsupported_type(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = tmp_path / "notes.txt"
    source.write_text("nope", encoding="utf-8")
    try:
        install_wallpaper(source, tmp_path / "wallpapers")
    except ValueError as error:
        assert "unsupported wallpaper type" in str(error)
        return
    raise AssertionError("expected ValueError")


def test_apply_starts_swaybg_with_fill_mode(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    image = tmp_path / "bg.png"
    image.write_bytes(b"\x89PNG")
    started: list[FakeProcess] = []
    hypr: list[list[str]] = []

    def popen(command, **kwargs):
        process = FakeProcess(command, **kwargs)
        started.append(process)
        return process

    service = WallpaperService(
        dest_dir=tmp_path / "wallpapers",
        pid_file=tmp_path / "wallpaper.pid",
        which=lambda name: "/usr/bin/swaybg" if name == "swaybg" else None,
        popen=popen,
        hyprctl=_hyprctl_recorder(hypr),
    )
    status = service.configure(path=str(image), fill="fit")
    assert status.active
    assert status.backend == "swaybg"
    assert "fit" in status.message
    assert started[0].command[:2] == ["swaybg", "-i"]
    assert started[0].command[-2:] == ["-m", "fit"]
    assert ["keyword", "misc:disable_hyprland_logo", "true"] in hypr
    assert ["keyword", "misc:force_default_wallpaper", "0"] in hypr
    assert len(list((tmp_path / "wallpapers").glob("current.*.png"))) == 1


def test_apply_empty_path_stops_and_clears_copy(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    hypr: list[list[str]] = []
    dest = tmp_path / "wallpapers"
    dest.mkdir()
    leftover = dest / "current.jpg"
    leftover.write_bytes(b"old")

    service = WallpaperService(
        dest_dir=dest,
        pid_file=tmp_path / "wallpaper.pid",
        which=lambda name: "/usr/bin/swaybg" if name == "swaybg" else None,
        popen=FakeProcess,
        hyprctl=_hyprctl_recorder(hypr),
    )
    status = service.configure(path="", fill="crop")
    assert not status.active
    assert "Sin fondo" in status.message
    assert not leftover.exists()
    assert hypr == []


def test_apply_without_backend_keeps_copy(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    image = tmp_path / "bg.webp"
    image.write_bytes(b"RIFF")
    service = WallpaperService(
        dest_dir=tmp_path / "wallpapers",
        pid_file=tmp_path / "wallpaper.pid",
        which=lambda _name: None,
        popen=FakeProcess,
        hyprctl=_hyprctl_recorder([]),
    )
    status = service.configure(path=str(image), fill="crop")
    assert not status.active
    assert "swaybg" in status.message
    assert len(list((tmp_path / "wallpapers").glob("current.*.webp"))) == 1


def test_catalog_includes_desktop_wallpaper_keys() -> None:
    keys = settings_by_key()
    assert keys["escritorio.wallpaper_path"].category.value == "tema"
    assert keys["escritorio.wallpaper_fill"].choices[0][0] == "crop"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        test_install_wallpaper_copies_and_replaces(root / "copy")
        test_same_extension_choice_gets_a_new_path(root / "same-ext")
        test_switch_starts_new_swaybg_before_stopping_old(root / "swap")
        test_install_wallpaper_rejects_unsupported_type(root / "bad")
        test_apply_starts_swaybg_with_fill_mode(root / "swaybg")
        test_apply_empty_path_stops_and_clears_copy(root / "clear")
        test_apply_without_backend_keeps_copy(root / "missing")
    test_catalog_includes_desktop_wallpaper_keys()
    print("wallpaper OK")

"""
IRRSDK auto updater.

On startup, checks the latest IRRSDK release on GitHub. If it's newer than this one, downloads its
zip, checks it against the release's checksum (if it has one), and installs it over this copy.

The SDK's DLLs are in use while the game runs, so they can't be overwritten - but Windows does let
an in-use file be renamed. Files that can't be replaced are renamed to `<name>.old` and the new
file written in their place, so the update takes effect the next time the game starts. Leftover
`.old` files are cleaned up on the next start. If anything fails partway, everything already
replaced is put back.

Can be turned off with `auto_update = false` in the `[mod_manager]` section of `unrealsdk.toml`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import traceback
import zipfile
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path

import unrealsdk
from mods_base import MODS_DIR
from mods_base.mod_list import base_mod
from unrealsdk import logging

from .repos import http_get

_config = unrealsdk.config.get("mod_manager", {})

RELEASE_API_URL: str = _config.get(
    "update_api_url",
    "https://api.github.com/repos/nameonascreen/IRRSDK/releases/latest",
)
AUTO_UPDATE: bool = bool(_config.get("auto_update", True))

ASSET_PATTERN = re.compile(r"^IRRSDK-v?[\d.]+\.zip$", re.IGNORECASE)
# Only files under these folders of the release zip are installed
INSTALL_PREFIXES = ("Test_C/Binaries/Win64/", "sdk_mods/")
# Never touched, even if a release contains them
PROTECTED_PREFIXES = ("sdk_mods/settings/",)
OLD_SUFFIX = ".old"
# Moved-aside files from a previous update, and temp files from one that was interrupted
LEFTOVER_PATTERN = re.compile(r"\.irrsdk(\d*\.old|_new)$")

GAME_ROOT: Path = MODS_DIR.parent


class Status(Enum):
    IDLE = auto()
    CHECKING = auto()
    UP_TO_DATE = auto()
    DOWNLOADING = auto()
    INSTALLED = auto()
    FAILED = auto()
    DISABLED = auto()


class _State:
    status: Status = Status.IDLE
    latest: str | None = None
    error: str | None = None
    listeners: list[Callable[[], None]]

    def __init__(self) -> None:
        self.listeners = []


state = _State()
_lock = threading.Lock()


def version_tuple(version: str) -> tuple[int, ...]:
    """Turns "v1.2.3" into (1, 2, 3)."""
    return tuple(int(x) for x in re.findall(r"\d+", version)[:3])


def current_version() -> str:
    return str(base_mod.version)


def status_text() -> str | None:
    """A short line for the main menu, or None if there's nothing to say."""
    match state.status:
        case Status.DOWNLOADING:
            return f"Updating to {state.latest}..."
        case Status.INSTALLED:
            return f"{state.latest} installed - restart the game"
        case Status.FAILED:
            return "Update failed - see the console"
        case _:
            return None


def _set_status(status: Status) -> None:
    state.status = status
    for listener in list(state.listeners):
        try:
            listener()
        except Exception:  # noqa: BLE001
            logging.dev_warning(traceback.format_exc())


# region Cleanup


def cleanup_old_files() -> None:
    """Deletes files left behind by a previous update, now that they're no longer in use."""
    for folder in (GAME_ROOT / "Test_C" / "Binaries" / "Win64", MODS_DIR):
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.irrsdk*"):
            if not LEFTOVER_PATTERN.search(path.name):
                continue
            try:
                path.unlink()
            except OSError:
                pass


# endregion
# region Installing


def _old_path(target: Path) -> Path:
    base = target.with_name(target.name + f".irrsdk{OLD_SUFFIX}")
    if not base.exists():
        return base
    try:
        base.unlink()
        return base
    except OSError:
        # Still in use from an update that hasn't been restarted for yet
        for i in range(2, 100):
            alt = target.with_name(target.name + f".irrsdk{i}{OLD_SUFFIX}")
            if not alt.exists():
                return alt
    raise OSError(f"couldn't find a free name to move {target.name} out of the way")


def install_zip(zip_path: Path) -> int:
    """
    Installs a release zip over this copy of the SDK. Returns how many files were updated.

    All or nothing - if any file can't be written, everything is put back as it was.
    """
    # (target, moved-aside copy or None if the target is new)
    done: list[tuple[Path, Path | None]] = []
    count = 0
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if info.is_dir() or not name.startswith(INSTALL_PREFIXES):
                    continue
                if name.startswith(PROTECTED_PREFIXES) or ".." in Path(name).parts:
                    continue
                target = GAME_ROOT / name
                data = zf.read(info)
                if target.is_file() and target.read_bytes() == data:
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                temp = target.with_name(target.name + ".irrsdk_new")
                temp.write_bytes(data)

                moved: Path | None = None
                if target.exists():
                    try:
                        os.replace(temp, target)
                        # Overwritten in place - keep nothing to roll back to but the zip
                        done.append((target, None))
                        count += 1
                        continue
                    except PermissionError:
                        # In use (e.g. a loaded DLL) - move it aside instead
                        moved = _old_path(target)
                        os.replace(target, moved)
                os.replace(temp, target)
                done.append((target, moved))
                count += 1
    except Exception:
        # Put back everything we moved aside
        for target, moved in reversed(done):
            if moved is None:
                continue
            try:
                os.replace(moved, target)
            except OSError:
                pass
        raise
    return count


# endregion
# region Checking


def fetch_latest() -> dict[str, object]:
    raw = http_get(RELEASE_API_URL, accept="application/vnd.github+json")
    return json.loads(raw)


def check_and_update(force: bool = False) -> None:
    """Checks for a newer release, and installs it. Blocking - run it in a thread."""
    if not _lock.acquire(blocking=False):
        return
    try:
        if state.status == Status.INSTALLED:
            return
        if not AUTO_UPDATE and not force:
            _set_status(Status.DISABLED)
            return

        _set_status(Status.CHECKING)
        try:
            release = fetch_latest()
        except Exception as ex:  # noqa: BLE001
            # Offline, rate limited, etc. - not worth bothering anyone about
            logging.warning(f"[IRRSDK] Couldn't check for updates: {ex}")
            _set_status(Status.IDLE)
            return
        tag = str(release.get("tag_name", ""))
        if not tag or release.get("draft") or release.get("prerelease"):
            _set_status(Status.UP_TO_DATE)
            return
        if version_tuple(tag) <= version_tuple(current_version()):
            logging.misc(f"[IRRSDK] Up to date ({current_version()})")
            _set_status(Status.UP_TO_DATE)
            return

        assets = release.get("assets", [])
        assert isinstance(assets, list)
        zip_asset = next(
            (a for a in assets if ASSET_PATTERN.match(str(a.get("name", "")))),
            None,
        )
        if zip_asset is None:
            logging.warning(f"[IRRSDK] {tag} is out, but has no IRRSDK zip to update from")
            _set_status(Status.UP_TO_DATE)
            return
        sha_asset = next(
            (a for a in assets if str(a.get("name", "")) == f"{zip_asset['name']}.sha256"),
            None,
        )

        state.latest = tag
        logging.info(f"[IRRSDK] Updating from {current_version()} to {tag}...")
        _set_status(Status.DOWNLOADING)

        data = http_get(str(zip_asset["browser_download_url"]))
        if sha_asset is not None:
            expected = http_get(str(sha_asset["browser_download_url"])).decode().split()[0].lower()
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected:
                raise ValueError(f"download doesn't match its checksum ({actual} != {expected})")

        with tempfile.TemporaryDirectory(prefix="irrsdk_update_") as tmp:
            zip_path = Path(tmp) / str(zip_asset["name"])
            zip_path.write_bytes(data)
            count = install_zip(zip_path)

        logging.info(f"[IRRSDK] Installed {tag} ({count} files). Restart the game to finish.")
        _set_status(Status.INSTALLED)

    except Exception as ex:  # noqa: BLE001
        state.error = str(ex)
        logging.error(f"[IRRSDK] Update failed: {ex}")
        logging.dev_warning(traceback.format_exc())
        _set_status(Status.FAILED)
    finally:
        _lock.release()


def start(force: bool = False) -> None:
    threading.Thread(
        target=check_and_update,
        args=(force,),
        name="irrsdk_update",
        daemon=True,
    ).start()


def irrsdk_update_command(_line: str, _cmd_len: int) -> None:
    if state.status == Status.INSTALLED:
        logging.info(f"[IRRSDK] {state.latest} is already installed - restart the game to finish.")
        return
    logging.info(f"[IRRSDK] Checking for updates (current: {current_version()})...")
    start(force=True)


def register_commands() -> None:
    from unrealsdk.commands import add_command, remove_command  # noqa: PLC0415

    remove_command("irrsdk_update")
    add_command("irrsdk_update", irrsdk_update_command)


# endregion

cleanup_old_files()
register_commands()
start()

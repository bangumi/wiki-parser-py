"""pdm-backend build hook.

pdm-backend only packages the sources. When ``BGM_TV_WIKI_NATIVE=1`` the
``ast`` extension is compiled by meson (see meson.build); otherwise nothing is
compiled and pdm-backend emits a pure-Python wheel.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import sysconfig

from pdm.backend.hooks.base import Context
from pdm.backend.structures import FileMap


def _native_build() -> bool:
    return os.environ.get("BGM_TV_WIKI_NATIVE") == "1"


def _abi3_build() -> bool:
    return _native_build() and sys.version_info[:2] == (3, 10)


def pdm_build_initialize(context: Context) -> None:
    context.builder.config.build_config["is-purelib"] = not _native_build()
    if context.target == "wheel" and _abi3_build():
        context.builder.config_settings["--python-tag"] = "cp310"
        context.builder.config_settings["--py-limited-api"] = "abi3"


def pdm_build_update_files(context: Context, files: FileMap) -> None:
    if context.target != "wheel" or not _native_build():
        return

    # meson writes a whole build tree, which pdm-backend would pick up as
    # package data, so keep only the extension module it produced.
    meson_dir = context.build_dir / "meson"
    meson_dir.mkdir(parents=True, exist_ok=True)
    meson_setup = ["meson", "setup", str(meson_dir), str(context.root)]
    if _abi3_build():
        meson_setup.append("-Dabi3=true")
    subprocess.check_call(meson_setup)
    subprocess.check_call(["meson", "compile", "-C", str(meson_dir)])

    if _abi3_build():
        candidates = [
            path
            for path in meson_dir.iterdir()
            if path.is_file()
            and path.name.startswith("ast.")
            and path.suffix in {".so", ".pyd"}
        ]
        if len(candidates) != 1:
            raise RuntimeError(f"unexpected abi3 extension candidates: {candidates}")
        extension_path = candidates[0]
    else:
        extension_path = meson_dir / f"ast{sysconfig.get_config_var('EXT_SUFFIX')}"

    package_dir = context.build_dir / "bgm_tv_wiki"
    package_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(extension_path, package_dir / extension_path.name)
    shutil.rmtree(meson_dir)

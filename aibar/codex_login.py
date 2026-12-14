"""Вход через установленный Codex CLI с отдельным каталогом для каждой карточки."""

import os
import shutil
import subprocess
from pathlib import Path


def login_home(second: bool) -> Path:
    from . import config

    return config.CONFIG_DIR / ("codex-2" if second else "codex-1")


def start_login(second: bool):
    binary = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not binary:
        raise FileNotFoundError("Codex CLI")
    home = login_home(second)
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, CODEX_HOME=str(home))
    return subprocess.Popen(
        [binary, "login", "-c", 'cli_auth_credentials_store="file"'],
        env=env, cwd=home, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )

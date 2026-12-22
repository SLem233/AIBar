"""Снимок загрузки Linux через системный клиент OpenSSH."""

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

WINDOWS = sys.platform == "win32"
COMMAND = (
    "head -n 1 /proc/stat; sleep 1; head -n 1 /proc/stat; "
    "grep -E '^(MemTotal|MemAvailable):' /proc/meminfo; "
    "printf 'DiskRoot: '; LC_ALL=C df -P / | awk 'NR==2 {print $5}'"
)


@dataclass(frozen=True)
class Reading:
    status: str
    cpu: int | None = None
    ram: int | None = None
    disk: int | None = None


def parse_metrics(text: str) -> Reading:
    # guest и guest_nice уже включены в user и nice.
    samples = []
    for line in text.splitlines():
        fields = line.split()
        if fields[:1] == ["cpu"] and len(fields) >= 9 and all(x.isdecimal() for x in fields[1:9]):
            counts = list(map(int, fields[1:9]))
            samples.append((sum(counts), counts[3] + counts[4]))
    cpu = ram = None
    if len(samples) == 2:
        total = samples[1][0] - samples[0][0]
        idle = samples[1][1] - samples[0][1]
        if total > 0 and 0 <= idle <= total:
            cpu = round(100 * (total - idle) / total)
    memory = dict(re.findall(r"(?m)^(MemTotal|MemAvailable):\s+(\d+)\s+kB", text))
    total = int(memory.get("MemTotal", 0))
    available = int(memory.get("MemAvailable", -1))
    if total and 0 <= available <= total:
        ram = round(100 * (total - available) / total)
    match = re.search(r"(?m)^DiskRoot:[ \t]*(\d{1,3})%[ \t\r]*$", text)
    disk = int(match[1]) if match and int(match[1]) <= 100 else None
    return Reading("OK", cpu, ram, disk)


def probe(ip: str, profile: dict) -> Reading:
    # На OpenSSH_for_Windows 8.1 подключение может занимать весь ConnectTimeout
    # даже при успешном ответе. Время сеанса ограничиваем снаружи.
    connect_timeout = 0 if WINDOWS else 5
    args = [
        "ssh", "-nT", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={connect_timeout}",
        "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
        "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes",
        "-o", "PreferredAuthentications=publickey",
    ]
    if profile.get("user"):
        args.extend(["-l", profile["user"]])
    if profile.get("port"):
        args.extend(["-p", str(profile["port"])])
    if profile.get("identity"):
        args.extend(["-o", "IdentitiesOnly=yes", "-i", str(Path(profile["identity"]).expanduser())])
    for _ in range(2):
        try:
            result = subprocess.run(
                [*args, ip, COMMAND], capture_output=True, timeout=15,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            continue
        except OSError:
            return Reading("SSH")
        if result.returncode == 0:
            return parse_metrics(result.stdout)
        error = result.stderr.lower()
        if "timed out" not in error:
            return _failure(error)
    return Reading("Down")


def _failure(error: str) -> Reading:
    if "host key" in error or "host identification has changed" in error:
        return Reading("Ключ")
    if "permission denied" in error:
        return Reading("Вход")
    if any(reason in error for reason in ("refused", "unreachable", "no route")):
        return Reading("Down")
    return Reading("SSH")

"""Снятие показаний Linux за один сеанс OpenSSH."""

import subprocess
from types import SimpleNamespace

import pytest

from aibar.vps_ssh import Reading, parse_metrics, probe

STATS = """banner
cpu  100 20 30 1000 10 0 0 0 5 2
cpu  120 20 35 1070 15 0 0 0 8 4
MemTotal:    4000 kB
MemFree:       30 kB
MemAvailable: 800 kB
"""


def test_sample_ignores_guest_and_counts_iowait_as_idle():
    assert parse_metrics(STATS) == Reading("OK", 25, 80)
    assert parse_metrics(STATS.replace("MemAvailable", "Other")) == Reading("OK", 25, None)
    assert parse_metrics(STATS.replace("cpu  120", "xxx")) == Reading("OK", None, 80)
    assert parse_metrics("cpu  1\ncpu  1\nMemTotal: 0 kB\n") == Reading("OK")


def test_probe_strict_non_interactive_read_only(monkeypatch):
    def run(args, **options):
        assert args[0] == "ssh"
        assert "StrictHostKeyChecking=yes" in args and "BatchMode=yes" in args
        assert args[args.index("-l") + 1] == "reader"
        assert args[args.index("-p") + 1] == "2222"
        assert args[args.index("-i") + 1].endswith("test_id")
        assert args[-2] == "192.0.2.1"
        assert "/proc/stat" in args[-1] and "/proc/meminfo" in args[-1]
        assert not options.get("shell") and options["timeout"] <= 15
        return SimpleNamespace(returncode=0, stdout=STATS, stderr="")
    monkeypatch.setattr(subprocess, "run", run)
    profile = {"user": "reader", "identity": "~/.ssh/test_id", "port": 2222}
    assert probe("192.0.2.1", profile) == Reading("OK", 25, 80)


@pytest.mark.parametrize("error,status", [
    ("Permission denied (publickey).", "Вход"),
    ("Host key verification failed.", "Ключ"),
    ("Connection timed out", "Down"),
    ("Connection refused", "Down"),
    ("Other failure", "SSH"),
    (OSError(), "SSH"),
    (subprocess.TimeoutExpired("ssh", 12), "Down"),
])
def test_failure_classification_without_exposing_raw_errors(monkeypatch, error, status):
    def run(*args, **kwargs):
        if isinstance(error, Exception):
            raise error
        return SimpleNamespace(returncode=255, stderr=error, stdout="")
    monkeypatch.setattr(subprocess, "run", run)
    assert probe("192.0.2.1", {}) == Reading(status)

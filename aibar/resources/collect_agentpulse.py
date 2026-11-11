"""Запускается Python установленного AgentPulse, в том числе из собранного AIBar."""

import sys
from dataclasses import replace
from pathlib import Path

from agentpulse import service

sys.stdout.reconfigure(encoding="utf-8")
cfg, registry = service.load_app(Path(sys.argv[2]) if sys.argv[2] else None)
cfg = replace(cfg, ledger_db=Path(sys.argv[1]))
with service.open_ledger(cfg) as ledger:
    service.collect_all(cfg, registry, ledger)

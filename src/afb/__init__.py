"""AI-Fabric-Bench: ECMP collisions and late congestion control on a small AI fabric.

This module is imported inside the lab containers, so it stays standard library only.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "runs"


class LabNotReady(RuntimeError):
    """The lab is not deployed, or one of its containers is missing (check exit code 2)."""

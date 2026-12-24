"""Run a phase's checks and print one PASS, FAIL or INFO line per item.

Adapted from Routing-Lab-as-Code verify/report.py, commit
5c5ff3c7fd1d42038e2679770b93d73418903764. Kept: the Result shape and the pass
count. Changed: a flat `PASS <id>: <detail>` line format, INFO lines that are
never counted, and the runner that maps outcomes to exit codes. Dropped: the
Markdown and JSON renderers.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from afb import LabNotReady

# A check returns (verdict, detail). The verdict None means INFO: printed, not counted.
Check = tuple[str, Callable[[], tuple[bool | None, str]]]


@dataclass
class Result:
    id: str
    passed: bool | None
    detail: str

    def line(self) -> str:
        mark = "INFO" if self.passed is None else "PASS" if self.passed else "FAIL"
        return f"{mark} {self.id}: {' '.join(self.detail.split())}"


def run_checks(name: str, checks: Sequence[Check]) -> int:
    """Run every check, print the report and return the exit code: 0 pass, 1 fail, 2 no lab."""
    results: list[Result] = []
    ready = True
    for check_id, fn in checks:
        try:
            result = Result(check_id, *fn())
        except LabNotReady as exc:
            result, ready = Result(check_id, False, f"lab not ready: {exc}"), False
        except Exception as exc:
            result = Result(check_id, False, f"{type(exc).__name__}: {exc}")
        results.append(result)
        print(result.line(), flush=True)
        if not ready:
            break

    counted = [r for r in results if r.passed is not None]
    passed = sum(1 for r in counted if r.passed)
    ok = bool(counted) and passed == len(counted)
    print(f"check-{name}: {'PASS' if ok else 'FAIL'} ({passed}/{len(counted)})", flush=True)
    return 0 if ok else 1 if ready else 2

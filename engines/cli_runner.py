"""Shared execution path for the subprocess-backed engines.

AutoRemesher and QuadriFlow both drive a bundled executable: resolve it
inside ``bin/<engine>/`` under the integrity trust model, run it in a
temporary work directory, and turn its exit code into a
``RetopoResult``. Both used to carry their own copy of that logic, so a
change to the trust model or the timeout handling had to be made twice.

This module holds the single copy. It imports nothing from Blender, so
the pure-Python tests can load it without ``bpy``.

Trust model (unchanged, see :mod:`utils.integrity`):

* An explicit path from the addon preferences is honoured **only** when,
  after resolution, it lies inside the engine's own bundled directory,
  and the whole directory passes integrity verification. A copy outside
  it could load its DLL dependencies from the system ``PATH``, so it is
  never trusted.
* Otherwise the bundled binary in ``bin/<engine>/`` is used.
* The system ``PATH`` is never searched.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from ..utils import integrity
from ..utils.logger import logger


@dataclass(frozen=True)
class CliEngineSpec:
    """Everything that differs between the two subprocess engines.

    The resolution, integrity, and process-running logic is identical;
    only the directory name, the candidate executable names, the label
    used in log and error messages, and the hard timeout differ.

    ``timeout_seconds`` stays here rather than in a ``SettingSpec``:
    putting it in the engine settings would add a user-visible numeric
    field to the panel, which is a behaviour change. It is still a single
    named value per engine instead of a bare literal at the call site.
    """

    bin_subdir: str
    exe_names: Sequence[str]
    label: str
    timeout_seconds: int

    @property
    def bundled_rel_key_prefix(self) -> str:
        return f"bin/{self.bin_subdir}/"

    def bundled_rel_key(self, name: str) -> str:
        return f"{self.bundled_rel_key_prefix}{name}"


def bundled_dir(spec: CliEngineSpec) -> str:
    """Absolute path of the engine's bundled binary directory."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "bin", spec.bin_subdir)


def is_inside(path: str, directory: str) -> bool:
    try:
        p = os.path.normcase(os.path.abspath(path))
        d = os.path.normcase(os.path.abspath(directory))
        return os.path.commonpath([p, d]) == d
    except Exception:
        return False


def _integrity_failed(name: str) -> str:
    return f"内置二进制完整性校验失败，已拒绝加载：{name}"


def resolve_checked(
    spec: CliEngineSpec,
    explicit: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve the executable, enforcing the integrity trust model.

    Returns ``(path, error)``. ``path`` is ``None`` when no trusted
    executable could be resolved; ``error`` then holds a Chinese message
    (``None`` for the plain "not found" case).

    ``explicit`` exists because engines run on a background worker thread,
    where touching ``bpy.context`` is unsafe: the operator reads the
    preference on the main thread and passes it in.
    """
    bin_dir = bundled_dir(spec)

    if explicit:
        candidate = os.path.abspath(explicit.strip())
        if os.path.isfile(candidate) and is_inside(candidate, bin_dir):
            if not integrity.verify_file(candidate):
                return None, _integrity_failed(os.path.basename(candidate))
            ok, failed = integrity.verify_tree(bin_dir)
            if not ok:
                return None, _integrity_failed(os.path.basename(failed))
            return candidate, None
        logger.warning(
            "%s: 忽略内置目录之外的偏好路径：%s", spec.label, candidate)

    for name in spec.exe_names:
        candidate = os.path.join(bin_dir, name)
        if os.path.isfile(candidate):
            if not integrity.verify(candidate, spec.bundled_rel_key(name)):
                return None, _integrity_failed(name)
            ok, failed = integrity.verify_tree(bin_dir)
            if not ok:
                return None, _integrity_failed(os.path.basename(failed))
            return candidate, None
    return None, None


def resolve_exe(
    spec: CliEngineSpec, explicit: Optional[str] = None,
) -> Optional[str]:
    """Resolve the executable path (see :func:`resolve_checked`)."""
    return resolve_checked(spec, explicit)[0]


@dataclass
class CliRun:
    """Outcome of one subprocess invocation."""

    returncode: int
    output: bytes
    elapsed: float

    def tail(self, limit: int = 800) -> str:
        return (self.output or b"").decode("utf-8", "replace")[-limit:]


def run_command(
    spec: CliEngineSpec,
    cmd: List[str],
    cwd: str,
) -> CliRun:
    """Run ``cmd`` and report its exit status.

    Raises ``subprocess.TimeoutExpired`` on the engine's hard timeout so
    the caller maps it to ``ErrorKind.TIMEOUT`` exactly as before.
    """
    logger.info("%s: %s", spec.label, " ".join(cmd))
    started = time.time()
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=spec.timeout_seconds,
        check=False,
        cwd=cwd,
    )
    elapsed = time.time() - started
    logger.info("%s finished in %.2fs (rc=%d)", spec.label, elapsed,
                proc.returncode)
    return CliRun(returncode=proc.returncode, output=proc.stdout,
                  elapsed=elapsed)


def timeout_message(spec: CliEngineSpec) -> str:
    return f"{spec.label} 超时（>{spec.timeout_seconds}s）"


def exit_code_message(spec: CliEngineSpec, returncode: int) -> str:
    return f"{spec.label} 执行失败（退出码 {returncode}）"

"""QuadriFlow engine — CLI wrapper around the QuadriFlow executable.

QuadriFlow (hjwdzh/QuadriFlow, MIT) is a scalable field-aligned
quadrangulation method. It ships as a standalone executable, so this
engine drives it as a subprocess:

    quadriflow -i in.obj -o out.obj -f <faces>
               [-sharp] [-boundary] [-adaptive] [-mcf] [-sat] [-seed N]

The recommended invocation documented in the README is
``quadriflow -i input.obj -o output.obj -f [resolution]``, with ``-mcf``
offered as an alternative mode. All other switches default to ``0`` in
``src/parametrizer.hpp``, which is what the UI shows by default.

Runs on a background worker thread (no ``bpy`` access) and never raises:
failures land in ``result.error_message``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional

from ..utils.logger import logger
from ..utils.mesh_io import MeshData, obj_to_mesh_data
from . import cli_runner
from .base import (CancelRequested, ErrorKind, RemeshEngine, SettingSpec,
                     register_engine)
from .evaluation import RetopoResult, compute_silhouette_error
from .obj_io import write_obj

_CLI = cli_runner.CliEngineSpec(
    bin_subdir="quadriflow",
    exe_names=("quadriflow.exe", "quadriflow"),
    label="QuadriFlow",
    timeout_seconds=1800,
)


def _bundled_dir() -> str:
    """Directory of the executable bundled with the addon."""
    return cli_runner.bundled_dir(_CLI)


def resolve_exe(explicit: Optional[str] = None) -> Optional[str]:
    """Resolve the executable (see cli_runner.resolve_checked)."""
    return cli_runner.resolve_exe(_CLI, explicit)


@register_engine
class QuadriFlowEngine(RemeshEngine):
    """QuadriFlow — scalable field-aligned quadrangulation."""

    id = "quadriflow"
    label = "QuadriFlow · 全局参数化"
    description = ("QuadriFlow (MIT, SIGGRAPH 2020)：先解方向场，再做全局参数化（global "
                   "parametrisation）与量化，布线均匀，可扩展到高面数")

    settings = (
        SettingSpec(
            key="qf_preserve_sharp",
            label="保留锐边",
            kind="bool",
            default=False,
            description="-sharp：保留输入网格的锐利特征边（上游默认关闭）",
            source="parametrizer.hpp flag_preserve_sharp=0",
        ),
        SettingSpec(
            key="qf_preserve_boundary",
            label="保留边界",
            kind="bool",
            default=False,
            description="-boundary：为开放边界添加约束（上游默认关闭）",
            source="parametrizer.hpp flag_preserve_boundary=0",
        ),
        SettingSpec(
            key="qf_adaptive_scale",
            label="自适应尺度",
            kind="bool",
            default=False,
            description="-adaptive：允许尺度随曲率自适应（上游默认关闭）",
            source="parametrizer.hpp flag_adaptive_scale=0",
        ),
        SettingSpec(
            key="qf_minimum_cost_flow",
            label="最小费用流模式",
            kind="bool",
            default=False,
            description="-mcf：改用最小费用流求解整数约束，README 推荐的替代模式",
            source="README 推荐用法 / parametrizer.hpp 默认 0",
        ),
        SettingSpec(
            key="qf_aggressive_sat",
            label="激进 SAT 求解",
            kind="bool",
            default=False,
            description="-sat：更激进的 SAT 求解（上游默认关闭）",
            source="parametrizer.hpp flag_aggresive_sat=0",
            advanced=True,
        ),
        SettingSpec(
            key="qf_seed",
            label="随机种子",
            kind="int",
            default=0,
            min=0,
            soft_max=100000,
            description="-seed：固定随机种子以获得可复现结果（0 表示由程序决定）",
            source="main.cpp -seed",
            advanced=True,
        ),
    )

    # ------------------------------------------------------------------
    # capability
    # ------------------------------------------------------------------

    @staticmethod
    def is_available() -> bool:
        # Presence only — integrity is enforced on the execution path
        # (resolve_exe), so the panel does not re-hash large binaries on
        # every redraw.
        bin_dir = _bundled_dir()
        return any(
            os.path.isfile(os.path.join(bin_dir, name))
            for name in _CLI.exe_names
        )

    @staticmethod
    def unavailable_hint() -> str:
        return ("QuadriFlow not found. Place quadriflow.exe in the addon's "
                "bin/quadriflow/ directory and try again.")

    # ------------------------------------------------------------------
    # execution
    # ------------------------------------------------------------------

    @staticmethod
    def run(
        input_mesh: MeshData,
        target_face_count: int,
        settings: Optional[Dict[str, Any]] = None,
        progress_callback: Optional[Callable[[str, float], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> RetopoResult:
        result = RetopoResult()
        started = time.time()

        def report(step: str, pct: float) -> None:
            if progress_callback:
                progress_callback(step, pct)

        def cancelled() -> bool:
            return bool(cancel_check and cancel_check())

        workdir: Optional[str] = None
        try:
            exe, resolve_err = cli_runner.resolve_checked(
                _CLI,
                (settings or {}).get("exe_path"))
            if exe is None:
                result.error_kind = ErrorKind.EXECUTABLE_MISSING
                result.error_message = (
                    resolve_err or QuadriFlowEngine.unavailable_hint()
                )
                logger.error(result.error_message)
                return result

            result.input_vert_count = input_mesh.n_verts
            result.input_face_count = input_mesh.n_faces

            report("Exporting mesh...", 10.0)
            workdir = tempfile.mkdtemp(prefix="autotopo_quadriflow_")
            in_path = os.path.join(workdir, "input.obj")
            out_path = os.path.join(workdir, "output.obj")
            write_obj(in_path, input_mesh.vertices, input_mesh.faces)

            if cancelled():
                raise CancelRequested()

            report("Running QuadriFlow...", 40.0)
            cmd: List[str] = [
                exe,
                "-i", in_path,
                "-o", out_path,
                "-f", str(max(int(target_face_count), 1)),
            ]
            if bool(QuadriFlowEngine.resolve("qf_preserve_sharp", settings)):
                cmd.append("-sharp")
            if bool(QuadriFlowEngine.resolve("qf_preserve_boundary", settings)):
                cmd.append("-boundary")
            if bool(QuadriFlowEngine.resolve("qf_adaptive_scale", settings)):
                cmd.append("-adaptive")
            if bool(QuadriFlowEngine.resolve("qf_minimum_cost_flow", settings)):
                cmd.append("-mcf")
            if bool(QuadriFlowEngine.resolve("qf_aggressive_sat", settings)):
                cmd.append("-sat")
            seed = int(QuadriFlowEngine.resolve("qf_seed", settings) or 0)
            if seed:
                cmd += ["-seed", str(seed)]

            run = cli_runner.run_command(_CLI, cmd, workdir)

            if run.returncode != 0:
                tail = run.tail()
                result.error_kind = ErrorKind.ENGINE_EXIT_CODE
                result.error_message = cli_runner.exit_code_message(
                    _CLI, run.returncode)
                logger.error("%s\n%s", result.error_message, tail)
                return result

            if not os.path.isfile(out_path):
                result.error_kind = ErrorKind.NO_OUTPUT
                result.error_message = "QuadriFlow 未生成输出文件"
                logger.error(result.error_message)
                return result

            if cancelled():
                raise CancelRequested()

            report("Reading result...", 80.0)
            output_mesh = obj_to_mesh_data(out_path)
            if not output_mesh.validate():
                result.error_kind = ErrorKind.NO_OUTPUT
                result.error_message = "QuadriFlow 输出网格无效"
                logger.error(result.error_message)
                return result

            result.output_mesh = output_mesh
            result.output_vert_count = output_mesh.n_verts
            result.output_face_count = output_mesh.n_faces

            quad_faces = getattr(output_mesh, "_quad_faces", []) or []
            tri_faces = getattr(output_mesh, "_tri_faces", []) or []
            result.output_quad_count = len(quad_faces)
            result.output_tri_count = len(tri_faces)
            total = len(quad_faces) + len(tri_faces)
            result.triangle_ratio = len(tri_faces) / max(total, 1)
            result.patch_count = 1

            try:
                result.silhouette_error = compute_silhouette_error(
                    output_mesh, input_mesh
                )
            except Exception as e:  # pragma: no cover - diagnostic only
                logger.warning("Silhouette error computation failed: %s", e)
                result.silhouette_error = 0.0

            report("Done", 100.0)
            result.success = True
            logger.info(
                "QuadriFlow: %d faces (%d quads, %d tris)",
                result.output_face_count,
                result.output_quad_count,
                result.output_tri_count,
            )

        except CancelRequested:
            result.success = False
            result.error_kind = ErrorKind.CANCELLED
            result.error_message = "用户取消"
        except InterruptedError as e:
            result.success = False
            result.error_kind = ErrorKind.CANCELLED
            result.error_message = str(e)
        except subprocess.TimeoutExpired:
            result.success = False
            result.error_kind = ErrorKind.TIMEOUT
            result.error_message = cli_runner.timeout_message(_CLI)
            logger.error(result.error_message)
        except Exception as e:
            import traceback

            result.success = False
            result.error_kind = ErrorKind.UNKNOWN
            result.error_message = f"{type(e).__name__}: {e}"
            logger.error("QuadriFlow engine failed:\n%s",
                         traceback.format_exc())
        finally:
            result.time_total = time.time() - started
            if workdir:
                shutil.rmtree(workdir, ignore_errors=True)

        return result

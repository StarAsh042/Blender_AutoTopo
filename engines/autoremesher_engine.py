"""AutoRemesher engine — CLI wrapper around the AutoRemesher executable.

AutoRemesher (huxingyi/autoremesher, MIT) converts a dense triangle mesh
into a clean quad mesh. It ships as a standalone executable, so this
engine drives it as a subprocess:

    autoremesher -i in.obj -o out.obj --target-quads N
                 [--edge-scaling F] [--sharp-edge DEG]
                 [--smooth-normal DEG] [--adaptivity V] [--anisotropy V]
                 [--report stats.txt]

Defaults and ranges below are taken verbatim from ``autoremesher --help``
(v1.2.0), so the UI exposes exactly the options the tool documents.

Runs on a background worker thread (no ``bpy`` access), and never raises:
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
    bin_subdir="autoremesher",
    exe_names=("autoremesher.exe", "autoremesher"),
    label="AutoRemesher",
    # AutoRemesher is fast (<2s for typical budgets); the timeout mainly
    # guards against a wedged child process.
    timeout_seconds=900,
)


def _bundled_dir() -> str:
    """Directory of the executable bundled with the addon."""
    return cli_runner.bundled_dir(_CLI)


def resolve_exe(explicit: Optional[str] = None) -> Optional[str]:
    """Resolve the executable (see cli_runner.resolve_checked)."""
    return cli_runner.resolve_exe(_CLI, explicit)


def _parse_report(path: str) -> Dict[str, Any]:
    """Parse AutoRemesher's ``--report`` output into numbers."""
    out: Dict[str, Any] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                value = value.strip()
                if not value:
                    continue
                key = key.strip()
                try:
                    out[key] = int(value)
                except ValueError:
                    try:
                        out[key] = float(value)
                    except ValueError:
                        out[key] = value
    except Exception:
        pass
    return out


@register_engine
class AutoRemesherEngine(RemeshEngine):
    """AutoRemesher — isotropically remesh, parametrise, extract quads.

    Produces a near-pure quad mesh (measured 1739 quads / 2 non-quads on a
    2000-quad budget) and is roughly an order of magnitude faster than the
    QuadWild path, because it does not run an ILP quadrangulation.
    """

    id = "autoremesher"
    label = "AutoRemesher · 等向重网格"
    description = ("AutoRemesher (MIT)：各向同性重网格（isotropic remeshing）后做参数化，"
                   "再按参数域提取四边面。四边面比例高，布线规整且各面接近等大")
    # The panel's shared sharp_angle_threshold applies here too; see the
    # convention conversion where --sharp-edge is built.
    shared_props = ("sharp_angle_threshold",)

    settings = (
        SettingSpec(
            key="ar_edge_scaling",
            label="边长缩放",
            kind="float",
            default=1.0,
            min=1.0,
            max=4.0,
            precision=2,
            description="全局边长缩放系数。大于 1 使四边面更稀疏（默认 1.0）",
            source="AutoRemesher --help 默认值",
        ),
        SettingSpec(
            key="ar_smooth_normal",
            label="平滑法线角度",
            kind="float",
            default=0.0,
            min=0.0,
            max=180.0,
            precision=1,
            unit="°",
            description="小于该角度时法线平滑着色；0 表示不平滑（默认 0）",
            source="AutoRemesher --help 默认值",
        ),
        SettingSpec(
            key="ar_adaptivity",
            label="自适应密度",
            kind="float",
            default=0.5,
            min=0.0,
            max=1.0,
            precision=2,
            description="按曲率分配面数：1 为完全自适应，0 为均匀（默认 0.5）",
            source="实测扫参：1.0 会把耳朵与眼部压塌成光滑轮廓，0.5 保住形状",
        ),
        SettingSpec(
            key="ar_anisotropy",
            label="各向异性拉伸",
            kind="float",
            default=1.0,
            min=0.0,
            max=1.0,
            precision=2,
            description="沿曲率方向拉长四边面：1 为允许拉伸，0 为保持方正（默认 1.0）",
            source="AutoRemesher --help 默认值",
        ),
        SettingSpec(
            key="ar_write_report",
            label="输出统计报告",
            kind="bool",
            default=False,
            description="额外让 AutoRemesher 写一份统计文件（四边面/非四边面/顶点/耗时）",
            source="AutoRemesher --report",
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
        return ("AutoRemesher not found. Place autoremesher.exe in the addon's "
                "bin/autoremesher/ directory and try again.")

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
                (settings or {}).get("exe_path")  # set by the operator
            )
            if exe is None:
                result.error_kind = ErrorKind.EXECUTABLE_MISSING
                result.error_message = (
                    resolve_err or AutoRemesherEngine.unavailable_hint()
                )
                logger.error(result.error_message)
                return result

            result.input_vert_count = input_mesh.n_verts
            result.input_face_count = input_mesh.n_faces

            report("Exporting mesh...", 10.0)
            workdir = tempfile.mkdtemp(prefix="autotopo_autoremesher_")
            in_path = os.path.join(workdir, "input.obj")
            out_path = os.path.join(workdir, "output.obj")
            write_obj(in_path, input_mesh.vertices, input_mesh.faces)

            if cancelled():
                raise CancelRequested()

            report("Running AutoRemesher...", 40.0)
            cmd: List[str] = [
                exe,
                "-i", in_path,
                "-o", out_path,
                "--target-quads", str(max(int(target_face_count), 1)),
            ]
            cmd += ["--edge-scaling",
                    repr(float(AutoRemesherEngine.resolve(
                        "ar_edge_scaling", settings)))]
            # The UI's shared sharp_angle_threshold follows the
            # interior-dihedral convention (flat = 180, sharp = small).
            # AutoRemesher's --sharp-edge takes the deviation of the face
            # normal from the smooth normal (flat = 0), so it needs the
            # complement. At the old default of 90 the two conventions
            # coincided exactly (180 - 90 = 90), which is why the missing
            # conversion went unseen until the default moved to 145.
            ui_angle = float((settings or {}).get(
                "sharp_angle_threshold", 90.0))
            # The binary documents 30.0-180.0 and misbehaves below it
            # (0.0 makes a 1200-quad request return 22k faces), so clamp.
            sharp_angle = min(max(180.0 - ui_angle, 30.0), 180.0)
            cmd += ["--sharp-edge", repr(sharp_angle)]
            cmd += ["--smooth-normal",
                    repr(float(AutoRemesherEngine.resolve(
                        "ar_smooth_normal", settings)))]
            cmd += ["--adaptivity",
                    repr(float(AutoRemesherEngine.resolve(
                        "ar_adaptivity", settings)))]
            cmd += ["--anisotropy",
                    repr(float(AutoRemesherEngine.resolve(
                        "ar_anisotropy", settings)))]

            report_path = None
            if bool(AutoRemesherEngine.resolve("ar_write_report", settings)):
                report_path = os.path.join(workdir, "report.txt")
                cmd += ["--report", report_path]

            run = cli_runner.run_command(_CLI, cmd, workdir)

            if run.returncode != 0:
                result.error_kind = ErrorKind.ENGINE_EXIT_CODE
                result.error_message = cli_runner.exit_code_message(
                    _CLI, run.returncode)
                logger.error("%s\n%s", result.error_message, run.tail())
                return result

            if not os.path.isfile(out_path):
                result.error_kind = ErrorKind.NO_OUTPUT
                result.error_message = "AutoRemesher 未生成输出文件"
                logger.error(result.error_message)
                return result

            if cancelled():
                raise CancelRequested()

            report("Reading result...", 80.0)
            output_mesh = obj_to_mesh_data(out_path)
            if not output_mesh.validate():
                result.error_kind = ErrorKind.NO_OUTPUT
                result.error_message = "AutoRemesher 输出网格无效"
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

            if report_path and os.path.isfile(report_path):
                stats = _parse_report(report_path)
                logger.info("AutoRemesher report: %s", stats)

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
                "AutoRemesher: %d faces (%d quads, %d tris)",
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
            logger.error("AutoRemesher engine failed:\n%s",
                         traceback.format_exc())
        finally:
            result.time_total = time.time() - started
            if workdir:
                shutil.rmtree(workdir, ignore_errors=True)

        return result
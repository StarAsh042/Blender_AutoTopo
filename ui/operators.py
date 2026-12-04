"""Blender operators for AutoTopology.

The retopologize operator is engine-agnostic: it looks the selected
engine up in the registry, builds a ``settings`` dict from the engine's
declared :class:`SettingSpec` keys (plus the shared ``sharp_angle_threshold``),
then runs the engine on a background worker thread.
"""

import os
import re
import bpy
import time
import threading
from bpy.types import Operator
from bpy.props import IntProperty

from ..utils.logger import logger
from ..utils.mesh_io import (
    symmetrize_mesh_data,
    split_half_mesh,
    blender_to_mesh_data,
    mesh_data_to_blender,
)
from ..engines.base import CancelRequested, ErrorKind, get_engine
from .i18n import t


# ── Thread-safe progress state (module-level, shared with worker thread) ──
_progress_lock = threading.Lock()

# Per-run mirror strategy, set in execute() and consumed when the pipeline
# finishes. 'half' = engine saw one half, output needs mirroring; 'full' =
# engine saw a full symmetric mesh, output still needs symmetry repair.
_mirror_axis_pending = 'NONE'
_mirror_space_pending = 'WORLD'
_mirror_engine_half = False
_progress_step = ""
_progress_pct = 0.0
_poll_timer_handle = None
# 显示层平滑：四边面化阶段最多重试 3 次，引擎每次上报同一百分比
# （quadwild_engine.py 的重试循环），会让最长阶段看起来「冻结」。
# 这里统计重复上报次数，把展示值逐步推进并标注「重试 n/3」，
# 使进度条持续前进、用户能看出仍在工作而非卡死。
_progress_last_raw = -1.0
_progress_repeat = 0

# The object being retopologized is locked for the duration of the run: it is
# the source geometry, so editing it mid-run leaves the extracted snapshot and
# the visible mesh out of step and the topology comes out wrong. The lock is
# one idempotent pair so every exit path (done, error, cancel, unregister)
# converges to "unlocked" no matter how many of them fire.
_source_lock = {"obj": None, "was_selectable": True, "was_selected": False,
                "was_active": False}

_RETRY_NUDGE = 4.0        # 每次重复上报推进的百分比
_RETRY_MAX_NUDGE = 12.0   # 单个阶段内最多推进的百分比
_RETRY_STAGE_HINT = "Quadrangulation"  # 需要标注重试次数的阶段名


def _progress_callback(step_name: str, pct: float):
    """Called from pipeline worker thread to report progress."""
    global _progress_step, _progress_pct
    global _progress_last_raw, _progress_repeat

    try:
        pct = float(pct)
    except (TypeError, ValueError):
        return

    with _progress_lock:
        if pct <= _progress_last_raw + 1e-6:
            # 百分比没有前进 → 引擎重复了同一阶段（四边面化重试）。
            _progress_repeat += 1
        else:
            _progress_repeat = 0
        _progress_last_raw = max(_progress_last_raw, pct)

        display = pct
        if _progress_repeat > 0:
            display = min(
                pct + min(_progress_repeat * _RETRY_NUDGE, _RETRY_MAX_NUDGE),
                99.0,
            )

        _progress_step = step_name
        _progress_pct = display


# ── Shared run state (module-level, written by worker thread) ──
_pipeline_result = None
_pipeline_error = ""
_input_mesh = None
_obj_name = ""
_source_matrix = None
_cancel_requested = False


# User-facing text and recovery step for each failure class. Engines choose
# the ErrorKind; the wording lives here, so rewording an engine message can
# never change what the user is told, and every engine reporting the same
# kind gets the same advice.
_ERROR_MESSAGES = {
    ErrorKind.CANCELLED:
        "Cancelled: the retopology job was aborted. "
        "Adjust the parameters and try again.",
    ErrorKind.INTEGRITY_FAILED:
        "Built-in binary integrity check failed: the files may have "
        "been tampered with or the version does not match. Reinstall "
        "the addon or update bin/integrity.json and try again.",
    ErrorKind.LIBRARY_MISSING:
        "QuadWild libraries are missing: make sure lib_quadwild.dll "
        "and lib_quadpatches.dll are in the addon's bin/quadwild "
        "directory, then restart Blender and try again.",
    ErrorKind.ENGINE_EXIT_CODE:
        "The engine process failed: exit code {code}. The input "
        "mesh is probably too complex for this engine. Try another "
        "engine, lower the target face count, or reduce the mesh "
        "detail, then retry. See the log for details.",
    ErrorKind.TIMEOUT:
        "The engine timed out: the mesh is too heavy for it to "
        "finish in time. Lower the target face count, simplify the "
        "mesh, or choose another engine, then retry. See the log for "
        "details.",
    ErrorKind.DISCONNECTED_SHELLS:
        "QuadWild cannot handle this mesh: it is split into too many "
        "separate pieces, which this engine cannot solve in "
        "reasonable time. Merge the parts into a single surface "
        "(Voxel Remesh or Merge by Distance) or choose another "
        "engine, then retry.",
    ErrorKind.EXECUTABLE_MISSING:
        "External executable not found: the engine binary under the "
        "addon's bin/<engine>/ directory is missing or was moved. "
        "Reinstall the addon, then try again.",
    ErrorKind.NUMPY_MISSING:
        "Python dependency numpy is missing: install numpy for "
        "Blender's bundled Python (or use the official Blender "
        "build) and try again.",
    ErrorKind.OUTPUT_CREATE_FAILED:
        "Failed to create the output mesh: check that the input "
        "mesh is valid. See the log for details.",
    ErrorKind.INVALID_INPUT:
        "Invalid mesh data: make sure the selected object is a valid "
        "mesh (check it in Edit Mode and remove zero-area faces), "
        "then try again.",
    ErrorKind.UNKNOWN_ENGINE:
        "Unknown algorithm engine: select an engine again in the "
        "panel and retry.",
    ErrorKind.NO_OUTPUT:
        "The engine produced no valid output: try lowering the "
        "target face count, disabling adaptive density, or relaxing "
        "the tolerance, then retry.",
}


def _kind_of(err) -> ErrorKind:
    """Best-effort classification for a bare exception (legacy path).

    New code passes an ``ErrorKind`` straight in. Engines that still hand a
    raw exception or string to the operator are classified here so the
    message stays specific instead of degrading to a generic failure.
    """
    if err is None:
        return ErrorKind.UNKNOWN
    if isinstance(err, (CancelRequested, InterruptedError)):
        return ErrorKind.CANCELLED
    text = str(err).strip()
    low = text.lower()
    # Legacy engines and callers still signal cancellation with the Chinese
    # phrase or an English "cancelled"/"interrupted" word. New code raises
    # CancelRequested or sets ErrorKind.CANCELLED; this keeps the old paths
    # working instead of degrading them to a generic failure.
    if ("用户取消" in text or low in ("cancelled", "canceled")
            or "interrupted" in low):
        return ErrorKind.CANCELLED
    if "完整性校验失败" in text or "integrity" in low:
        return ErrorKind.INTEGRITY_FAILED
    if ("库缺失" in text or "引擎库缺失" in text
            or "lib_quadwild" in low or "lib_quadpatches" in low
            or ("quadwild" in low and "filenotfound" in low)):
        return ErrorKind.LIBRARY_MISSING
    if "执行失败（退出码" in text or "退出码" in text or "exit code" in low \
            or "returncode" in low:
        return ErrorKind.ENGINE_EXIT_CODE
    if "超时" in text or "timed out" in low or "timeout" in low:
        return ErrorKind.TIMEOUT
    if "disconnected shells" in low:
        return ErrorKind.DISCONNECTED_SHELLS
    if ("未找到" in text or "not found" in low or "no such file" in low
            or "找不到" in text or "filenotfound" in low):
        return ErrorKind.EXECUTABLE_MISSING
    if ("numpy" in low or "no module named" in low
            or "modulenotfounderror" in low or "importerror" in low):
        return ErrorKind.NUMPY_MISSING
    if "创建网格失败" in text or "创建输出网格" in text:
        return ErrorKind.OUTPUT_CREATE_FAILED
    if ("无效的网格" in text or "validate" in low
            or ("invalid" in low and "mesh" in low)):
        return ErrorKind.INVALID_INPUT
    if "未知引擎" in text or "unknown engine" in low:
        return ErrorKind.UNKNOWN_ENGINE
    if ("未生成输出" in text or "输出网格为空" in text
            or "输出网格无效" in text or "四边面过少" in text):
        return ErrorKind.NO_OUTPUT
    return ErrorKind.UNKNOWN


def _to_friendly_error(err) -> str:
    """Map a failure to the user-facing message for its ErrorKind.

    ``err`` is either an :class:`ErrorKind` or a legacy exception / string.
    The raw exception text never reaches the user; the caller logs it. An
    unclassified failure keeps a short single-line summary so the cause is
    not swallowed.
    """
    if err is None:
        return t("Processing failed: an unknown error occurred. "
                 "See the log for details.")

    if isinstance(err, ErrorKind):
        kind = err
        text = ""
    else:
        kind = _kind_of(err)
        text = str(err).strip()

    message = _ERROR_MESSAGES.get(kind)
    if message is not None:
        if kind is ErrorKind.ENGINE_EXIT_CODE:
            code_match = re.search(r"(\d{6,})", text)
            code = code_match.group(1) if code_match else "?"
            if code.isdigit():
                code = f"{code} / 0x{int(code):08X}"
            return t(message, code=code)
        return t(message)

    # Unclassified: keep a short single-line summary so the cause survives.
    summary = " ".join(text.split())
    if not summary:
        summary = type(err).__name__ if err is not None else "unknown error"
    elif len(summary) > 120:
        summary = summary[:117] + "..."
    return t("Processing failed: {summary} (see the log for details)",
             summary=summary)



def _stop_poll_timer():
    """Explicitly unregister the polling timer (idempotent)."""
    global _poll_timer_handle
    handle = _poll_timer_handle
    _poll_timer_handle = None
    if handle is not None:
        try:
            bpy.app.timers.unregister(handle)
        except Exception:
            pass


def _set_source_locked(obj, locked: bool) -> None:
    """Prevent edits to the source without hiding it."""
    state = _source_lock
    if locked:
        if state["obj"] is not None or obj is None:
            return
        view_layer = bpy.context.view_layer
        state["obj"] = obj
        state["was_selectable"] = obj.hide_select
        state["was_selected"] = obj.select_get()
        state["was_active"] = (view_layer.objects.active == obj)
        if obj.select_get():
            obj.select_set(False)
        if state["was_active"]:
            view_layer.objects.active = None
        obj.hide_select = True
        return

    target = state["obj"]
    state["obj"] = None
    if target is None:
        return
    try:
        target.hide_select = state["was_selectable"]
        if state["was_selected"]:
            target.select_set(True)
        if state["was_active"]:
            bpy.context.view_layer.objects.active = target
    except ReferenceError:
        pass


def _release_source_lock() -> None:
    """Unlock whatever the pipeline locked; safe when nothing is locked."""
    _set_source_locked(None, False)


def _poll_timer():
    """Timer callback on Blender main thread — does NOT block UI interaction."""
    global _pipeline_result, _pipeline_error, _progress_step, _progress_pct

    # Read thread-safe progress
    with _progress_lock:
        step = _progress_step
        pct = _progress_pct
        repeat = _progress_repeat

    # Translate on the main thread: the progress callback runs in the
    # worker thread and must not touch bpy.app.translations.
    display_step = t(step) if step else ""
    if repeat > 0 and _RETRY_STAGE_HINT in (step or ""):
        display_step = t("{step} (retry {n}/3)", step=display_step, n=repeat)

    # Only update UI if progress changed (avoid unnecessary redraws)
    ui_changed = False
    for scene in bpy.data.scenes:
        if hasattr(scene, 'auto_topo'):
            props = scene.auto_topo
            if props.step_name != display_step or abs(props.progress - pct) > 0.5:
                props.step_name = display_step
                props.progress = pct
                ui_changed = True

    # Only redraw if something changed
    if ui_changed:
        try:
            wm = bpy.context.window_manager
            if wm:
                for window in wm.windows:
                    for area in window.screen.areas:
                        if area.type == 'VIEW_3D':
                            area.tag_redraw()
        except Exception:
            pass

    # Check if pipeline finished
    if _pipeline_result is not None:
        result = _pipeline_result
        _pipeline_result = None
        _handle_pipeline_done(result)
        _stop_poll_timer()
        return None  # Stop timer

    # Check for thread error
    if _pipeline_error:
        err = _pipeline_error
        _pipeline_error = ""
        is_cancel = (err == ErrorKind.CANCELLED.value
                    or _kind_of(err) is ErrorKind.CANCELLED)
        for scene in bpy.data.scenes:
            if hasattr(scene, 'auto_topo'):
                if is_cancel:
                    scene.auto_topo.status_message = t("Cancelled")
                else:
                    scene.auto_topo.status_message = _to_friendly_error(err)
                scene.auto_topo.step_name = ""
                scene.auto_topo.is_processing = False
        if not is_cancel:
            logger.error(f"Pipeline error: {err}")
        _release_source_lock()
        _stop_poll_timer()
        return None  # Stop timer

    return 0.5  # Continue polling every 0.5s (reduced frequency for less UI lag)


def _push_undo_checkpoint(message):
    """Record the datablocks just created as one undo step.

    The pipeline finishes on a timer, and a timer is not a place where Blender
    opens an undo step. ``bpy.data.objects.new`` + ``collection.objects.link``
    therefore adds an object to the scene while the undo history still holds
    the previous snapshot, which does not know that object. The next Ctrl+Z
    decodes that older snapshot; ``BKE_scene_set_background`` then walks a
    view-layer object set that no longer matches and dereferences freed
    memory -- an access violation inside undo decode, which is exactly the
    stack the crash report shows.

    Pushing a checkpoint after the creation keeps the two in step, so undo and
    redo step over the result instead of walking into it.
    """
    try:
        bpy.ops.ed.undo_push(message=message)
        logger.info(f"已写入撤销检查点：{message}")
    except Exception as e:
        # Undo can be disabled (background mode, user preference). That is not
        # a reason to fail the run: the object is still created and usable,
        # only the undo history is not extended.
        logger.warning(f"写入撤销检查点失败（不影响结果）: {e}")


def _handle_pipeline_done(result):
    """Handle pipeline completion on main thread."""
    global _obj_name, _source_matrix

    # Mirror post-processing runs on the MeshData, before it reaches Blender.
    # AutoRemesher saw one half, so its output must be completed.
    # QuadriFlow/QuadWild saw a full symmetric mesh but drift during
    # remeshing; symmetrize the result so the final topology is exactly
    # mirror-symmetric. Doing it here instead of on the created object means
    # the object is built exactly once, which is what the undo checkpoint
    # below assumes.
    if (result.success and result.output_mesh is not None
            and _mirror_axis_pending != 'NONE'):
        try:
            mirrored_out = symmetrize_mesh_data(
                result.output_mesh, _mirror_axis_pending,
                space=_mirror_space_pending,
                matrix_world=_source_matrix,
            )
            if mirrored_out is not None and mirrored_out.validate():
                result.output_mesh = mirrored_out
                logger.info("输出镜像完成：轴 %s，空间 %s (%s)",
                            _mirror_axis_pending,
                            _mirror_space_pending,
                            "半边" if _mirror_engine_half else "全对称")
            else:
                logger.warning("输出镜像失败，保留原始拓扑结果")
        except Exception as e:
            logger.error(f"输出镜像失败，保留原始拓扑结果: {e}")

    # The output object is created once, before any scene is touched. Doing it
    # inside the scene loop built one duplicate per scene that carries the
    # property, and every duplicate landed in the same collection.
    output_obj = None
    create_error = None
    if result.success and result.output_mesh is not None:
        try:
            output_obj = mesh_data_to_blender(
                result.output_mesh,
                name=f"{_obj_name}_retopo",
                matrix_world=_source_matrix,
            )
            result.output_face_count = len(output_obj.data.polygons)
            # Undo safety: see _push_undo_checkpoint. Must happen on the main
            # thread, right after the creation, before any further edit.
            _push_undo_checkpoint(t("Retopology result"))
        except Exception as e:
            import traceback
            create_error = e
            logger.error(f"创建输出网格失败:\n{traceback.format_exc()}")

    for scene in bpy.data.scenes:
        if not hasattr(scene, 'auto_topo'):
            continue
        props = scene.auto_topo
        props.is_processing = False

        if output_obj is not None:
            _fill_result_info(props, result, output_obj)
        elif create_error is not None:
            # 面板只显示中文说明；完整栈写入日志，不暴露给用户。
            props.status_message = _to_friendly_error(
                f"创建网格失败: {create_error}")
            props.step_name = ""
        elif result.success:
            props.status_message = t(
                "Error: the engine finished but produced no output mesh")
            props.step_name = ""
            logger.error("Engine succeeded but produced no output mesh")
        else:
            props.status_message = _to_friendly_error(result.error_message)
            props.step_name = ""
            logger.error(f"拓扑重建失败: {result.error_message}")


def _select_output(obj):
    """Make the result the active, sole selected object.

    Done with the data API rather than ``bpy.ops.object.select_all``: this runs
    from a timer, where operator context is not guaranteed, and every operator
    call is another chance to disturb the undo history.
    """
    try:
        view_layer = bpy.context.view_layer
        for other in view_layer.objects:
            if other is not obj and other.select_get():
                other.select_set(False)
        obj.select_set(True)
        view_layer.objects.active = obj
    except Exception as e:
        logger.warning(f"选中结果对象失败: {e}")


def _fill_result_info(props, result, output_obj):
    """Update UI with result statistics for one scene."""
    info_lines = [
        t("Output: {verts} verts / {faces} faces",
          verts=result.output_vert_count, faces=result.output_face_count),
        t("Quads: {quads} / Triangles: {ratio:.1f}%",
          quads=getattr(result, 'output_quad_count', 0),
          ratio=getattr(result, 'triangle_ratio', 0.0) * 100),
        t("Time: {seconds:.2f} s", seconds=result.time_total),
        t("Silhouette error: {err:.4f}",
          err=getattr(result, 'silhouette_error', 0.0)),
        t("Patches: {patches}", patches=getattr(result, 'patch_count', 1)),
    ]
    props.last_result_info = '\n'.join(info_lines)
    props.status_message = t("Done!")
    props.progress = 100.0
    props.step_name = ""
    _release_source_lock()

    _select_output(output_obj)

    logger.info(
        f"拓扑重建完成: {result.output_face_count} 面 "
        f"({result.time_total:.2f}秒)"
    )


class AUTOTOPO_OT_Retopologize(Operator):
    """Run automatic retopology on the selected mesh."""

    bl_idname = "autotopo.retopologize"
    bl_label = "Retopologize"
    bl_description = "Run automatic retopology on the active mesh object"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        if obj is None or obj.type != 'MESH':
            return False
        if context.scene.auto_topo.is_processing:
            return False
        # Entering edit mode on the source mid-run is what corrupts the
        # result; hide_select already blocks it, and this keeps the button
        # honest when the user got there another way.
        return obj.mode != 'EDIT'

    def execute(self, context):
        global _progress_step, _progress_pct, _pipeline_result, _pipeline_error
        global _input_mesh, _obj_name, _progress_last_raw, _progress_repeat
        global _source_matrix, _poll_timer_handle

        # Defense check: ensure a mesh object is selected
        obj = context.active_object
        if obj is None or obj.type != 'MESH':
            self.report({'ERROR'}, t("Select a mesh object first"))
            return {'CANCELLED'}

        props = context.scene.auto_topo
        engine_id = props.engine

        engine_cls = get_engine(engine_id)
        if engine_cls is None:
            self.report({'ERROR'}, t("Unknown engine '{engine}'", engine=engine_id))
            props.is_processing = False
            props.status_message = _to_friendly_error(f"未知引擎 '{engine_id}'")
            return {'CANCELLED'}

        # Reset progress state (including display-layer smoothing)
        with _progress_lock:
            _progress_step = ""
            _progress_pct = 0.0
            _progress_last_raw = -1.0
            _progress_repeat = 0
        _pipeline_result = None
        _pipeline_error = ""
        _obj_name = obj.name
        # The result mesh is built in this object's local space, so carry the
        # world transform across to place it back on the original.
        _source_matrix = obj.matrix_world.copy()

        # ── Build the engine settings dict (registry-driven) ──
        settings = {}
        for spec in engine_cls.settings:
            settings[spec.key] = getattr(props, spec.key, spec.default)
        # Shared sharp-angle control (interior-dihedral convention).
        settings["sharp_angle_threshold"] = props.sharp_angle_threshold

        # Mark processing BEFORE extraction so the panel shows the
        # cancellable wait state while the main thread reads the mesh.
        props.is_processing = True
        props.progress = 0.0
        props.step_name = t("Starting...")
        props.status_message = t("Processing...")

        # ── Extract input mesh on the main thread ──
        try:
            _input_mesh = blender_to_mesh_data(obj)
        except Exception as e:
            import traceback
            logger.error(f"网格数据提取失败:\n{traceback.format_exc()}")
            self.report({'ERROR'}, _to_friendly_error(f"网格数据提取失败: {e}"))
            props.is_processing = False
            return {'CANCELLED'}

        # -- XYZ mirror, dispatched by engine design --
        # Each engine has a declared input strategy. Upstream repos have
        # no mirror option, and a bisected input makes AutoRemesher cap the
        # open half into its own closed shell (measured: x in [0.099,0.594],
        # two disconnected shells after mirroring), so every engine gets a
        # full symmetric input. Output symmetrize repairs engine drift.
        global _mirror_axis_pending, _mirror_space_pending, _mirror_engine_half
        mirror_axis = getattr(props, "mirror_axis", 'NONE')
        mirror_space = getattr(props, "mirror_space", 'WORLD')
        _mirror_axis_pending = mirror_axis
        _mirror_space_pending = mirror_space
        _mirror_engine_half = False
        MIRROR_INPUT_STRATEGY = {
            # engine_id: (input mode, reason)
            'autoremesher': ('full', 'open half would be capped into a separate shell'),
            'quadriflow': ('full', 'requires closed manifold input'),
            'quadwild': ('full', 'open half yields many boundary edges'),
        }
        if mirror_axis != 'NONE':
            before = (_input_mesh.n_verts, _input_mesh.n_faces)
            input_mode, reason = MIRROR_INPUT_STRATEGY.get(engine_id, ('full', 'default'))
            if input_mode == 'half':
                half = split_half_mesh(
                    _input_mesh, mirror_axis,
                    space=mirror_space, matrix_world=_source_matrix)
                if half is not None and half.validate():
                    _input_mesh = half
                    _mirror_engine_half = True
                    logger.info("镜像输入(半边)：轴 %s，空间 %s，%d/%d -> %d/%d",
                                mirror_axis, mirror_space, before[0], before[1],
                                _input_mesh.n_verts, _input_mesh.n_faces)
                else:
                    logger.warning("半边切分失败(%s)，改用完整对称输入", reason)
                    mirrored = symmetrize_mesh_data(
                        _input_mesh, mirror_axis,
                        space=mirror_space, matrix_world=_source_matrix)
                    if mirrored is not None and mirrored.validate():
                        _input_mesh = mirrored
            else:
                mirrored = symmetrize_mesh_data(
                    _input_mesh, mirror_axis,
                    space=mirror_space, matrix_world=_source_matrix)
                if mirrored is not None and mirrored.validate():
                    _input_mesh = mirrored
                    logger.info("镜像输入(全对称/%s)：轴 %s，空间 %s，%d/%d -> %d/%d",
                                engine_id, mirror_axis, mirror_space,
                                before[0], before[1],
                                _input_mesh.n_verts, _input_mesh.n_faces)
                else:
                    logger.warning("镜像失败：轴 %s 对称化后没有有效几何，改用完整输入", mirror_axis)

        if not _input_mesh.validate():
            self.report({'ERROR'}, _to_friendly_error("无效的网格数据"))
            props.is_processing = False
            return {'CANCELLED'}

        # Extraction succeeded: from here the source must not change under
        # the pipeline. Locked after extraction so a failure above leaves
        # the object untouched.
        _set_source_locked(obj, True)

        thread = threading.Thread(
            target=_run_engine_thread,
            args=(engine_cls, _input_mesh, props.target_face_count, settings),
            daemon=True,
        )
        thread.start()

        # Register non-blocking timer (does NOT block UI interaction)
        _poll_timer_handle = bpy.app.timers.register(
            _poll_timer, first_interval=0.1)

        self.report({'INFO'}, t("Retopology started; you can keep working in the background..."))
        return {'FINISHED'}


def _run_engine_thread(engine_cls, input_mesh, target_face_count, settings):
    """Engine execution in background thread (engine-agnostic)."""
    global _pipeline_result, _pipeline_error, _cancel_requested
    try:
        if _cancel_requested:
            _pipeline_error = ErrorKind.CANCELLED.value
            _cancel_requested = False
            return
        result = engine_cls.run(
            input_mesh,
            target_face_count=target_face_count,
            settings=settings,
            progress_callback=_progress_callback,
            cancel_check=lambda: _cancel_requested,
        )
        if not result.success \
                and result.error_kind is ErrorKind.CANCELLED:
            _pipeline_error = ErrorKind.CANCELLED.value
        else:
            _pipeline_result = result
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        _pipeline_error = f"{type(e).__name__}: {e}"
        logger.error(f"Engine thread error:\n{tb}")
    finally:
        _cancel_requested = False
        time.sleep(0.05)


class AUTOTOPO_OT_Cancel(Operator):
    """Cancel the running retopology job."""

    bl_idname = "autotopo.cancel"
    bl_label = "Cancel Retopology"
    bl_description = "Cancel the running retopology job"

    def execute(self, context):
        global _cancel_requested
        _cancel_requested = True
        context.scene.auto_topo.status_message = t(
            "Cancelling (takes effect after the current stage)...")
        self.report({'WARNING'}, t("Cancellation requested"))
        return {'FINISHED'}


class AUTOTOPO_OT_SetFaceCount(Operator):
    """Quickly set the target face count."""

    bl_idname = "autotopo.set_face_count"
    bl_label = "Set Face Count"
    bl_description = "Quickly set the target face count"

    count: IntProperty(default=2000)

    def execute(self, context):
        context.scene.auto_topo.target_face_count = self.count
        return {'FINISHED'}
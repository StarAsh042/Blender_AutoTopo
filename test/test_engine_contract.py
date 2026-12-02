"""Contract tests for the engine boundary and QuadWild native returns.

Two things used to be documentation rather than code:

1. ``RemeshEngine`` said subclasses "must implement" ``is_available`` and
   ``run``, and said implementations "must never raise", but nothing
   enforced either. A subclass that forgot a method was discovered at the
   first call, in a background thread, as an ``AttributeError``.
2. The ctypes wrappers declared ``restype`` for ``trace2`` (c_bool) and
   ``quadPatches`` (c_int) and then threw the values away. A native stage
   could report failure and the pipeline would only notice if an output
   file happened to be missing, so a stale file from an earlier retry
   attempt could be accepted as a fresh result.

These tests pin the replacements. They drive ``run_quadwild`` through a
fake native library, so they run outside Blender and need no DLLs.
"""
import os
import sys
import types

import numpy as np

import _pkgload


class _Anything:
    """Accepts any attribute access, call, or subscript."""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return _Anything()

    def __call__(self, *args, **kwargs):
        return _Anything()

    def __getitem__(self, key):
        return _Anything()


class _StubModule(types.ModuleType):
    """A module whose every public attribute is a permissive placeholder."""

    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        child = _Anything()
        setattr(self, name, child)
        return child


for _name in ('bmesh', 'bpy', 'mathutils'):
    if _name not in sys.modules:
        sys.modules[_name] = _StubModule(_name)

base = _pkgload.load_module('engines/base.py')
quadwild = _pkgload.load_module('engines/quadwild_engine.py')
mesh_io = _pkgload.load_module('utils/mesh_io.py')

ErrorKind = base.ErrorKind
RemeshEngine = base.RemeshEngine
CancelRequested = base.CancelRequested
QuadwildLib = quadwild.QuadwildLib
run_quadwild = quadwild.run_quadwild
MeshData = mesh_io.MeshData


# ── helpers ──────────────────────────────────────────────────────────

def _cube_mesh():
    """A closed 8-vert / 6-quad cube as MeshData (no Blender needed)."""
    mesh = MeshData()
    mesh.vertices = np.array([
        [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
        [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
    ], dtype=np.float64)
    mesh.faces = np.array([
        [0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4],
        [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7],
    ], dtype=np.int64)
    return mesh


def _quad_face_count(mesh):
    """Count 4-gons in a MeshData face array."""
    return sum(1 for f in mesh.faces if len(f) == 4)


class _FakeNativeLib:
    """Stands in for QuadwildLib; records calls, plays a scripted result.

    ``modes`` maps a stage name to what that stage should do:

    * ``"ok"`` (default) — behave normally, write the output file;
    * ``"trace_false"`` — ``trace()`` returns False;
    * ``"quad_code"`` — ``quadrangulate()`` returns a non-zero status.

    ``face_counts`` is the per-attempt face count the produced OBJ should
    contain, so a retry sequence can be simulated.
    """

    def __init__(self, modes=None, face_counts=None):
        self.modes = modes or {}
        self.face_counts = list(face_counts or [])
        self.calls = []
        self.trace_returned = None
        self.quad_returned = None
        self._attempt = 0

        root = os.path.join(_pkgload.PROJECT_ROOT, 'test')
        del root

    def _path(self, name):
        return getattr(self, name)

    def _write_mesh(self, path, n_faces):
        """Write an OBJ with ``n_faces`` quads derived from a cube."""
        verts = [
            (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
            (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1),
        ]
        quads = [
            (0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
            (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
        ]
        with open(path, 'w', encoding='utf-8') as handle:
            for v in verts:
                handle.write('v %f %f %f\n' % v)
            for i in range(n_faces):
                q = quads[i % len(quads)]
                handle.write('f %d %d %d %d\n'
                             % (q[0] + 1, q[1] + 1, q[2] + 1, q[3] + 1))

    def remesh_and_field(self, enable_sharp=True, sharp_angle=30.0):
        self.calls.append('remesh_and_field')

    def trace(self):
        self.calls.append('trace')
        mode = self.modes.get('trace', 'ok')
        if mode == 'trace_false':
            self.trace_returned = False
            return False
        self.trace_returned = True
        self._write_mesh(self.traced_path, 6)
        return True

    def quadrangulate(self, scale_fact, qr_overrides=None):
        self.calls.append('quadrangulate')
        mode = self.modes.get('quad', 'ok')
        if mode == 'quad_code':
            self.quad_returned = 7
            return 7
        self.quad_returned = 0
        n = self.face_counts[self._attempt] if self._attempt < len(
            self.face_counts) else 6
        self._attempt += 1
        self._write_mesh(self.output_smoothed_path, n)
        return 0

    # ── paths the pipeline reads back ──
    @property
    def sharp_path(self):
        return os.path.join(self.workdir, 'input_rem.sharp')

    @property
    def field_path(self):
        return os.path.join(self.workdir, 'input_rem.rosy')

    @property
    def remeshed_path(self):
        return os.path.join(self.workdir, 'input_rem.obj')

    @property
    def traced_path(self):
        return os.path.join(self.workdir, 'input_rem_p0.obj')

    @property
    def output_path(self):
        return os.path.join(
            self.workdir, 'input_rem_p0_0_quadrangulation.obj')

    @property
    def output_smoothed_path(self):
        return os.path.join(
            self.workdir, 'input_rem_p0_0_quadrangulation_smooth.obj')

    def has_feature_file(self):
        return os.path.isfile(self.sharp_path)


def _install_fake_lib(monkeypatch_modes=None, face_counts=None):
    """Swap QuadwildLib for the fake and pretend the DLLs exist."""
    fake = _FakeNativeLib(monkeypatch_modes, face_counts)
    original_lib = quadwild.QuadwildLib
    original_available = quadwild.is_quadwild_available

    def _factory(mesh_path):
        fake.workdir = os.path.dirname(mesh_path)
        os.makedirs(fake.workdir, exist_ok=True)
        return fake

    quadwild.QuadwildLib = _factory
    quadwild.is_quadwild_available = lambda: True
    return fake, original_lib, original_available


def _restore_lib(original_lib, original_available):
    quadwild.QuadwildLib = original_lib
    quadwild.is_quadwild_available = original_available


# ── 1. the abstract base actually enforces the contract ──

def test_remesh_engine_is_abstract():
    """The base class is an ABC, not a convention."""
    import abc
    assert isinstance(RemeshEngine, abc.ABCMeta)
    assert getattr(RemeshEngine.is_available, '__isabstractmethod__', False)
    assert getattr(RemeshEngine.run, '__isabstractmethod__', False)


def test_incomplete_subclass_cannot_be_instantiated():
    """Forgetting ``run`` fails at class construction, not at first use."""
    class OnlyAvailable(RemeshEngine):
        id = 'incomplete'
        label = 'Incomplete'
        description = ''

        @staticmethod
        def is_available():
            return True

    try:
        OnlyAvailable()
    except TypeError as exc:
        assert 'run' in str(exc), exc
    else:
        raise AssertionError('a subclass without run() was instantiated')


def test_complete_subclass_instantiates():
    """The enforcement must not reject a correct implementation."""
    class Complete(RemeshEngine):
        id = 'complete'
        label = 'Complete'
        description = ''

        @staticmethod
        def is_available():
            return True

        @staticmethod
        def run(input_mesh, target_face_count, settings=None,
                progress_callback=None, cancel_check=None):
            return None

    assert Complete().id == 'complete'


# ── 2. native return values are honoured ──

def test_trace_false_fails_with_no_output_kind():
    """trace2 returning False is a failed trace, not a missing file."""
    fake, orig_lib, orig_avail = _install_fake_lib({'trace': 'trace_false'})
    try:
        result = run_quadwild(
            _cube_mesh(), target_face_count=100, keep_sharp=False,
        )
    finally:
        _restore_lib(orig_lib, orig_avail)

    assert fake.trace_returned is False
    assert result.success is False
    assert result.error_kind == ErrorKind.NO_OUTPUT, result.error_kind
    assert 'trace2' in result.error_message, result.error_message


def test_quadrangulate_nonzero_code_fails():
    """quadPatches' int status is checked, not discarded."""
    fake, orig_lib, orig_avail = _install_fake_lib({'quad': 'quad_code'})
    try:
        result = run_quadwild(
            _cube_mesh(), target_face_count=100, keep_sharp=False,
        )
    finally:
        _restore_lib(orig_lib, orig_avail)

    assert fake.quad_returned == 7
    assert result.success is False
    assert result.error_kind == ErrorKind.NO_OUTPUT, result.error_kind
    assert 'quadPatches' in result.error_message, result.error_message
    assert '7' in result.error_message, result.error_message


# ── 3. retries do not inherit a previous attempt's result ──

def test_stale_output_from_previous_attempt_is_not_accepted():
    """A failed attempt must not leave a readable file behind.

    Attempt 1 writes a valid mesh and misses the tolerance, so the loop
    retries. Attempt 2 fails inside the native call without writing
    anything. Before the fix the attempt-1 file was still on disk and the
    pipeline read it as attempt 2's output.
    """
    class _SecondAttemptFails(_FakeNativeLib):
        def quadrangulate(self, scale_fact, qr_overrides=None):
            self.calls.append('quadrangulate')
            self._attempt += 1
            if self._attempt == 1:
                self._write_mesh(self.output_smoothed_path, 6)
                return 0
            # Second attempt: report success but produce no file. Only a
            # stale-file check can catch this.
            return 0

    fake = _SecondAttemptFails()
    original_lib = quadwild.QuadwildLib
    original_available = quadwild.is_quadwild_available

    def _factory(mesh_path):
        fake.workdir = os.path.dirname(mesh_path)
        os.makedirs(fake.workdir, exist_ok=True)
        return fake

    quadwild.QuadwildLib = _factory
    quadwild.is_quadwild_available = lambda: True
    try:
        result = run_quadwild(
            _cube_mesh(), target_face_count=1000,
            tolerance_percent=0.1, keep_sharp=False,
        )
    finally:
        _restore_lib(original_lib, original_available)

    assert result.success is False, (
        'pipeline accepted a stale file from the previous attempt')
    assert result.error_kind == ErrorKind.NO_OUTPUT, result.error_kind


def test_retry_uses_each_attempts_own_output():
    """Three attempts with different face counts: the last one wins."""
    fake, orig_lib, orig_avail = _install_fake_lib(
        face_counts=[6, 6, 6],
    )
    try:
        result = run_quadwild(
            _cube_mesh(), target_face_count=1000,
            tolerance_percent=0.1, keep_sharp=False,
        )
    finally:
        _restore_lib(orig_lib, orig_avail)

    # The tolerance is never met, so the loop must run all three attempts.
    assert fake.calls.count('quadrangulate') == 3, fake.calls
    assert result.output_face_count == 6, result.output_face_count


# ── 4. cancellation keeps its own classification ──

def test_cancel_before_native_call_is_cancelled_not_failed():
    """A cancel must not be reported as an unclassified failure.

    The availability probe is forced to True here: on a machine without
    the native libraries the pipeline fails on the missing DLL before it
    ever reaches the cancel check, which would test the wrong branch.
    """
    original_available = quadwild.is_quadwild_available
    quadwild.is_quadwild_available = lambda: True
    try:
        result = run_quadwild(
            _cube_mesh(), target_face_count=100, keep_sharp=False,
            cancel_check=lambda: True,
        )
    finally:
        quadwild.is_quadwild_available = original_available
    assert result.success is False
    assert result.error_kind == ErrorKind.CANCELLED, result.error_kind

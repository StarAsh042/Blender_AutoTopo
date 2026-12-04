VERDICT: FAIL

Goal under review: CHANGELOG restores the full 2.4.0 body and adds 2.4.1, so the version history a user reads is accurate and covers every user-visible change in this release.

Verifier (did not write this code). Head tested: `78b1d5b` (`docs/changelog-2.4.1`, base `18b53b8`). Note the remote branch moved after my first fetch: an earlier local head `9d200e6` is not the PR head; all numbers below are from `78b1d5b`, confirmed via `gh api .../pulls/40`.

## What I ran

```
git fetch origin && git checkout --detach 78b1d5be3a076c159054209525629173f49df105
grep -n '^## ' CHANGELOG.md
git show --numstat --format='' 78b1d5b
git diff 18b53b8 78b1d5b -- CHANGELOG.md
AUTOTOPO_DIST=D:/tmp/dist40 python scripts/package_addon.py      # -> 148 entries
python -c "zipfile top-level census"                              # -> {'Blender_AutoTopology': 148}
blender.exe -b --factory-startup --python (install zip + addon_enable)
timeout 200 python -m pytest -q
blender.exe -b --factory-startup --python test/probe_face_arity.py
blender.exe -b --factory-startup --python test/probe_engine_labels.py
blender.exe -b --factory-startup --python test/test_source_lock.py
```

## Structure (passes)

Headings, in file order:

| line | heading |
| --- | --- |
| 8 | `## [2.4.1] - 未发布` |
| 43 | `## [2.4.0] - 2026-12-03` |
| 133 | `## [2.3.1] - 2026-12-02` |
| 152 | `## [2.3.0] - 2026-11-26` |
| 230 | `## [2.2.0] - 2026-11-23` |
| 249 | `## [2.1.0] - 2026-10-21` |
| 276 | `## [2.0.0] - 2026-10-20` |
| 308 | `## [1.0.0] - 2026-10-03` |

Exactly one 2.4.1 (`grep -c` = 1), one 2.4.0 (= 1), newest first. 2.4.0 is not a stub, 89 body lines across 破坏性变更 / 新增 / 变更 / 移除 / 修复 / 新增测试.

## Restore vs rewrite (passes)

`git show --numstat 78b1d5b` = `35 0 CHANGELOG.md`, one commit, one file, zero deletions. The 2.4.0 block is byte-identical between base and head (`md5 05ae3b6a355dab83f4a5facebc978b86`, 90 lines both sides). No original 2.4.0 line was altered.

One correction to the commit message. It says `2.4.0 段落此前被整段删除，从仓库历史里取回原文`, but at this PR's own base the 2.4.0 body was already complete (89 lines). Scanning every commit that touched CHANGELOG, the section grew 28 → 58 → 89 lines and was never empty at any base this PR sits on. The diff is purely an insert of 2.4.1 above an already-complete 2.4.0.

## 2.4.1 coverage of the five underlying PRs

| required item | status |
| --- | --- |
| package rename | **MISSING** |
| removal of manual engine path | line 32: `- **移除插件偏好里的手动引擎路径**：引擎固定使用 bin/<engine>/ 内的二进制，偏好页不再暴露可填路径。` |
| mirror rewrite + `mirror_space` | line 20: `- **镜像面文案与实际行为不一致**…新增 mirror_space 选择，默认世界，两者终于一致。` and line 29: `- **镜像空间可选**：mirror_space 取「世界」或「物体」…` |
| source-lock change | line 22: `- **源物体锁定会隐藏模型**。改为取消选中并清空活动物体…模型留在视口里可见，但无法被编辑。` |
| two new defaults | line 34: `- **AutoRemesher 自适应密度默认 1.0 → 0.5**，锐边阈值默认 90 → 145（内角，等价法线夹角 35°）…` |
| engine label change | line 27: `- **引擎名改为算法流派**…AutoRemesher · 等向重网格，QuadriFlow · 全局参数化，QuadWild · 交叉场量化。` |

The other five reproduce in code and in Blender. Labels probe prints all three new names. `test_source_lock.py` passes. `bmesh.ops.symmetrize` / `bisect_plane` are in `utils/mesh_io.py`, the `.sharp` fan-triangulation is in `engines/quadwild_engine.py`, `ar_adaptivity` default is 0.5 and `sharp_angle_threshold` default is 145.0, `mirror_space` is a `WORLD`/`OBJECT` enum defaulting to `WORLD`, all five claimed dead symbols have 0 non-test hits, and the preference path fields are gone.

## Defect 1 - the package rename is absent from 2.4.1

`sed -n '8,42p' CHANGELOG.md | grep -c 'Blender_AutoTopo'` → `0`. Zero mentions of the package, install directory, module name or zip in the whole 2.4.1 block.

This is the release's breaking change for users, and PR #35 lands it inside this stack:

```
$ git show ac04b34 -- scripts/package_addon.py | grep PREFIX
-PREFIX = "Blender_AutoTopo"
+PREFIX = "Blender_AutoTopology"
```

`git merge-base --is-ancestor ac04b34 78b1d5b` → yes, it is in this PR's history. A user upgrading in place ends up with the old `Blender_AutoTopo/` and the new `Blender_AutoTopology/` side by side, which is the exact failure PR #35 was opened to fix. Nothing in 2.4.1 tells them to uninstall first.

## Defect 2 - the carried-forward 2.4.0 install-dir claim contradicts the artifact

CHANGELOG line 53 says the install directory name was deliberately kept:

```
- **插件更名**：显示名 `AutoTopo` → `AutoTopology`…安装目录名 `Blender_AutoTopo/`、module 名、
  `AutoTopoProperties` 与 `autotopo.*` 的 `bl_idname` 刻意保留
```

Measured against the artifact a user installs:

```
$ python scripts/package_addon.py
Wrote D:/tmp/dist40/Blender_AutoTopology-2.4.0.zip   entries: 148
$ top-level census
{'Blender_AutoTopology': 148}
$ ls D:/tmp/bscripts40/addons
Blender_AutoTopology
```

`blender.exe -b --factory-startup` + `addon_install` + `addon_enable(module="Blender_AutoTopology")` installs to `Blender_AutoTopology`, module `Blender_AutoTopology`, `MODULE_NAME_OK True`, `VERSION (2, 4, 0)`. The claim is false at this head.

To be fair to the author: line 53 was true when 2.4.0 shipped (`git show 0f2635b:scripts/package_addon.py` → `PREFIX = "Blender_AutoTopo"`). It became false when #35 changed PREFIX. So this is stale carried-forward text rather than a fabrication, and restoring it verbatim was the right call for the 2.4.0 block. The problem is that 2.4.1 never supersedes it, so the file as a whole now misinforms the reader about what this release installs.

## Notes

- Autoremesher arity number no longer reproduces at shipped defaults. 2.4.1 line 16 claims `三个引擎回到 1.050 / 0.999 / 1.028，四边面占比 88% / 98% / 93%`. At head defaults I measure `ratio 1.116, quads 77.9%` (verts 796, faces 888, stable over repeats). QuadWild `0.999 / 98.2%` and QuadriFlow `1.028 / 93.4%` reproduce exactly. The `1.050 / 88%` figure only reproduces with the pre-#38 defaults: `adaptivity 1.0, sharp 90` → `1.049 / 87.1%` (324/340). Cause is #38 in the same release: at `sharp 145` -> `888 faces / 1.116 / 77.9%`; at `sharp 90, adaptivity 0.5` -> `644 faces / 1.051 / 88.5%`. So the quoted number was measured before its own sibling change. The mechanism claim (quads survive) is true.
- Line 34 reads as if both defaults belong to AutoRemesher. `sharp_angle_threshold` lives on `AutoTopoProperties` in `ui/properties.py:67-69`, so it is a global setting, not an engine parameter.
- The 2.4.0 body is the only place in the file worth 89 of 359 lines. Not wrong, just noting the shape.

## Date

Today is 2026-12-04 (host `date`, `datetime.date.today()`). 2.4.1 carries no date, it says `未发布`, so there is no future or wrong date to flag. Downstream `origin/chore/release-2.4.1` already stamps `## [2.4.1] - 2026-12-04`, which is today and plausible.

## Tests

```
$ timeout 200 python -m pytest -q
85 passed, 26 skipped, 1 warning in 16.48s
```

## Could not verify

- The pre-fix "before" figures on line 15 (`1.82 / 1.87 / 1.89`, quads `8% / 3% / 5%`). Reproducing them needs the pre-`_bmesh_to_mesh_data` output path; I did not build that artifact.
- The mirror symmetry and axis-parallel ratios in the restored 2.4.0 table. `test/test_mirror_axis.py` is skipped in the pure-python suite and I did not run it separately.

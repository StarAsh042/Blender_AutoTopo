# 分支模型与 PR 顺序

目标。把这一轮改动拆成可独立审阅、可独立回滚的一摞 PR，合并顺序由底向上，每一步都绿。

## 分支模型

`dev` 已开分支保护，必需检查只有一项 `ci`，`strict=false`（不要求分支追平主干），
合并方式为 squash，PR 标题即 changelog 条目。

每个改动一个分支、一个提交、一个 PR，PR 的 base 是它下面那个 PR 的分支，不是 `dev`。
这样每个 PR 的 diff 里只有自己那一块，审阅时不会被下面的改动淹没。

```
dev
 └── 1 chore/rename-closeout
      └── 2 fix/mirror-symmetrize
           └── 3 fix/source-lock-select
                └── 4 feat/engine-defaults
                     └── 5 feat/engine-label-school
                          └── 6 docs/changelog-2.4.1
                               └── 7 chore/release-2.4.1
                                    └── 8 docs/pr-stack
                                         └── 9 fix/stale-rename-text
```

## 合并顺序

从最下面开始，一次合一个。

| # | 分支 | 依赖 | 主题 |
|---|------|------|------|
| 1 | `chore/rename-closeout` | 基座 | 包名、zip 顶层目录、`bl_idname`、测试与 CI 统一改为 `Blender_AutoTopology`，删掉手动引擎路径 |
| 2 | `fix/mirror-symmetrize` | 1 | 半模镜像改 `bmesh.ops.symmetrize`，输出侧保住四边形，新增 `mirror_space` |
| 3 | `fix/source-lock-select` | 1 | 源物体锁定改为取消选中 + 清空活动物体，不隐藏 |
| 4 | `feat/engine-defaults` | 1 | 自适应密度 0.5、锐边阈值 145，并补上 AutoRemesher 的角度约定转换 |
| 5 | `feat/engine-label-school` | 1 | 引擎名改为算法流派描述 |
| 6 | `docs/changelog-2.4.1` | 2–5 | 恢复 2.4.0 正文，补写 2.4.1 |
| 7 | `chore/release-2.4.1` | 6 | `bl_info` 版本 `(2, 4, 1)`，重打包 |
| 8 | `docs/pr-stack` | 7 | 本文件 |
| 9 | `fix/stale-rename-text` | 8 | 改名后指向已删除偏好项的死提示、日志前缀、README、changelog 的目录名条目 |

顺序理由。改名必须最先合并，后面每个 PR 的测试文件都在 `Blender_AutoTopology` 这个包名下，
否则任何一个都会因为 `ModuleNotFoundError` 红。2、3、4、5 之间互不影响，但都依赖 1。
changelog 与版本号放最后，因为它们描述的是前面所有 PR 的合集。

## 合并每一个 PR 的操作

```bash
# 1. 在 GitHub 上把这个 PR 的 base 从上一个分支改成 dev
gh pr edit <N> --base dev

# 2. 本地把它 rebase 到最新的 dev，丢掉已经合并的下层提交
git checkout <branch>
git rebase --onto origin/dev <上一层分支的最后一个提交> 

# 3. 验证后强推
python -m pytest -q
git push --force origin <branch>
```

`git rebase --onto` 会自动丢掉 patch 已被上游吸收的提交，输出 `dropping <sha> ... patch contents already upstream`，
这是正常的，不要手动捡回来。

squash 合并后本地的下一层分支要重新 rebase，否则它的 diff 里会重现已经合并的内容。

## 合并前的检查

每个 PR 至少跑这两条，把输出贴进评论。

```bash
timeout 200 python -m pytest -q
python scripts/package_addon.py && python tools/verify_zip_integrity.py dist/Blender_AutoTopology-2.4.1.zip
```

标了 `BLENDER_TEST = True` 的测试在纯 Python 下会跳过，必须用 Blender 跑，且必须登记进
`.github/workflows/ci.yml` 的 Windows Blender 矩阵，否则 `conftest.py` 会直接报 collection error。

```bash
"E:/Program Files/Blender Foundation/blender-4.5/blender.exe" -b --factory-startup --python test/<name>.py
```

注意目录名。这些测试会 `import Blender_AutoTopology`，所以工作树必须放在名为
`Blender_AutoTopology` 的目录里，否则要在 Blender 里以 `ModuleNotFoundError` 收场。

## 验证与结论的来源

每个 PR 由一个没有参与写代码的 agent 独立验证，它装 zip、跑真实操作符、拿数字，
在 PR 上留一条 `VERDICT: PASS` / `PASS+NOTES` / `FAIL` 的评论。CI 绿不算验证，
作者自己跑过也不算。

9 个 PR 里有 3 个在这条路上被否过，都是真缺陷。

- 2、3 被否是断言写法，已修。
- 4 被否两次。第一次否掉 `--sharp-edge` 没做角度约定转换，旧默认 90 时 `180-90=90` 恰好掩盖了它；
  修完又被否，因为 UI 180 会送出 `0.0`，在二进制文档的 30–180 之外，300 面的目标返回 13.8 万面。
  现在取补角后夹到 30–180。
- 6 被否是 2.4.1 没写包名这次改名，且 2.4.0 那句「安装目录名刻意保留」与实际产出的目录名矛盾。

## 回滚

每个 PR 都是 squash 合并的单提交，`git revert <squash-sha>` 即可整块撤掉。
第 2 个 PR 的回滚要连带第 6、7 个的文档改动一起看，因为 changelog 正文里写了它的数字。

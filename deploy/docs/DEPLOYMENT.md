# Phase 2 — Native Deployment Automation (`deployment/native-v1`)

## 1. Simplified Architecture Decision (ADR)

**Chosen:** In-place incremental deployment using a single ROS 2 workspace, `colcon list`, and `colcon build --symlink-install --packages-above`, backed by a minimal state file (`.deploy/state.env`) and `flock`.

**Why NOT isolated versioned releases / staging workspace?**
- Souta runs on **one fixed Jetson Orin Nano** with constrained SSD.
- `src/` is ~1.5 GB, `build/` ~326 MB, `install/` ~47 MB, `my_map/` ~249 MB.
- Copying `build/`/`install/` across workspace paths is unsafe due to absolute paths in CMake cache, `ament_index`, setup scripts, and `--symlink-install` symlinks pointing into `src/`.

**Components:**
- `deploy/update.sh` — exclusive `flock`, dirty-tree & active-process guards, submodule health check, `git fetch` + `merge --ff-only`, path→package mapping via `colcon list`, selective `--packages-above` or full-build fallback, optional `colcon test`, atomic `.deploy/state.env` updates, logging under `.deploy/logs/`.
- `deploy/status.sh` — displays branch, `HEAD`, `origin/<branch>`, `LAST_GOOD_COMMIT`, `PREVIOUS_GOOD_COMMIT`, `LAST_BUILD_STATUS`, `FAILED_PACKAGES`, lock, and submodule status.
- `deploy/rollback.sh` — checks out `PREVIOUS_GOOD_COMMIT` (or `LAST_GOOD_COMMIT` when last build failed), runs full `colcon build --symlink-install` + validation, and **only** updates `LAST_GOOD_COMMIT` after verification passes.
- `.deploy/state.env` (gitignored) — stores only the 5 fields Git cannot infer:
  `LAST_GOOD_COMMIT`, `PREVIOUS_GOOD_COMMIT`, `LAST_BUILD_STATUS`, `LAST_FAILED_COMMIT`, `FAILED_PACKAGES`.

## 2. Submodule Inconsistency Fix (Completed)

Before implementation, `git submodule status` failed with:
`fatal: no submodule mapping found in .gitmodules for path 'src/laser_filters'`

Changes applied in Milestone 1:
- Removed orphaned gitlink `src/laser_filters` (`160000 c09223ac...`) and empty directory (`ros-humble-laser-filters` is installed via apt in `deploy/dependencies/ros_packages.txt`).
- Removed stale `[submodule "src/ros_gz"]` entry from `.gitmodules` (no gitlink in index).
- Retained `src/ros2_astra_camera` consistently in both `.gitmodules` and git index.
- Added `/.deploy/` to `.gitignore`.

The Phase 2 baseline `0304603` pins Astra upstream at
`f7e71d9ce806e788cb48d8580aac2c778fba4214`. A recursive submodule
checkout can fetch this pin from Orbbec.

## 3. Recovery and selection

- Updates select changed packages and their downstream packages for both build
  and validation. CMakeLists.txt is a build input. The manifest declares the
  dependency from `robot_mission_control` to `robot_interfaces` and from
  `robot_bringup` to `robot_mission_control`.
- A no-op or documentation-only update preserves the previous rollback point.
  To deploy an ancestor commit, use rollback. Update requires a fast-forward.
- Before a recovery from a failed/interrupted build or a change that removes
  source files, the deployment moves the standard generated `build/` and
  `install/` trees to a unique directory under `.deploy/artifacts.*`.
  Rollback uses the same procedure. The archive stays on disk for diagnosis.
  Allow enough space for the new build. This procedure assumes the standard
  colcon output paths.
- Recovery builds from clean outputs, including when C reverts B back to A.
  State remains degraded until build and the requested validation succeed.
  The runtime is unverified while the state is degraded.
- Update and rollback hold the same exclusive lock. Rollback reads state
  after acquiring the lock. A daemon or robot process is never started by
  these commands.
- Dry-run computes the plan and leaves checked-out source, generated artifacts
  and deployment state unchanged. It may fetch remote-tracking refs and use
  the deployment lock.

## 4. Phase 2 acceptance at baseline `0304603`

### Evidence and corrections

| Command or fixture | Evidence | Correction and retest |
| --- | --- | --- |
| `bash deploy/tests/test_deploy.sh` at baseline | 24 assertions passed. Added assertions reproduced five failures. | Expanded suite passed 41 assertions on PC. |
| Change `CMakeLists.txt` then run `update.sh --dry-run` | The baseline planned a documentation skip. | Classifier treats CMakeLists.txt as a build input. Retest selected its package. |
| Selective update of a ROS interface | Baseline built downstream but ran tests only for the changed package. A failing test command could be masked by the later result command. | Test selection uses `--packages-above`, and a nonzero test command preserves the degraded state. Real PC fixture rebuilt the C++ consumer and passed its CTest. |
| Run a no-op after deploying source | Baseline overwrote the rollback point. | No-op and docs-only skip preserve the previous point. Baseline ancestor targets now fail with guidance to use rollback. |
| Inject C++ failure B, then revert B in C | Last good stayed at A; stale content can remain in a colcon workspace that reuses its install tree. | Recovery archives generated outputs, builds C from clean outputs, and verifies the executable. Real PC fixture also confirmed that removed and renamed packages leave the active install tree. |
| Hold the lock or interrupt a build | Concurrent update is blocked. A terminated update leaves degraded state. First Orin fixture run signaled the process group and observed `failed` before the interrupt handler could finish. | The synchronized TERM fixture signals the update process and releases its mock builder, preserving the logger. PC retest recorded `interrupted`; both degraded states force full recovery. |
| Update and roll back a Git submodule in a fixture | Local bare remotes serve two pinned revisions. | The pinned SHA changed on update and returned to the original SHA after rollback. |
| PC product graph, `colcon list --base-paths src --names-only --packages-above robot_interfaces` | Eight packages, including mission control and bringup. | The two missing dependency declarations are now part of the graph. |

### PC benchmark

Using real ROS Humble and colcon in a warmed eight-package fixture with two
workers, the median of three interleaved runs was 1.70 s selective (one
package) and 2.14 s normal incremental (eight packages). Samples were
1.71/1.69/1.70 s and 2.13/2.14/2.16 s respectively. An independent repeat
measured medians of 1.75 s and 2.13 s. An earlier exploratory run had a
60.97 s selective outlier. The final portable runner also saw roughly
30 s stalls in both modes (selective median 30.53 s, normal median 2.76 s).
PC results therefore show the package-count reduction and timing variance.
Use the Orin product benchmark for the target-platform timing comparison.

### Reproduction

Run these from the tested revision on a host with ROS 2 Humble sourced:

```bash
bash deploy/tests/test_deploy.sh
bash deploy/tests/test_deploy_colcon.sh
```

The fixtures use temporary bare remotes, isolated working trees and dummy
local config, maps and models. The real colcon fixture runs compiled
interface consumers and CTest without starting robot nodes. The product
Orin checkout uses colcon defaults that skip `rviz_imu_plugin` and
`imu_tools`, matching the Phase 1 headless build. Rollback targets stay at
or after `0304603`, whose Astra gitlink can be fetched from Orbbec.

### Orin product benchmark and deployment

The isolated product checkout `~/souta-parent-accept.x60eB1` advanced from
`0304603` to the Phase 2 test revision `2b8a46e`. It retained Astra
`f7e71d9`. The initial tracked deployment built 27 packages. A no-op and
a documentation-only commit skipped building. Updating
`robot_mission_control` in a local test branch built two packages, including
`robot_bringup`. Dry-run preserved checked-out HEAD. The Orin mock suite
passed all 41 assertions on the synchronized rerun.

| Warm steady-state build | Packages | Wall-clock samples | Median |
| --- | ---: | --- | ---: |
| `colcon build --symlink-install` | 27 | 34.92 s, 34.94 s, 35.25 s | 34.94 s |
| Same command with `--packages-above robot_mission_control` | 2 | 9.57 s, 9.73 s, 9.46 s | 9.57 s |

The six runs were interleaved on the same checkout, with matching headless
colcon defaults and two package workers. Timing used Python's monotonic
clock because the Orin image lacked `/usr/bin/time`. The measured median
was about 73% lower for this package selection. This is a build-only
comparison with warm artifacts, before the rollback rebuilt from scratch.

The expanded fixture passed on both PC and Orin with real ROS/colcon.
Both runs compiled the C++ consumer after its interface changed, detected
the deliberately broken C++ build, rebuilt the revert from clean
outputs, exercised package addition, deletion and rename, and completed
a rollback with CTest validation. The config, map and model checksums
matched on both fixture runs. Network failure, concurrent lock and
submodule pointer changes used controlled Git or process fixtures.

### Product rollback and integrity

Rollback from isolated commit `7a6e003` to `2b8a46e` checked out the
same Astra pin and rebuilt 27 packages from clean outputs in 7m55s.
The product command used `--no-test` with a separate headless
`deploy/validate.sh --skip-sim --jetson --strict-gpu` check, which returned
34 PASS, 5 WARN, 0 FAIL. The fixture runs kept colcon test enabled.
The product's dummy LLM env file accounts for one fewer validator warning
than Phase 1. Its contents were not used to start a service.

Final `deploy/status.sh` showed a clean detached checkout, free lock,
Astra at its pin and state `ok`. APT and pip inventories matched in clean
SSH shells. The first post-build pip comparison used a ROS-sourced shell,
which changed Python package discovery. The clean-shell repeat compared
the same environment as the baseline and passed. Checksums of 100 files
in the operational checkout and four local config/map/model paths in the
test checkout matched. No robot nodes or motors were started.

**Phase 2 headless acceptance PASS.** The PC and Orin test fixtures
verified recovery under real compiler failure and mock interruption.
Physical robot operation after rollback remains outside headless scope.
Phase 3 has not started.

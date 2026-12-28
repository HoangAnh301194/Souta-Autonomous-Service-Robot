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

Verification: `git submodule status` exits `0` (`-67bef93790c40783cfcd0e768c3219f1323e101b src/ros2_astra_camera`).

## 3. Edge Cases & Safety Guarantees

- **A → B (fail) → C:** Diff is always computed from `LAST_GOOD_COMMIT` (**A**), never from `HEAD` (**B**).
- **C reverts B (`diff(A, C)` empty after failed B):** Update does **not** skip build; it rebuilds `FAILED_PACKAGES` (or full-build if empty) to clear partial artifacts.
- **After build failure:** Workspace is marked `failed` (degraded). We do **not** claim the previous version is still usable with in-place `--symlink-install` until `rollback.sh` or a subsequent `update.sh` passes verification.
- **No destructive automation:** Never runs `git reset --hard`, never deletes local config/maps/models/secrets, never upgrades JetPack/CUDA/TensorRT, never kills or restarts robot processes.
- **Documentation vs runtime `.md`:** `.md` files under `rag_docs/`, `config/`, `my_map/`, `audio/`, `souta_robot/`, `maps/` trigger builds; top-level/docs `.md` skip builds.
- **Deleted/renamed paths under `src/`:** Checked via `git diff --name-only --diff-filter=DR` **before** fast-forwarding (works accurately in `--dry-run`) and triggers full-build fallback.

## 4. Test Matrix & Status

### Automated PC Tests (`./deploy/tests/test_deploy.sh` — isolated temp git repo + mock `colcon`)
**Result: 24 passed, 0 failed.**

Covered:
- Initial update full-build fallback; no-op skip; doc-only skip
- Runtime `rag_docs/*.md` triggers selective build of `robot_ui`
- `dir != pkg_name` (`src/HandWaveDetection_Pose` → `hand_wave_detection`) via `colcon list`
- ROS interface change (`robot_interfaces/msg/Status.msg`) triggers `--packages-above robot_interfaces`
- `--dry-run` leaves HEAD and state untouched
- Build failure marks `failed`, preserves `LAST_GOOD_COMMIT=A`
- `A → B (fail) → C (reverts B)` forces rebuild instead of skipping
- Dependency change and deleted file under `src/` trigger full-build fallback
- `rollback.sh` restores previous good commit and rebuilds cleanly
- Dirty working tree, concurrent `flock`, and fetch failure exit non-zero without mutating workspace
- Untracked `config/llm.local.env`, `my_map/robot.yaml`, `*.engine` preserved untouched

### Real Workspace Read-Only Checks on PC
- `git submodule status`: **PASS** (exit 0)
- `colcon list --base-paths src`: **PASS** (27 packages discovered)
- `./deploy/status.sh`: **PASS** (exit 0, `Submodules: OK`)

### Not Yet Tested (Must NOT be marked PASS)
- **Live `colcon build` baseline benchmark** (incremental `colcon build --symlink-install` vs selective `--packages-above`): **NOT TESTED** in this environment because `/opt/ros/humble/setup.bash` is absent inside the sandbox.
- **Active robot process guard with real running ROS nodes**: **NOT TESTED** on Jetson.
- **Hardware / Jetson Orin Nano end-to-end deployment**: **NOT TESTED**.
- **Real robot operational test after rollback**: **NOT TESTED**.

## 5. Known Risks & Limitations

- `robot_mission_control` and `robot_bringup` do not declare `robot_interfaces` in `package.xml`, so `colcon --packages-above robot_interfaces` relies on Python runtime imports rather than rebuilding those packages explicitly.
- In-place `--packages-above` does not remove stale `install/<deleted_pkg>` artifacts automatically when a package is deleted; inspect `install/` after full-build fallback if a package is removed.
- Phase 1 (`deploy/setup.sh`) must be accepted on Jetson before deploying Phase 2.

## 6. Jetson Orin Nano Acceptance Guide

1. Confirm Phase 1 first:
   ```bash
   ./deploy/setup.sh --dry-run --skip-sim --skip-opencv-pip
   ```
2. Switch to `deployment/native-v1` and verify submodules & status:
   ```bash
   git fetch origin && git checkout deployment/native-v1
   git submodule status
   ./deploy/status.sh
   ```
3. Run baseline incremental build benchmark (record wall time):
   ```bash
   source /opt/ros/humble/setup.bash
   time colcon build --symlink-install
   ```
4. Test dry-run & initial tracked deployment:
   ```bash
   ./deploy/update.sh --dry-run
   ./deploy/update.sh --no-test
   ./deploy/status.sh
   ```
5. Verify selective build on a harmless single-package commit vs plain incremental `colcon build --symlink-install`, and confirm `config/llm.local.env`, `my_map/`, and `*.engine` remain intact.
6. Test rollback dry-run (`./deploy/rollback.sh --dry-run`) and verified rollback (`./deploy/rollback.sh`).
7. Do **not** merge into `main` until Jetson acceptance completes.

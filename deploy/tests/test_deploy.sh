#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Automated PC test suite for deploy/{update,status,rollback}.sh
# Uses an isolated temporary git repository + bare origin + mock colcon.
# Does NOT modify the real Souta workspace, build/, install/, or remote.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP_BASE="$(mktemp -d)"
trap 'rm -rf "${TMP_BASE}"' EXIT

PASS_COUNT=0
FAIL_COUNT=0

assert_eq() {
    local label="$1" actual="$2" expected="$3"
    if [[ "${actual}" == "${expected}" ]]; then
        printf '[PASS] %s\n' "${label}"
        PASS_COUNT=$((PASS_COUNT + 1))
    else
        printf '[FAIL] %s (expected=%q actual=%q)\n' "${label}" "${expected}" "${actual}"
        FAIL_COUNT=$((FAIL_COUNT + 1))
    fi
}

assert_contains() {
    local label="$1" haystack="$2" needle="$3"
    if [[ "${haystack}" == *"${needle}"* ]]; then
        printf '[PASS] %s\n' "${label}"
        PASS_COUNT=$((PASS_COUNT + 1))
    else
        printf '[FAIL] %s (missing %q in output)\n' "${label}" "${needle}"
        printf '%s\n' "--- OUTPUT ---"
        printf '%s\n' "${haystack}"
        printf '%s\n' "--------------"
        FAIL_COUNT=$((FAIL_COUNT + 1))
    fi
}

setup_fixture() {
    local name="$1"
    local dir="${TMP_BASE}/${name}"
    local origin="${TMP_BASE}/${name}-origin.git"
    local ws="${dir}/ws"
    local mock_colcon="${dir}/mock_colcon.sh"
    local colcon_log="${dir}/colcon.log"

    mkdir -p "${dir}" "${ws}"
    git init --bare -b main "${origin}" >/dev/null
    git init -b main "${ws}" >/dev/null
    git -C "${ws}" config user.name "Test"
    git -C "${ws}" config user.email "test@example.com"
    git -C "${ws}" remote add origin "${origin}"

    # Create mock colcon that mimics `colcon list`, `colcon build`, `colcon test`, `colcon test-result`
    cat > "${mock_colcon}" <<EOF
#!/usr/bin/env bash
set -euo pipefail
cmd="\$1"; shift
echo "\${cmd} \$*" >> "${colcon_log}"
case "\${cmd}" in
    list)
        printf 'hand_wave_detection\t${ws}/src/HandWaveDetection_Pose\t(ros.ament_python)\n'
        printf 'robot_interfaces\t${ws}/src/robot_interfaces\t(ros.ament_cmake)\n'
        printf 'robot_ui\t${ws}/src/robot_ui\t(ros.ament_python)\n'
        ;;
    build)
        if [[ "\${MOCK_COLCON_FAIL:-0}" == "1" ]]; then
            echo "mock build failed" >&2
            exit 1
        fi
        exit 0
        ;;
    test|test-result)
        exit 0
        ;;
esac
EOF
    chmod +x "${mock_colcon}"

    # Populate minimal repo structure
    mkdir -p "${ws}/src/HandWaveDetection_Pose" \
             "${ws}/src/robot_interfaces/msg" \
             "${ws}/src/robot_ui/robot_ui/kiosk/rag_docs" \
             "${ws}/deploy/dependencies" \
             "${ws}/docs" \
             "${ws}/config" \
             "${ws}/my_map"

    echo "hand_wave" > "${ws}/src/HandWaveDetection_Pose/node.py"
    echo "string data" > "${ws}/src/robot_interfaces/msg/Status.msg"
    echo "ui" > "${ws}/src/robot_ui/robot_ui/app.py"
    echo "rag" > "${ws}/src/robot_ui/robot_ui/kiosk/rag_docs/faq.md"
    echo "dep" > "${ws}/deploy/dependencies/requirements.txt"
    echo "doc" > "${ws}/readme.md"
    cat > "${ws}/.gitignore" <<'EOF'
/.deploy/
/config/llm.local.env
/my_map/
*.engine
EOF

    cp "${REPO_ROOT}/deploy/update.sh" "${REPO_ROOT}/deploy/status.sh" "${REPO_ROOT}/deploy/rollback.sh" "${ws}/deploy/"
    chmod +x "${ws}/deploy/"*.sh

    git -C "${ws}" add -A
    git -C "${ws}" commit -m "initial" >/dev/null
    git -C "${ws}" push -u origin main >/dev/null 2>&1

    # Add untracked local secrets / maps / models
    echo "LLM_API_KEY=secret" > "${ws}/config/llm.local.env"
    echo "map" > "${ws}/my_map/robot.yaml"
    echo "engine" > "${ws}/yolo11n.engine"

    export WS_FIX="${ws}"
    export ORIGIN_FIX="${origin}"
    export MOCK_COLCON="${mock_colcon}"
    export COLCON_LOG="${colcon_log}"
}

run_update() {
    DEPLOY_WORKSPACE_DIR="${WS_FIX}" \
    DEPLOY_COLCON_BIN="${MOCK_COLCON}" \
    DEPLOY_ROS_SETUP="/nonexistent" \
    DEPLOY_SKIP_PROC_CHECK="1" \
    "${WS_FIX}/deploy/update.sh" "$@"
}

run_rollback() {
    DEPLOY_WORKSPACE_DIR="${WS_FIX}" \
    DEPLOY_COLCON_BIN="${MOCK_COLCON}" \
    DEPLOY_ROS_SETUP="/nonexistent" \
    DEPLOY_SKIP_PROC_CHECK="1" \
    "${WS_FIX}/deploy/rollback.sh" "$@"
}

commit_to_origin() {
    local msg="$1"
    local clone="${TMP_BASE}/push-clone-$$-${RANDOM}"
    git clone "${ORIGIN_FIX}" "${clone}" >/dev/null 2>&1
    git -C "${clone}" config user.name "Dev"
    git -C "${clone}" config user.email "dev@example.com"
    eval "$2"
    git -C "${clone}" add -A
    git -C "${clone}" commit -m "${msg}" >/dev/null
    git -C "${clone}" push origin main >/dev/null 2>&1
    git -C "${clone}" rev-parse HEAD
}

setup_fixture "core"

# 1. Initial update (no state) -> full build
out="$(run_update 2>&1)"
assert_contains "1. Initial update triggers full build" "${out}" "mode=full"
commit_a="$(git -C "${WS_FIX}" rev-parse HEAD)"

# 2. No new commit -> skip build
: > "${COLCON_LOG}"
out="$(run_update 2>&1)"
assert_contains "2. No new commit skips build" "${out}" "mode=skip"

# 3. Doc-only change -> skip build
commit_doc="$(commit_to_origin "update doc" 'echo "doc2" >> "${clone}/readme.md"')"
out="$(run_update 2>&1)"
assert_contains "3. Doc-only change skips build" "${out}" "mode=skip"

# 4. Runtime RAG .md change -> selective build robot_ui
commit_rag="$(commit_to_origin "update rag" 'echo "rag2" >> "${clone}/src/robot_ui/robot_ui/kiosk/rag_docs/faq.md"')"
: > "${COLCON_LOG}"
out="$(run_update 2>&1)"
assert_contains "4. RAG .md change triggers selective build" "${out}" "mode=selective"
assert_contains "4b. RAG .md selects robot_ui" "$(cat "${COLCON_LOG}")" "--packages-above robot_ui"

# 5. Directory != package name -> maps HandWaveDetection_Pose to hand_wave_detection
commit_hw="$(commit_to_origin "update hand wave" 'echo "hw2" >> "${clone}/src/HandWaveDetection_Pose/node.py"')"
: > "${COLCON_LOG}"
out="$(run_update 2>&1)"
assert_contains "5. dir!=pkg maps to hand_wave_detection" "$(cat "${COLCON_LOG}")" "--packages-above hand_wave_detection"

# 6. ROS interface change -> --packages-above robot_interfaces
commit_if="$(commit_to_origin "update interface" 'echo "int32 code" >> "${clone}/src/robot_interfaces/msg/Status.msg"')"
: > "${COLCON_LOG}"
out="$(run_update 2>&1)"
assert_contains "6. ROS interface triggers --packages-above" "$(cat "${COLCON_LOG}")" "--packages-above robot_interfaces"
commit_good_before_fail="${commit_if}"

# 7. --dry-run does not mutate HEAD or state
commit_dry="$(commit_to_origin "dry run target" 'echo "dry" >> "${clone}/src/robot_ui/robot_ui/app.py"')"
out="$(run_update --dry-run 2>&1)"
assert_contains "7. Dry-run shows selective plan" "${out}" "mode=selective"
assert_eq "7b. Dry-run leaves HEAD unchanged" "$(git -C "${WS_FIX}" rev-parse HEAD)" "${commit_if}"

# 8. Build failure A -> B marks state failed & preserves LAST_GOOD_COMMIT=A
set +e
out="$(MOCK_COLCON_FAIL=1 run_update 2>&1)"
rc=$?
set -e
assert_eq "8. Build failure exits non-zero" "${rc}" "1"
# shellcheck source=/dev/null
source "${WS_FIX}/.deploy/state.env"
assert_eq "8b. State status is failed" "${LAST_BUILD_STATUS}" "failed"
assert_eq "8c. LAST_GOOD_COMMIT preserved as A" "${LAST_GOOD_COMMIT}" "${commit_good_before_fail}"

# 9. A -> B(fail) -> C(reverts B so diff(A,C) empty) MUST NOT skip build!
commit_revert="$(commit_to_origin "revert dry" 'sed -i "/^dry$/d" "${clone}/src/robot_ui/robot_ui/app.py"')"
: > "${COLCON_LOG}"
out="$(run_update 2>&1)"
assert_contains "9. Revert after failure forces rebuild (not skip)" "${out}" "mode=selective"
assert_contains "9b. Rebuilds previously failed robot_ui" "$(cat "${COLCON_LOG}")" "robot_ui"

# 10. Dependency change -> full-build fallback
commit_dep="$(commit_to_origin "update dep" 'echo "newpkg" >> "${clone}/deploy/dependencies/requirements.txt"')"
out="$(run_update 2>&1)"
assert_contains "10. Dependency change triggers full build" "${out}" "mode=full"

# 11. Deleted file under src/ -> full-build fallback
commit_del="$(commit_to_origin "delete file" 'rm "${clone}/src/HandWaveDetection_Pose/node.py"')"
out="$(run_update 2>&1)"
assert_contains "11. Deleted file under src triggers full build" "${out}" "mode=full"

# 12. Rollback restores previous good commit (commit_dep)
out="$(run_rollback 2>&1)"
assert_eq "12. Rollback checks out previous good commit" "$(git -C "${WS_FIX}" rev-parse HEAD)" "${commit_dep}"
# Return to main for remaining checks
git -C "${WS_FIX}" checkout main >/dev/null 2>&1

# 13. Dirty working tree -> blocked safely
echo "dirty" >> "${WS_FIX}/readme.md"
set +e
out="$(run_update --skip-fetch 2>&1)"
rc=$?
set -e
assert_eq "13. Dirty working tree exits non-zero" "${rc}" "1"
assert_contains "13b. Dirty working tree message" "${out}" "Working tree is not clean"
git -C "${WS_FIX}" checkout -- readme.md

# 14. Concurrent lock -> blocked
(
    flock -x 9
    set +e
    out="$(run_update --skip-fetch 2>&1)"
    rc=$?
    set -e
    assert_eq "14. Concurrent lock exits non-zero" "${rc}" "1"
    assert_contains "14b. Lock held message" "${out}" "Another deployment is currently running"
) 9>"${WS_FIX}/.deploy/deploy.lock"

# 15. Offline / broken remote -> exits non-zero cleanly
git -C "${WS_FIX}" remote set-url origin "${TMP_BASE}/nonexistent-origin.git"
set +e
out="$(run_update 2>&1)"
rc=$?
set -e
assert_eq "15. Network/fetch failure exits non-zero" "${rc}" "1"
assert_contains "15b. Fetch failure message" "${out}" "git fetch failed"

# 16. Local secrets, maps & models preserved untouched
assert_eq "16a. llm.local.env preserved" "$(cat "${WS_FIX}/config/llm.local.env")" "LLM_API_KEY=secret"
assert_eq "16b. my_map preserved" "$(cat "${WS_FIX}/my_map/robot.yaml")" "map"
assert_eq "16c. model .engine preserved" "$(cat "${WS_FIX}/yolo11n.engine")" "engine"

printf '\n=== Test Summary: %d passed, %d failed ===\n' "${PASS_COUNT}" "${FAIL_COUNT}"
[[ "${FAIL_COUNT}" -eq 0 ]]

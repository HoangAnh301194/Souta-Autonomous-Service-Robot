#!/usr/bin/env bash
set -eo pipefail
repo="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
source /opt/ros/humble/setup.bash
export MAKEFLAGS=-j2 CMAKE_BUILD_PARALLEL_LEVEL=2
root=$(mktemp -d)
printf 'Fixture: %s\n' "$root"
git init -q --bare -b feature/system-packaging "$root/origin.git"
git init -q -b feature/system-packaging "$root/author"
cd "$root/author"
git config user.name Acceptance
git config user.email acceptance@example.invalid
mkdir -p deploy src
cp "$repo"/deploy/{update,status,rollback,build_artifacts}.sh deploy/
chmod +x deploy/*.sh
printf '/build/\n/install/\n/log/\n/.deploy/\n/config/local.env\n/my_map/\n*.engine\n' > .gitignore
package() {
    local name=$1 extra=${2:-}
    mkdir -p "src/$name"
    cat >"src/$name/package.xml" <<EOF
<package format="3"><name>$name</name><version>0.0.0</version><description>Acceptance fixture</description><maintainer email="acceptance@example.invalid">Acceptance</maintainer><license>Apache-2.0</license><buildtool_depend>ament_cmake</buildtool_depend>$extra<export><build_type>ament_cmake</build_type></export></package>
EOF
    printf 'cmake_minimum_required(VERSION 3.8)\nproject(%s)\nfind_package(ament_cmake REQUIRED)\nament_package()\n' "$name" >"src/$name/CMakeLists.txt"
}
package acceptance_interfaces '<buildtool_depend>rosidl_default_generators</buildtool_depend><exec_depend>rosidl_default_runtime</exec_depend><member_of_group>rosidl_interface_packages</member_of_group>'
mkdir src/acceptance_interfaces/msg
printf 'int32 sample\n' >src/acceptance_interfaces/msg/Probe.msg
sed -i '/^ament_package()/i find_package(rosidl_default_generators REQUIRED)\nrosidl_generate_interfaces(${PROJECT_NAME} "msg/Probe.msg")' src/acceptance_interfaces/CMakeLists.txt
package acceptance_cpp '<depend>acceptance_interfaces</depend>'
cat >src/acceptance_cpp/probe.cpp <<'EOF'
#include "acceptance_interfaces/msg/probe.hpp"
int main() { acceptance_interfaces::msg::Probe probe; probe.sample = 0; return probe.sample; }
EOF
sed -i '/^ament_package()/i find_package(acceptance_interfaces REQUIRED)\nadd_executable(probe probe.cpp)\nament_target_dependencies(probe acceptance_interfaces)\ninstall(TARGETS probe DESTINATION lib/${PROJECT_NAME})\nenable_testing()\nadd_test(NAME probe COMMAND probe)' src/acceptance_cpp/CMakeLists.txt
for n in {1..5}; do package "acceptance_extra$n"; done
mkdir -p src/acceptance_python/{resource,acceptance_python}
touch src/acceptance_python/resource/acceptance_python src/acceptance_python/acceptance_python/__init__.py
cat >src/acceptance_python/package.xml <<'EOF'
<package format="3"><name>acceptance_python</name><version>0.0.0</version><description>Acceptance fixture</description><maintainer email="acceptance@example.invalid">Acceptance</maintainer><license>Apache-2.0</license><export><build_type>ament_python</build_type></export></package>
EOF
cat >src/acceptance_python/setup.py <<'EOF'
from setuptools import setup
setup(name='acceptance_python', version='0.0.0', packages=['acceptance_python'],
      data_files=[('share/ament_index/resource_index/packages', ['resource/acceptance_python']),
                  ('share/acceptance_python', ['package.xml'])])
EOF
git remote add origin "$root/origin.git"
publish() {
    git -C "$root/author" add -A
    git -C "$root/author" commit -qm "$1"
    git -C "$root/author" push -q origin feature/system-packaging
}
publish 'isolated fixture for 0304603'
git clone -q "$root/origin.git" "$root/ws"
cd "$root/ws"
mkdir config my_map
printf 'fixture-only\n' > config/local.env
printf 'map\n' > my_map/map.yaml
printf 'model\n' > yolo11n.engine
sha256sum config/local.env my_map/map.yaml yolo11n.engine > "$root/local.sha"
export DEPLOY_SKIP_PROC_CHECK=1
log="$root/out"
run() {
    if ! "$@" >"$log" 2>&1; then tail -70 "$log"; return 1; fi
}
mode() { grep -F "mode=$1" "$log"; }
run ./deploy/update.sh
mode full
a=$(git rev-parse HEAD)
run ./deploy/update.sh
mode skip
printf 'notes\n' > "$root/author/README.md"
publish docs
run ./deploy/update.sh
mode skip
echo '# revision' >> "$root/author/src/acceptance_python/acceptance_python/__init__.py"
publish python
before=$(git rev-parse HEAD)
run ./deploy/update.sh --dry-run
mode selective
test "$before" = "$(git rev-parse HEAD)"
run ./deploy/update.sh
mode selective
grep -F -- '--packages-above acceptance_python' "$log"
for pair in 1 2 3; do
    order=(selective normal)
    if [[ "$pair" == 2 ]]; then order=(normal selective); fi
    for scope in "${order[@]}"; do
        flags=()
        if [[ "$scope" == selective ]]; then flags=(--packages-above acceptance_python); fi
        TIMEFORMAT="BENCHMARK $pair $scope %3R seconds"
        { time colcon build --symlink-install --parallel-workers 2 --event-handlers desktop_notification- "${flags[@]}" >"$root/bench.log" 2>&1; } 2>"$root/time"
        cat "$root/time"
        grep -E 'Summary:' "$root/bench.log"
    done
done
echo '// C++ edit' >> "$root/author/src/acceptance_cpp/probe.cpp"
publish cpp
run ./deploy/update.sh
mode selective
printf 'string extra\n' >> "$root/author/src/acceptance_interfaces/msg/Probe.msg"
publish interface
run ./deploy/update.sh
mode selective
grep -F 'Starting >>> acceptance_cpp' "$log"
installed=$(find install/acceptance_interfaces -name probe.hpp -print -quit)
test -n "$installed"
./install/acceptance_cpp/lib/acceptance_cpp/probe
good=$(git rev-parse HEAD)
printf '\n#error intended fixture build failure\n' >> "$root/author/src/acceptance_cpp/probe.cpp"
publish broken_cpp
if ./deploy/update.sh >"$log" 2>&1; then exit 1; fi
grep -E 'intended fixture build failure|Workspace is marked' "$log" | tail -4
grep -Fx "LAST_GOOD_COMMIT=\"$good\"" .deploy/state.env
mkdir -p install/stale
touch install/stale/fixture-marker
git -C "$root/author" revert --no-edit HEAD >/dev/null
git -C "$root/author" push -q origin feature/system-packaging
run ./deploy/update.sh
mode full
grep -F 'Preserving superseded build outputs' "$log"
test ! -e install/stale/fixture-marker
find .deploy -path '*/stale/fixture-marker' -print | grep -q .
./install/acceptance_cpp/lib/acceptance_cpp/probe
(
    cd "$root/author"
    package acceptance_added
)
publish add_pkg
run ./deploy/update.sh
mode full
test -d install/acceptance_added
git -C "$root/author" rm -qr src/acceptance_extra5
publish remove_pkg
run ./deploy/update.sh
mode full
test ! -e install/acceptance_extra5
git -C "$root/author" mv src/acceptance_extra4 src/acceptance_renamed
sed -i 's/acceptance_extra4/acceptance_renamed/g' "$root/author"/src/acceptance_renamed/{CMakeLists.txt,package.xml}
publish rename_pkg
run ./deploy/update.sh
mode full
test ! -e install/acceptance_extra4
test -d install/acceptance_renamed
run ./deploy/rollback.sh --to "$good"
test "$(git rev-parse HEAD)" = "$good"
grep -F 'Rollback verified and complete' "$log"
test -d install/acceptance_extra5
test ! -e install/acceptance_renamed
sha256sum -c "$root/local.sha"
test -z "$(git status --porcelain)"
printf 'REAL COLCON ACCEPTANCE PASS (initial fixture %s)\n' "$a"

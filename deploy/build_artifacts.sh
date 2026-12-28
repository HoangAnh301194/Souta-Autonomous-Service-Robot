#!/usr/bin/env bash
# Preserve generated outputs before a recovery or a build that removes sources.
archive_build_artifacts() {
    local workspace="$1" state_dir="$2" artifact archive=""
    for artifact in build install; do
        if [[ -e "${workspace}/${artifact}" || -L "${workspace}/${artifact}" ]]; then
            if [[ -z "${archive}" ]]; then
                archive="$(mktemp -d "${state_dir}/artifacts.XXXXXX")" || return 1
                touch "${archive}/COLCON_IGNORE" || return 1
                printf '[INFO] Preserving superseded build outputs in %s\n' "${archive}"
            fi
            mv -- "${workspace}/${artifact}" "${archive}/" || return 1
        fi
    done
}

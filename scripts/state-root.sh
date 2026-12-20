#!/usr/bin/env bash
# Canonical state-root resolver for shell scripts (D-027 contract).
#
# Source this file, then call:
#   taw_resolve_state_root "<repo_root>"     # absolute validated state root
#   taw_tkv_state_root "<repo_root>"         # Teacher Knowledge Vault state dir
#   taw_abs_from_repo "<repo_root>" "<path>" # absolute path for a repo-relative path
#
# Contract:
#   - When TAW_STATE_ROOT is unset, callers keep their historical default
#     (the checkout-relative ".local" layout). Production defaults are unchanged.
#   - When TAW_STATE_ROOT is set it selects the one state root. It must be a
#     non-empty absolute path, must not be the filesystem root, must be a
#     directory (created if missing), and must be writable. Invalid values fail
#     clearly with exit status 2; there is no silent fallback to another
#     persistent state directory.
#   - Existing user data is never migrated or deleted by these helpers.

taw_state_root_error() {
  printf 'FAIL: state-root configuration error: %s\n' "$1" >&2
}

taw_resolve_state_root() {
  local repo_root="$1"
  local root probe
  if [[ -n "${TAW_STATE_ROOT+x}" ]]; then
    if [[ -z "${TAW_STATE_ROOT}" ]]; then
      taw_state_root_error "TAW_STATE_ROOT is set but empty; refusing to fall back to another persistent directory"
      return 2
    fi
    case "${TAW_STATE_ROOT}" in
      /*) ;;
      *)
        taw_state_root_error "TAW_STATE_ROOT must be an absolute path: ${TAW_STATE_ROOT}"
        return 2
        ;;
    esac
    root="${TAW_STATE_ROOT}"
    while [[ "${root}" != "/" && "${root}" == */ ]]; do
      root="${root%/}"
    done
    if [[ "${root}" == "/" ]]; then
      taw_state_root_error "TAW_STATE_ROOT must not be the filesystem root"
      return 2
    fi
    if [[ -e "${root}" && ! -d "${root}" ]]; then
      taw_state_root_error "TAW_STATE_ROOT exists and is not a directory: ${root}"
      return 2
    fi
    if ! mkdir -p "${root}" 2>/dev/null; then
      taw_state_root_error "TAW_STATE_ROOT cannot be created: ${root}"
      return 2
    fi
    if [[ ! -w "${root}" || ! -x "${root}" ]]; then
      taw_state_root_error "TAW_STATE_ROOT is not writable: ${root}"
      return 2
    fi
    probe="${root}/.taw-state-root-write-check.$$"
    if ! ( : > "${probe}" ) 2>/dev/null; then
      taw_state_root_error "TAW_STATE_ROOT is not writable: ${root}"
      return 2
    fi
    rm -f "${probe}"
    printf '%s\n' "${root}"
    return 0
  fi
  printf '%s/.local\n' "${repo_root%/}"
}

taw_tkv_state_root() {
  local repo_root="$1"
  local resolved
  if [[ -n "${TAW_STATE_ROOT+x}" ]]; then
    resolved="$(taw_resolve_state_root "${repo_root}")" || return 2
    printf '%s/teacher-knowledge-vault\n' "${resolved}"
  else
    printf '.local/teacher-knowledge-vault\n'
  fi
}

taw_abs_from_repo() {
  local repo_root="$1"
  local path="$2"
  case "${path}" in
    /*) printf '%s\n' "${path}" ;;
    *) printf '%s/%s\n' "${repo_root%/}" "${path#./}" ;;
  esac
}

#!/usr/bin/env bash
# Canonical state-root resolver for shell scripts (D-027 contract).
#
# Source this file, then call:
#   taw_resolve_state_root "<repo_root>"     # absolute validated state root
#   taw_tkv_state_root "<repo_root>"         # Teacher Knowledge Vault state dir
#   taw_abs_from_repo "<repo_root>" "<path>" # absolute path for a repo-relative path
#
# Contract (shared with scripts/canvas_planner/state_root.py):
#   - When TAW_STATE_ROOT is unset, callers keep their historical default
#     (the checkout-relative ".local" layout). Production defaults are unchanged.
#   - When TAW_STATE_ROOT is set it selects the one state root. It must be a
#     non-empty literal absolute path (tilde "~" is not expanded), must not be
#     the filesystem root after canonicalization (including "/", "/tmp/.." and
#     symlinks resolving to "/"), must be a directory (created if missing), and
#     must be writable. Invalid values fail clearly with exit status 2; there is
#     no silent fallback to another persistent state directory.
#   - Canonicalization resolves ".."/"." components and symlinks so the shell
#     and Python implementations return the same canonical absolute path.
#   - Writability is probed with a unique mktemp file (never a shared/PID name),
#     so concurrent callers never collide; the probe is removed before return.
#   - Existing user data is never migrated or deleted by these helpers.

taw_state_root_error() {
  printf 'FAIL: state-root configuration error: %s\n' "$1" >&2
}

_taw_lexical_normalize() {
  local path="$1"
  local -a raw_parts
  local -a parts
  local seg out=""
  local i=0
  local IFS='/'
  read -r -a raw_parts <<< "${path}"
  parts=()
  while [[ "${i}" -lt "${#raw_parts[@]}" ]]; do
    seg="${raw_parts[${i}]}"
    i=$((i + 1))
    case "${seg}" in
      ''|'.') ;;
      '..')
        if [[ "${#parts[@]}" -gt 0 ]]; then
          unset "parts[$(( ${#parts[@]} - 1 ))]"
        fi
        ;;
      *) parts[${#parts[@]}]="${seg}" ;;
    esac
  done
  i=0
  while [[ "${i}" -lt "${#parts[@]}" ]]; do
    out="${out}/${parts[${i}]}"
    i=$((i + 1))
  done
  [[ -z "${out}" ]] && out="/"
  printf '%s\n' "${out}"
}

taw_resolve_state_root() {
  local repo_root="$1"
  local root resolved probe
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
    root="$(_taw_lexical_normalize "${TAW_STATE_ROOT}")"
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
    if ! resolved="$(cd "${root}" 2>/dev/null && pwd -P)"; then
      taw_state_root_error "TAW_STATE_ROOT cannot be resolved: ${root}"
      return 2
    fi
    if [[ "${resolved}" == "/" ]]; then
      taw_state_root_error "TAW_STATE_ROOT must not be the filesystem root"
      return 2
    fi
    if [[ ! -w "${resolved}" || ! -x "${resolved}" ]]; then
      taw_state_root_error "TAW_STATE_ROOT is not writable: ${resolved}"
      return 2
    fi
    if ! probe="$(mktemp "${resolved}/.taw-state-root-write-check.XXXXXX" 2>/dev/null)"; then
      taw_state_root_error "TAW_STATE_ROOT is not writable: ${resolved}"
      return 2
    fi
    if ! rm -f "${probe}" 2>/dev/null; then
      taw_state_root_error "TAW_STATE_ROOT write-check cleanup failed: ${probe}"
      return 2
    fi
    printf '%s\n' "${resolved}"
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

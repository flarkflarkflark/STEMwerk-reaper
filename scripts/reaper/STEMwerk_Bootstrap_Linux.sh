#!/bin/sh
set -u

# Issue #137: refuse to run on a system that is provably macOS, before any
# argument is read and before any directory, log or state file is touched.
if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
  echo "STEMwerk: STEMwerk_Bootstrap_Linux.sh is the Linux runtime setup, but this system is macOS. Nothing was changed. Run STEMwerk Setup from REAPER; it starts the macOS setup." >&2
  exit 64
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
BUNDLED_CORE_DIR="${SCRIPT_DIR}/vendor/stemwerk-core"
BUNDLED_PAYLOAD_DIR="${SCRIPT_DIR}/_bundled"
PINNED_TORCH_VERSION="2.5.1"
PINNED_TORCHAUDIO_VERSION="2.5.1"
PINNED_TORCHVISION_VERSION="0.20.1"
ROCM7_GFX1201_TORCH_VERSION="2.10.0"
ROCM7_GFX1201_TORCHAUDIO_VERSION="2.10.0"
ROCM7_GFX1201_TORCHVISION_VERSION="0.25.0"
PINNED_NUMPY_VERSION="1.26.4"
PINNED_NUMBA_VERSION="0.59.1"
PINNED_LLVM_VERSION="0.42.0"
PINNED_IMAGEIO_FFMPEG_VERSION="0.6.0"
DRUMSEP_AUDIO_SEPARATOR_VERSION="0.34.1"
DRUMSEP_NUMPY_VERSION="2.4.6"
DRUMSEP_ONNXRUNTIME_VERSION="1.26.0"
DRUMSEP_ONNX_VERSION="1.21.0"
DRUMSEP_ONNX2TORCH_VERSION="1.5.15"
DRUMSEP_ONNX2TORCH_PY313_VERSION="1.6.0"
DRUMSEP_TORCH_VERSION="2.12.0"
DRUMSEP_TORCHVISION_VERSION="0.27.0"
DRUMSEP_CPU_TORCH_INDEX_URL="https://download.pytorch.org/whl/cpu"
DRUMSEP_NUMBA_VERSION="0.65.1"
DRUMSEP_ROCM_TORCH_VERSION="2.9.1+rocm6.4"
DRUMSEP_ROCM_TORCHVISION_VERSION="0.24.1+rocm6.4"
DRUMSEP_ROCM_TORCHAUDIO_VERSION="2.9.1+rocm6.4"
DRUMSEP_ROCM_TORCH_INDEX_URL="https://download.pytorch.org/whl/rocm6.4"
DRUMSEP_ROCM7_GFX1201_TORCH_VERSION="2.10.0+rocm7.0"
DRUMSEP_ROCM7_GFX1201_TORCHVISION_VERSION="0.25.0+rocm7.0"
DRUMSEP_ROCM7_GFX1201_TORCHAUDIO_VERSION="2.10.0+rocm7.0"
DRUMSEP_ROCM7_GFX1201_TORCH_INDEX_URL="https://download.pytorch.org/whl/rocm7.0"
DRUMSEP_ROCM_MIN_FREE_GB="20"
DRUMSEP_MODEL_FILE="aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
DRUMSEP_MODEL_YAML="aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml"

RUNTIME_BASE=""
STATE_FILE=""
LOG_FILE=""
MODE="repair"
COMPONENT_BACKEND=""
DRUMSEP_VERIFY_SOURCE=""
DRUMSEP_VERIFY_CPU="no"
OPTIONAL_MODEL_ID=""
OPTIONAL_MODEL_CONSENT=""
CORE_MODEL_PREFETCH_STATUS="missing"
CORE_MODEL_PREFETCH_DETAIL=""
# Resolver authorization state is owned by this script, never inherited: a
# torch-profile bucket, active cache or constraint digest from the launching
# environment must not authorize artifact sources before preparation sets it.
STEMWERK_ACTIVE_MAIN_TORCH_CACHE=""
STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
STEMWERK_MAIN_TORCH_PROFILE=""
STEMWERK_DRUMSEP_TORCH_PROFILE=""
STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256=""
DRUMSEP_CONSTRAINTS_FILE=""
DRUMSEP_CONSTRAINTS_SHA256=""
DRUMSEP_CONSTRAINTS_MODE=""
DRUMSEP_CONSTRAINTS_PROFILE=""
DRUMSEP_ACTIVE_ROCM_STACK_POLICY=""
ROCM_RUNTIME=""
CUDA_PROFILE_NAME=""

while [ $# -gt 0 ]; do
  case "$1" in
    --runtime-base) RUNTIME_BASE="$2"; shift 2 ;;
    --state-file) STATE_FILE="$2"; shift 2 ;;
    --log-file) LOG_FILE="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --component-backend) COMPONENT_BACKEND="$2"; shift 2 ;;
    --drumsep-source) DRUMSEP_VERIFY_SOURCE="$2"; shift 2 ;;
    --verify-drumsep-cpu) DRUMSEP_VERIFY_CPU="yes"; shift ;;
    --rocm-runtime) ROCM_RUNTIME="$2"; shift 2 ;;
    --cuda-profile) CUDA_PROFILE_NAME="$2"; shift 2 ;;
    --model) OPTIONAL_MODEL_ID="${2:-}"; if [ $# -ge 2 ]; then shift 2; else shift; fi ;;
    --consent) OPTIONAL_MODEL_CONSENT="${2:-}"; if [ $# -ge 2 ]; then shift 2; else shift; fi ;;
    *) shift ;;
  esac
done

case "${COMPONENT_BACKEND}" in
  ""|cpu|rocm|cuda) ;;
  *) exit 64 ;;
esac
# Component Setup names the runtime for every AMD card except the RX 9070: "rocm7" is the
# PyTorch 2.10 runtime, "legacy" the PyTorch 2.5.1 runtime for the RX Vega and Radeon VII.
case "${ROCM_RUNTIME}" in
  ""|rocm7|legacy) ;;
  *) exit 64 ;;
esac
# "cu126" is the CUDA PyTorch for the GTX 900 and 10 series.
case "${CUDA_PROFILE_NAME}" in
  ""|cu126) ;;
  *) exit 64 ;;
esac
if [ "${MODE}" = "component-main" ] && [ -z "${COMPONENT_BACKEND}" ]; then exit 64; fi
if [ "${MODE}" = "drumsep-cuda-runtime" ] && [ "${COMPONENT_BACKEND}" != "cuda" ]; then exit 64; fi

if [ -z "${LOG_FILE}" ]; then
  LOG_FILE="/dev/null"
fi

log() {
  if [ -n "${LOG_FILE}" ]; then
    printf "%s\n" "$*" >> "$LOG_FILE"
  fi
}

# --- install-model mode (P3b) ------------------------------------------------
# Self-contained early exit, identical in the Linux and macOS bootstraps: runs the
# shared model provisioner (the single owner of download + verification) for ONE
# optional model and records its exit code. It touches no venv, no runtime state
# and no bootstrap.env; a failed model never affects the runtime. The consent is
# an explicit --consent argument handed over by the Setup UI after a Yes; this
# script never invents one, and the provisioner refuses without it (exit 20).
optional_model_status_name() {
  case "$1" in
    0) echo "installed" ;;
    10) echo "already_installed" ;;
    20) echo "declined_no_consent" ;;
    21) echo "blocked_processing_context" ;;
    30) echo "network_error" ;;
    31) echo "verification_failed" ;;
    32) echo "quarantined" ;;
    33) echo "insufficient_space" ;;
    34) echo "io_error" ;;
    130) echo "interrupted" ;;
    *) echo "error" ;;
  esac
}

write_optional_model_state() {
  # $1 exit code, $2 status name
  [ -n "${STATE_FILE}" ] || return 0
  _om_status="failed"
  case "$1" in 0|10) _om_status="ok" ;; esac
  {
    echo "STATUS=${_om_status}"
    echo "STATUS_REASON=$2"
    echo "MODE=install-model"
    echo "OPTIONAL_MODEL_ID=${OPTIONAL_MODEL_ID}"
    echo "OPTIONAL_MODEL_EXIT=$1"
    echo "OPTIONAL_MODEL_STATUS=$2"
  } > "${STATE_FILE}"
}

run_install_model_only() {
  # The id is written to the state file and the log: accept only the id alphabet,
  # never echo anything else (a hand-run call could otherwise forge state lines).
  case "${OPTIONAL_MODEL_ID}" in
    *[!A-Za-z0-9_-]*)
      OPTIONAL_MODEL_ID=""
      log "Optional model install not started: invalid model id"
      write_optional_model_state 1 "error"
      return 1
      ;;
  esac
  log "Optional model install requested: model=${OPTIONAL_MODEL_ID:-none}"
  _om_py=""
  if [ -n "${RUNTIME_BASE}" ] && [ -x "${RUNTIME_BASE}/.venv/bin/python" ]; then
    _om_py="${RUNTIME_BASE}/.venv/bin/python"
  else
    _om_py="$(command -v python3 2>/dev/null || true)"
  fi
  _om_tool="${SCRIPT_DIR}/_internal/stemwerk_model_provision.py"
  if [ -z "${OPTIONAL_MODEL_ID}" ] || [ -z "${_om_py}" ] || [ ! -f "${_om_tool}" ]; then
    log "Optional model install not started: missing model id, Python or model tool"
    write_optional_model_state 1 "error"
    return 1
  fi
  PYTHONDONTWRITEBYTECODE=1 "${_om_py}" -I -B "${_om_tool}" install \
    --model "${OPTIONAL_MODEL_ID}" --consent "${OPTIONAL_MODEL_CONSENT}" >> "${LOG_FILE}" 2>&1
  _om_rc=$?
  _om_name="$(optional_model_status_name "${_om_rc}")"
  log "Optional model install finished: exit=${_om_rc} status=${_om_name}"
  write_optional_model_state "${_om_rc}" "${_om_name}"
  case "${_om_rc}" in 0|10) return 0 ;; esac
  return 1
}

if [ "${MODE}" = "install-model" ]; then
  run_install_model_only
  exit $?
fi
# --- end install-model mode ----------------------------------------------------

log_stage() {
  log "================================================================================"
  log "STAGE: $*"
}

log_step() {
  log " - $*"
}

is_core_source_bundle() {
  [ -n "${1:-}" ] \
    && [ -f "$1/pyproject.toml" ] \
    && [ -f "$1/src/stemwerk_core/__init__.py" ] \
    && [ -f "$1/src/stemwerk_core/separator.py" ]
}

model_cache_dir() {
  if [ -n "${COMPONENT_BACKEND}" ] && [ -n "${AUDIO_SEPARATOR_MODEL_DIR:-}" ]; then
    printf '%s\n' "${AUDIO_SEPARATOR_MODEL_DIR}"
    return
  fi
  if [ -n "${XDG_DATA_HOME:-}" ]; then
    printf "%s/STEMwerk/models\n" "${XDG_DATA_HOME}"
  else
    printf "%s/.local/share/STEMwerk/models\n" "${HOME:-/tmp}"
  fi
}

bundled_main_wheelhouse_dir() {
  if [ -d "${BUNDLED_PAYLOAD_DIR}/wheels/main" ]; then
    printf "%s/wheels/main\n" "${BUNDLED_PAYLOAD_DIR}"
    return 0
  fi
  if [ -n "${STEMWERK_ACTIVE_MAIN_TORCH_CACHE:-}" ] && [ -d "${STEMWERK_ACTIVE_MAIN_TORCH_CACHE}" ]; then
    printf "%s\n" "${STEMWERK_ACTIVE_MAIN_TORCH_CACHE}"
    return 0
  fi
  return 1
}

bundled_drumsep_wheelhouse_dir() {
  if [ -d "${BUNDLED_PAYLOAD_DIR}/drumsep-wheels" ]; then
    printf "%s/drumsep-wheels\n" "${BUNDLED_PAYLOAD_DIR}"
    return 0
  fi
  return 1
}

append_find_links_args() {
  _scope="$1"
  shift
  _dirs=""
  case "${_scope}" in
    main)
      _dir="$(bundled_main_wheelhouse_dir || true)"
      [ -n "${_dir}" ] && _dirs="${_dir}"
      ;;
    drumsep)
      _dir="$(bundled_drumsep_wheelhouse_dir || true)"
      [ -n "${_dir}" ] && _dirs="${_dir}"
      ;;
  esac
  if [ -z "${_dirs}" ]; then
    return 0
  fi
  set -- "$@" --no-index --find-links "${_dirs}"
  printf "%s\n" "$*"
}

stemwerk_wheelcache_dir() {
  if [ -n "${STEMWERK_WHEEL_CACHE_DIR:-}" ]; then
    printf "%s\n" "${STEMWERK_WHEEL_CACHE_DIR}"
  elif [ -n "${RUNTIME_BASE:-}" ]; then
    printf "%s/wheelcache\n" "${RUNTIME_BASE}"
  fi
}

wheelcache_pip_available() {
  _wc_helper="${SCRIPT_DIR}/_internal/stemwerk_wheel_cache.py"
  _wc_dir="$(stemwerk_wheelcache_dir || true)"
  [ -n "${_wc_dir}" ] && [ -f "${_wc_helper}" ]
}

prepare_main_torch_wheelcache() {
  _pm_mode="$1"
  _pm_idx="${2:-}"
  STEMWERK_ACTIVE_MAIN_TORCH_CACHE=""
  wheelcache_pip_available || return 0
  _wc_dir="$(stemwerk_wheelcache_dir)"
  _wc_helper="${SCRIPT_DIR}/_internal/stemwerk_wheel_cache.py"
  _pm_t="torch==${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}}"
  _pm_v="torchvision==${ACTIVE_TORCHVISION_VERSION:-${PINNED_TORCHVISION_VERSION}}"
  _pm_a="torchaudio==${ACTIVE_TORCHAUDIO_VERSION:-${PINNED_TORCHAUDIO_VERSION}}"
  set --
  if [ -d "${BUNDLED_PAYLOAD_DIR}/wheels/main" ]; then
    set -- --find-links "${BUNDLED_PAYLOAD_DIR}/wheels/main"
  fi
  # F1: the CUDA profile bucket is filled from its verified runtime lock only.
  _pm_lock=""
  if [ "${_pm_mode}" = "cuda" ] && [ -n "${_pm_idx}" ] \
      && command -v is_managed_python_312_linux_x86_64 >/dev/null 2>&1 && is_managed_python_312_linux_x86_64; then
    _pm_lock="${_pm_idx##*/}"
  fi
  if [ -n "${_pm_idx}" ]; then
    STEMWERK_ACTIVE_MAIN_TORCH_CACHE="$("${VENV_PY}" -B "${_wc_helper}" pip-install --prepare-only ${_pm_lock:+--runtime-lock "${_pm_lock}"} --python "${VENV_PY}" --cache-dir "${_wc_dir}" --backend "${_pm_mode}" -- "$@" --index-url "${_pm_idx}" "${_pm_t}" "${_pm_v}" "${_pm_a}" 2>>"${LOG_FILE}" || true)"
  elif [ "${_pm_mode}" = "cpu" ]; then
    STEMWERK_ACTIVE_MAIN_TORCH_CACHE="$("${VENV_PY}" -B "${_wc_helper}" pip-install --prepare-only --python "${VENV_PY}" --cache-dir "${_wc_dir}" --backend cpu -- "$@" --index-url "https://download.pytorch.org/whl/cpu" "${_pm_t}" "${_pm_v}" "${_pm_a}" 2>>"${LOG_FILE}" || true)"
  elif [ "${_pm_mode}" = "cuda" ]; then
    STEMWERK_ACTIVE_MAIN_TORCH_CACHE="$("${VENV_PY}" -B "${_wc_helper}" pip-install --prepare-only --python "${VENV_PY}" --cache-dir "${_wc_dir}" --backend "${_pm_mode}" -- "$@" --index-url "https://pypi.org/simple" "${_pm_t}" "${_pm_v}" "${_pm_a}" 2>>"${LOG_FILE}" || true)"
  else
    STEMWERK_ACTIVE_MAIN_TORCH_CACHE="$("${VENV_PY}" -B "${_wc_helper}" pip-install --prepare-only --python "${VENV_PY}" --cache-dir "${_wc_dir}" --backend "${_pm_mode}" -- "$@" "${_pm_t}" "${_pm_v}" "${_pm_a}" 2>>"${LOG_FILE}" || true)"
  fi
}

prepare_drumsep_torch_wheelcache() {
  _pd_mode="$1"
  _pd_py="$2"
  _pd_idx="${3:-}"
  STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
  wheelcache_pip_available || return 0
  [ -n "${_pd_py}" ] && [ -x "${_pd_py}" ] || return 1
  _wc_dir="$(stemwerk_wheelcache_dir)"
  _wc_helper="${SCRIPT_DIR}/_internal/stemwerk_wheel_cache.py"
  _pd_out=""
  _pd_rc=0
  set --
  if [ -d "${BUNDLED_PAYLOAD_DIR}/drumsep-wheels" ]; then
    set -- --find-links "${BUNDLED_PAYLOAD_DIR}/drumsep-wheels"
  fi
  if [ "${_pd_mode}" = "rocm" ]; then
    _pd_idx="${_pd_idx:-${DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL}}"
    _pd_t="torch==${DRUMSEP_ACTIVE_ROCM_TORCH_VERSION}"
    _pd_v="torchvision==${DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION}"
    _pd_a="torchaudio==${DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION}"
    _pd_out="$("${_pd_py}" -B "${_wc_helper}" pip-install --prepare-only --python "${_pd_py}" --cache-dir "${_wc_dir}" --backend rocm -- "$@" --index-url "${_pd_idx}" "${_pd_t}" "${_pd_v}" "${_pd_a}" 2>>"${_drumsep_log:-${LOG_FILE}}")" || _pd_rc=$?
  else
    _pd_idx="${_pd_idx:-${DRUMSEP_CPU_TORCH_INDEX_URL}}"
    _pd_t="torch==${DRUMSEP_TORCH_VERSION}+cpu"
    _pd_v="torchvision==${DRUMSEP_TORCHVISION_VERSION}+cpu"
    _pd_out="$("${_pd_py}" -B "${_wc_helper}" pip-install --prepare-only --python "${_pd_py}" --cache-dir "${_wc_dir}" --backend cpu -- "$@" --index-url "${_pd_idx}" "${_pd_t}" "${_pd_v}" 2>>"${_drumsep_log:-${LOG_FILE}}")" || _pd_rc=$?
  fi
  if [ "${_pd_rc}" -ne 0 ] || [ -z "${_pd_out}" ] || [ ! -d "${_pd_out}" ]; then
    log_step "drumsep_torch_wheelcache_prepare_failed mode=${_pd_mode} rc=${_pd_rc}"
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    return 1
  fi
  STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE="${_pd_out}"
  return 0
}

offline_policy_active() {
  # The one offline policy for every Linux provisioning route, identical to
  # the managed helper's is_offline_env(): STEMWERK_OFFLINE or HF_HUB_OFFLINE
  # set to 1/true/yes/on, case-insensitive, surrounding whitespace ignored.
  for _op_value in "${STEMWERK_OFFLINE:-}" "${HF_HUB_OFFLINE:-}"; do
    case "$(printf '%s' "${_op_value}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' | tr '[:upper:]' '[:lower:]')" in
      1|true|yes|on) return 0 ;;
    esac
  done
  return 1
}

isolated_pip() {
  # Direct pip without the managed wheelcache (helper unavailable or the
  # legacy explicit-index fallback). pip configuration files and PIP_*
  # variables are never artifact sources: PIP_CONFIG_FILE=/dev/null skips
  # every configuration file and --isolated ignores the environment.
  # These routes are an explicit online-only exception without verified
  # staging; under the offline policy they refuse instead of reaching a network.
  _ip_py="$1"
  _ip_cmd="$2"
  shift 2
  if offline_policy_active; then
    log_step "offline_direct_pip_refused: ${_ip_cmd} requires the verified wheelcache under the offline policy"
    return 1
  fi
  if [ "${STEMWERK_WHEELCACHE_PREFLIGHT:-}" = "1" ]; then
    log_step "offline_preflight_unavailable: direct pip cannot be checked without installing"
    return 1
  fi
  PIP_CONFIG_FILE=/dev/null "${_ip_py}" -m pip "${_ip_cmd}" --isolated --disable-pip-version-check "$@"
}

pip_install_with_scope() {
  _scope="$1"
  _py="$2"
  shift 2
  # Binary policy must also see the reviewed managed diffq wheel when pip
  # download resolves dependencies independently of the installed environment.
  if [ "${_scope}" = "main" ] && command -v is_managed_python_312_linux_x86_64 >/dev/null 2>&1 && is_managed_python_312_linux_x86_64; then
    _vendor_wheels="${SCRIPT_DIR}/vendor/wheels/linux-x86_64-cp312"
    if [ -d "${_vendor_wheels}" ]; then
      set -- --find-links "${_vendor_wheels}" "$@"
    fi
  fi
  # _dir is an installer bundle wheelhouse only; a managed cache bucket is
  # never passed as a bundle. The operation's torch profile (the bucket slug it
  # selected) is declared to the helper, which admits that sibling bucket only.
  _dir=""
  _active=""
  _profile=""
  case "${_scope}" in
    main)
      [ -d "${BUNDLED_PAYLOAD_DIR}/wheels/main" ] && _dir="${BUNDLED_PAYLOAD_DIR}/wheels/main"
      _active="${STEMWERK_ACTIVE_MAIN_TORCH_CACHE:-}"
      _profile="${STEMWERK_MAIN_TORCH_PROFILE:-}"
      ;;
    drumsep)
      _dir="$(bundled_drumsep_wheelhouse_dir || true)"
      _active="${STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE:-}"
      _profile="${STEMWERK_DRUMSEP_TORCH_PROFILE:-}"
      if [ "${COMPONENT_BACKEND}" = "cuda" ] && [ -z "${_dir}" ]; then
        # PyPI resolution also needs plain dependencies cached with the CUDA stack.
        _profile="${SELECTED_TORCH_INDEX##*/}"
        _active="$(stemwerk_wheelcache_dir)/cp312-linux_x86_64/${_profile}"
      fi
      ;;
  esac
  if [ -n "${_active}" ] && [ "${_active}" != "${_dir}" ] && [ -d "${_active}" ]; then
    set -- --find-links "${_active}" "$@"
    _profile="$(basename "${_active}")"
  fi
  if wheelcache_pip_available; then
    _wc_dir="$(stemwerk_wheelcache_dir)"
    _wc_helper="${SCRIPT_DIR}/_internal/stemwerk_wheel_cache.py"
    if [ -n "${_dir}" ]; then
      set -- --find-links "${_dir}" "$@"
    fi
    set -- -- "$@"
    if [ -n "${_profile}" ] && [ "${_profile}" != "pypi" ]; then
      set -- --torch-bucket "${_profile}" "$@"
    fi
    if [ -n "${STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256:-}" ]; then
      set -- --constraints-sha256 "${STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256}" "$@"
    fi
    # STEMWERK_WHEELCACHE_PREFLIGHT=1 resolves the complete closure from
    # verified sources without installing, so callers can establish
    # feasibility before they change an existing runtime.
    if [ "${STEMWERK_WHEELCACHE_PREFLIGHT:-}" = "1" ]; then
      set -- --prepare-only "$@"
    fi
    # F1: the main CUDA runtime is governed by the verified runtime lock of its
    # torch profile. Every torch-family or CUDA distribution must be a locked
    # file from its locked origin; the helper refuses any other.
    if [ "${_scope}" = "drumsep" ] && [ "${COMPONENT_BACKEND}" = "cuda" ]; then
      is_managed_python_312_linux_x86_64 || return 4
      set -- --runtime-lock "${SELECTED_TORCH_INDEX##*/}" "$@"
    elif [ "${_scope}" = "main" ] && [ "${BACKEND:-${COMPONENT_BACKEND:-}}" = "cuda" ] && [ -n "${SELECTED_TORCH_INDEX:-}" ] \
        && command -v is_managed_python_312_linux_x86_64 >/dev/null 2>&1 && is_managed_python_312_linux_x86_64; then
      set -- --runtime-lock "${SELECTED_TORCH_INDEX##*/}" "$@"
    fi
    _wc_rc=0
    "${_py}" -B "${_wc_helper}" pip-install --python "${_py}" --cache-dir "${_wc_dir}" --backend "${BACKEND:-${COMPONENT_BACKEND:-}}" "$@" || _wc_rc=$?
    # Status 4 is a policy refusal (unapproved origin, wrong backend artifact,
    # runtime lock violation). It is never retried another way.
    if [ "${_wc_rc}" -eq 4 ]; then
      log_step "wheelcache_policy_refusal: ${_scope} provisioning stopped; no fallback is attempted"
      set_status "deps_failed" "wheelcache_policy_refusal"
      exit 1
    fi
    return "${_wc_rc}"
  fi
  if [ -n "${_dir}" ] || { [ "${_scope}" = "drumsep" ] && [ "${COMPONENT_BACKEND}" = "cuda" ]; }; then
    log_step "wheelcache_bundle_integrity: verified wheelcache helper unavailable"
    return 3
  fi
  isolated_pip "${_py}" install "$@"
}

copy_bundled_models_to_cache() {
  _src_dir="$1"
  _dest_dir="${2:-$(model_cache_dir)}"
  [ -d "${_src_dir}" ] || return 0
  mkdir -p "${_dest_dir}" >/dev/null 2>&1 || return 1
  find "${_src_dir}" -maxdepth 1 -type f | while read -r _file; do
    cp -f "${_file}" "${_dest_dir}/"
  done
}

ready_to_go_state_file() {
  printf "%s/state/ready_to_go.env\n" "${RUNTIME_BASE}"
}

ready_to_go_output_file() {
  case "${STATE_FILE:-}" in
    */ready_to_go.env|ready_to_go.env)
      printf "%s\n" "${STATE_FILE}"
      ;;
    *)
      ready_to_go_state_file
      ;;
  esac
}

main_runtime_python() {
  printf "%s/.venv/bin/python\n" "${RUNTIME_BASE}"
}

verify_core_model_cache() {
  _model_dir="${1:-$(model_cache_dir)}"
  _fast="missing"
  _quality="missing"
  _sixstem="missing"
  [ -f "${_model_dir}/htdemucs.yaml" ] && [ -f "${_model_dir}/955717e8-8726e21a.th" ] && _fast="ok"
  [ -f "${_model_dir}/htdemucs_ft.yaml" ] \
    && [ -f "${_model_dir}/f7e0c4bc-ba3fe64a.th" ] \
    && [ -f "${_model_dir}/d12395a8-e57c48e6.th" ] \
    && [ -f "${_model_dir}/92cfc3b6-ef3bcb9c.th" ] \
    && [ -f "${_model_dir}/04573f0d-f3cf25b2.th" ] && _quality="ok"
  [ -f "${_model_dir}/htdemucs_6s.yaml" ] && [ -f "${_model_dir}/5c90dfd2-34c22ccb.th" ] && _sixstem="ok"
  printf "model_dir=%s\nfast=%s\nquality=%s\nsixstem=%s\n" "${_model_dir}" "${_fast}" "${_quality}" "${_sixstem}"
}

ensure_core_model_cache() {
  _py="$1"
  _model_dir="${2:-$(model_cache_dir)}"
  [ -n "${_py}" ] && [ -x "${_py}" ] || return 1
  mkdir -p "${_model_dir}" >/dev/null 2>&1 || return 1
  copy_bundled_models_to_cache "${BUNDLED_PAYLOAD_DIR}/models" "${_model_dir}" || return 1
  _status="$(verify_core_model_cache "${_model_dir}")"
  case "${_status}" in
    *$'\nfast=ok'$'\n'*$'quality=ok'$'\n'*$'sixstem=ok'*|*fast=ok*quality=ok*sixstem=ok*)
      log_step "Core model cache already present: ${_model_dir}"
      return 0
      ;;
  esac
  "${_py}" - <<PY >> "${LOG_FILE}" 2>&1
from audio_separator.separator import Separator
from stemwerk_core.models import resolve_audio_separator_model_id

model_dir = r"${_model_dir}"
for model_name in ("htdemucs", "htdemucs_ft", "htdemucs_6s"):
    sep = Separator(model_file_dir=model_dir, output_dir=".", output_format="wav")
    sep.load_model(resolve_audio_separator_model_id(model_name))
print("STEMWERK_CORE_MODEL_PREFETCH ok")
PY
  [ $? -eq 0 ] || return 1
  _status="$(verify_core_model_cache "${_model_dir}")"
  case "${_status}" in
    *$'\nfast=ok'$'\n'*$'quality=ok'$'\n'*$'sixstem=ok'*|*fast=ok*quality=ok*sixstem=ok*) return 0 ;;
  esac
  return 1
}

ensure_drumsep_assets() {
  _py="$1"
  _model_dir="${2:-$(model_cache_dir)}"
  [ -n "${_py}" ] && [ -x "${_py}" ] || return 1
  mkdir -p "${_model_dir}" >/dev/null 2>&1 || return 1
  if [ -z "${COMPONENT_BACKEND}" ]; then
    copy_bundled_models_to_cache "${BUNDLED_PAYLOAD_DIR}/drumsep-models" "${_model_dir}" || return 1
  fi
  _detail_file="$(mktemp "${TMPDIR:-/tmp}/stemwerk-drumsep-prefetch.XXXXXX")" || return 1
  STEMWERK_DRUMSEP_DETAIL_FILE="${_detail_file}"     STEMWERK_COMPONENT_BACKEND="${COMPONENT_BACKEND}"     "${_py}" - "${SCRIPT_DIR}" "${_model_dir}" <<'PY'  >> "${LOG_FILE}" 2>&1
import importlib.util
import os
from pathlib import Path
import sys

script_path = Path(sys.argv[1]) / "audio_separator_process.py"
spec = importlib.util.spec_from_file_location("stemwerk_audio_separator_process_ready", script_path)
module = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(module)
if os.environ.get("STEMWERK_COMPONENT_BACKEND"):
    os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
ok, _requested, _resolved, detail = module._direct_dks_preflight_check(
    module.DIRECT_DKS_MODEL_ALIAS,
    Path(sys.argv[2]),
    allow_downloads=not bool(os.environ.get("STEMWERK_COMPONENT_BACKEND")),
)
detail_path = os.environ.get("STEMWERK_DRUMSEP_DETAIL_FILE", "").strip()
if detail_path:
    Path(detail_path).write_text(str(detail or ""), encoding="utf-8")
if not ok:
    raise SystemExit(str(detail or "drumsep_prefetch_failed"))
print("STEMWERK_DRUMSEP_MODEL_PREFETCH ok")
PY
  _rc=$?
  DRUMSEP_PREFETCH_DETAIL=""
  if [ -f "${_detail_file}" ]; then
    DRUMSEP_PREFETCH_DETAIL="$(cat "${_detail_file}" 2>/dev/null || true)"
  fi
  rm -f "${_detail_file}" 2>/dev/null || true
  return "${_rc}"
}

write_ready_to_go_state() {
  _runtime_kind="${1:-unknown}"
  _runtime_status="${2:-missing}"
  _drumsep_model_status="${3:-missing}"
  _detail="${4:-}"
  _main_runtime_status="${5:-ok}"
  _core_prefetch_status="${6:-${CORE_MODEL_PREFETCH_STATUS:-missing}}"
  _core_prefetch_detail="${7:-${CORE_MODEL_PREFETCH_DETAIL:-}}"
  _out_file="$(ready_to_go_output_file)"
  _core="$(verify_core_model_cache)"
  _model_dir="$(printf "%s\n" "${_core}" | awk -F= '/^model_dir=/{print $2; exit}')"
  _fast="$(printf "%s\n" "${_core}" | awk -F= '/^fast=/{print $2; exit}')"
  _quality="$(printf "%s\n" "${_core}" | awk -F= '/^quality=/{print $2; exit}')"
  _sixstem="$(printf "%s\n" "${_core}" | awk -F= '/^sixstem=/{print $2; exit}')"
  _ready="ok"
  case "${_main_runtime_status}" in
    broken|verify_failed|runtime_verify_failed) _ready="broken" ;;
    ok) ;;
    *) _ready="missing" ;;
  esac
  case "${_runtime_status}" in
    ok|skipped) ;;
    broken|load_failed|verify_failed|install_failed|disk_space_insufficient)
      _ready="broken"
      ;;
    *)
      if [ "${_ready}" = "ok" ]; then
        _ready="missing"
      fi
      ;;
  esac
  if [ "${MODE}" != "component-main" ] && [ "${_drumsep_model_status}" != "ok" ]; then
    if [ "${_ready}" = "ok" ]; then
      _ready="missing"
    fi
  fi
  if [ "${_fast}" != "ok" ] || [ "${_quality}" != "ok" ] || [ "${_sixstem}" != "ok" ]; then
    if [ "${_core_prefetch_status}" != "skipped" ] && [ "${_ready}" = "ok" ]; then
      _ready="missing"
    fi
  fi
  _normal_model_ready="no"
  _quality_ready="no"
  _six_stem_ready="no"
  _direct_kit_ready="no"
  _kit_split_ready="no"
  [ "${_main_runtime_status}" = "ok" ] && [ "${_fast}" = "ok" ] && _normal_model_ready="yes"
  [ "${_main_runtime_status}" = "ok" ] && [ "${_quality}" = "ok" ] && _quality_ready="yes"
  [ "${_main_runtime_status}" = "ok" ] && [ "${_sixstem}" = "ok" ] && _six_stem_ready="yes"
  if [ "${_runtime_status}" = "ok" ] && [ "${_drumsep_model_status}" = "ok" ]; then
    _direct_kit_ready="yes"
    [ "${_normal_model_ready}" = "yes" ] && _kit_split_ready="yes"
  fi
  {
    echo "READY_TO_GO_STATUS=${_ready}"
    echo "READY_TO_GO_DETAIL=${_detail}"
    echo "READY_TO_GO_LAST_CHECK_UTC=$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date)"
    echo "MAIN_RUNTIME_STATUS=${_main_runtime_status}"
    echo "CORE_MODEL_CACHE_DIR=${_model_dir}"
    echo "CORE_MODEL_FAST_STATUS=${_fast}"
    echo "CORE_MODEL_QUALITY_STATUS=${_quality}"
    echo "CORE_MODEL_6STEM_STATUS=${_sixstem}"
    echo "CORE_MODEL_PREFETCH_STATUS=${_core_prefetch_status}"
    echo "CORE_MODEL_PREFETCH_DETAIL=${_core_prefetch_detail}"
    echo "DRUMSEP_READY_RUNTIME=${_runtime_kind}"
    echo "DRUMSEP_READY_RUNTIME_STATUS=${_runtime_status}"
    echo "DRUMSEP_READY_MODEL_STATUS=${_drumsep_model_status}"
    echo "NORMAL_STEMS_MODEL_READY=${_normal_model_ready}"
    echo "QUALITY_READY=${_quality_ready}"
    echo "SIX_STEM_READY=${_six_stem_ready}"
    echo "DIRECT_KIT_READY=${_direct_kit_ready}"
    echo "KIT_SPLIT_READY=${_kit_split_ready}"
  } > "${_out_file}"
  log_step "ready_to_go_state_file=${_out_file}"
  log_step "ready_to_go_state_written=1"
  log_step "ready_to_go_status=${_ready}"
}

probe_main_runtime_ready() {
  _py="${1:-$(main_runtime_python)}"
  _backend="${2:-${BACKEND:-cpu}}"
  [ -x "${_py}" ] || {
    printf "missing|python_missing"
    return 1
  }
  _probe="$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" STEMWERK_BACKEND="${_backend}" "${_py}" -I -B - <<'PY' 2>/dev/null || true
import os
import sys

backend = os.environ.get("STEMWERK_BACKEND", "cpu")
errors = []
sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import (
    cuda_runtime_available,
    cuda_stack_available,
    rocm7_stack_available,
    evaluate_main_runtime_dependencies,
)
dep_report = evaluate_main_runtime_dependencies(
    profile="cuda" if backend == "cuda" else None,
    scope="main",
)
if not dep_report["ok"]:
    errors.extend(dep_report["errors"])
try:
    import torch
    ver = str(getattr(torch, "__version__", "0.0.0"))
    core = ver.split("+", 1)[0]
    try:
        major, minor = [int(x) for x in core.split(".")[:2]]
    except Exception:
        major, minor = 999, 999
    hip = getattr(getattr(torch, "version", None), "hip", None)
    cuda_available = bool(torch.cuda.is_available())
    cuda_count = int(torch.cuda.device_count()) if cuda_available else 0
    names = []
    if cuda_available:
        for idx in range(cuda_count):
            try:
                names.append(str(torch.cuda.get_device_name(idx)))
            except Exception:
                pass
    dev_text = "|".join(names).lower()
    allow_rocm7_gfx1201 = (
        backend == "rocm"
        and (major, minor) == (2, 10)
        and hip is not None
        and cuda_available
        and cuda_count > 0
        and ("rx 9070" in dev_text or "gfx1201" in dev_text)
    )
    allow_rocm7_gfx1201 = allow_rocm7_gfx1201 or (backend == "rocm" and rocm7_stack_available())
    allow_cuda = False
    if backend == "cuda":
        allow_cuda = cuda_stack_available(require_device=False)
        if allow_cuda and not cuda_runtime_available(require_device=False):
            errors.append("cuda_component_dependencies_incomplete")
        if allow_cuda and not cuda_stack_available():
            errors.append("cuda_runtime_device_unverified")
    if (major > 2 or (major == 2 and minor >= 6)) and not (allow_rocm7_gfx1201 or allow_cuda):
        errors.append("torch_too_new_for_demucs:" + ver)
    if backend == "rocm" and not (hip is not None and cuda_available and cuda_count > 0):
        errors.append("rocm_runtime_probe_failed")
    if backend == "cuda" and not (cuda_available and cuda_count > 0):
        errors.append("cuda_runtime_probe_failed")
except Exception as exc:
    errors.append("torch_import_failed:" + str(exc))
if errors:
    print("broken|" + ";".join(errors))
else:
    print("ok")
PY
)"
  case "${_probe}" in
    ok)
      log_step "Main runtime ready probe passed: ${_py}"
      printf "ok"
      return 0
      ;;
    broken\|*)
      log_step "Main runtime ready probe failed: ${_probe#broken|}"
      printf "%s" "${_probe}"
      return 1
      ;;
    *)
      log_step "Main runtime ready probe could not determine status"
      printf "broken|probe_failed"
      return 1
      ;;
  esac
}

load_ready_runtime_state() {
  _kind="${1:-cpu}"
  if [ "${_kind}" = "rocm" ] && [ -f "$(drumsep_rocm_state_file)" ]; then
    READY_RUNTIME_KIND="rocm"
    READY_RUNTIME_STATUS="$(awk -F= '/^DRUMSEP_ROCM_RUNTIME_STATUS=/{print $2; exit} /^STATUS=/{print $2; exit}' "$(drumsep_rocm_state_file)")"
    READY_DRUMSEP_MODEL_STATUS="$(awk -F= '/^DRUMSEP_ROCM_MODEL_STATUS=/{print $2; exit} /^DRUMSEP_MODEL_STATUS=/{print $2; exit}' "$(drumsep_rocm_state_file)")"
    READY_DETAIL="$(awk -F= '/^DRUMSEP_ROCM_RUNTIME_DETAIL=/{print $2; exit} /^STATUS_REASON=/{print $2; exit}' "$(drumsep_rocm_state_file)")"
    return 0
  fi
  if [ -f "$(drumsep_state_file)" ]; then
    READY_RUNTIME_KIND="cpu"
    READY_RUNTIME_STATUS="$(awk -F= '/^DRUMSEP_RUNTIME_STATUS=/{print $2; exit} /^STATUS=/{print $2; exit}' "$(drumsep_state_file)")"
    READY_DRUMSEP_MODEL_STATUS="$(awk -F= '/^DRUMSEP_MODEL_STATUS=/{print $2; exit}' "$(drumsep_state_file)")"
    READY_DETAIL="$(awk -F= '/^DRUMSEP_RUNTIME_DETAIL=/{print $2; exit} /^STATUS_REASON=/{print $2; exit}' "$(drumsep_state_file)")"
    return 0
  fi
  return 1
}

verify_existing_ready_runtime() {
  _preferred="${1:-cpu}"
  if [ "${_preferred}" = "rocm" ]; then
    if verify_drumsep_rocm_runtime; then
      load_ready_runtime_state "rocm"
      return 0
    fi
    if verify_drumsep_runtime; then
      load_ready_runtime_state "cpu"
      return 0
    fi
    load_ready_runtime_state "rocm" || load_ready_runtime_state "cpu" || true
    return 1
  fi
  if verify_drumsep_runtime; then
    load_ready_runtime_state "cpu"
    return 0
  fi
  if verify_drumsep_rocm_runtime; then
    load_ready_runtime_state "rocm"
    return 0
  fi
  load_ready_runtime_state "cpu" || load_ready_runtime_state "rocm" || true
  return 1
}

run_ready_to_go_verify_only() {
  STEP_TOTAL="3"
  set_progress "1" "${STEP_TOTAL}" "Preparing ready-to-go verify"
  READY_RUNTIME_KIND="cpu"
  READY_RUNTIME_STATUS="missing"
  READY_DRUMSEP_MODEL_STATUS="missing"
  READY_DETAIL=""
  MAIN_READY_STATUS="missing"
  MAIN_READY_DETAIL="python_missing"
  READY_BACKEND="cpu"
  if [ "${BACKEND}" = "rocm" ]; then
    READY_BACKEND="rocm"
  fi

  set_progress "2" "${STEP_TOTAL}" "Verifying existing runtimes"
  _main_probe="$(probe_main_runtime_ready "$(main_runtime_python)" "${BACKEND}")"
  if [ "${_main_probe}" = "ok" ]; then
    MAIN_READY_STATUS="ok"
    MAIN_READY_DETAIL="main_runtime_ok"
  else
    case "${_main_probe}" in
      missing\|*)
        MAIN_READY_STATUS="missing"
        MAIN_READY_DETAIL="${_main_probe#missing|}"
        ;;
      broken\|*)
        MAIN_READY_STATUS="broken"
        MAIN_READY_DETAIL="${_main_probe#broken|}"
        ;;
      *)
        MAIN_READY_STATUS="broken"
        MAIN_READY_DETAIL="${_main_probe}"
        ;;
    esac
  fi

  verify_existing_ready_runtime "${READY_BACKEND}" || true
  if [ -z "${READY_DETAIL}" ]; then
    READY_DETAIL="${MAIN_READY_DETAIL}"
  elif [ "${MAIN_READY_STATUS}" != "ok" ]; then
    READY_DETAIL="main_runtime_${MAIN_READY_STATUS}:${MAIN_READY_DETAIL};drumsep:${READY_DETAIL}"
  fi

  set_progress "3" "${STEP_TOTAL}" "Writing ready-to-go state"
  if [ "${MAIN_READY_STATUS}" = "ok" ] && [ "${READY_RUNTIME_STATUS}" = "ok" ]; then
    STATUS="ok"
    STATUS_REASON=""
  else
    STATUS="deps_failed"
    STATUS_REASON="ready_to_go_verify_only"
    RUNTIME_VERIFY_DETAIL="${READY_DETAIL}"
    PYTHON_PATH=""
  fi
  READY_STATE_FILE="$(ready_to_go_output_file)"
  write_ready_to_go_state "${READY_RUNTIME_KIND}" "${READY_RUNTIME_STATUS}" "${READY_DRUMSEP_MODEL_STATUS}" "${READY_DETAIL}" "${MAIN_READY_STATUS}"
  if [ -n "${STATE_FILE}" ] && [ "${STATE_FILE}" = "${READY_STATE_FILE}" ]; then
    log_step "ready_to_go_state_persists_in_state_file=1"
    STATE_FILE=""
  fi
  if [ -n "${STATE_FILE}" ] && [ "${STATE_FILE}" != "${READY_STATE_FILE}" ]; then
    log_stage "Writing bootstrap.env"
    write_state
  fi
  if [ "${MAIN_READY_STATUS}" = "ok" ] && [ "${READY_RUNTIME_STATUS}" = "ok" ]; then
    log_stage "Ready-to-go verify finished"
    log "Ready-to-go verify finished successfully"
    exit 0
  fi
  log "Ready-to-go verify finished with status=${MAIN_READY_STATUS} detail=${READY_DETAIL}"
  exit 1
}

drumsep_state_file() {
  if [ "${1:-cpu}" = "cuda" ]; then
    printf "%s/state/drumsep_runtime_cuda.env\n" "${RUNTIME_BASE}"
  else
    printf "%s/state/drumsep_runtime.env\n" "${RUNTIME_BASE}"
  fi
}

drumsep_log_file() {
  if [ "${1:-cpu}" = "cuda" ]; then
    printf "%s/logs/drumsep_cuda_install.log\n" "${RUNTIME_BASE}"
  else
    printf "%s/logs/drumsep_install.log\n" "${RUNTIME_BASE}"
  fi
}

drumsep_runtime_python() {
  if [ "${1:-cpu}" = "cuda" ]; then
    printf "%s/.venv-drumsep-cuda/bin/python\n" "${RUNTIME_BASE}"
  else
    printf "%s/.venv-drumsep/bin/python\n" "${RUNTIME_BASE}"
  fi
}

drumsep_rocm_state_file() {
  printf "%s/state/drumsep_runtime_rocm.env\n" "${RUNTIME_BASE}"
}

drumsep_rocm_log_file() {
  printf "%s/logs/drumsep_rocm_install.log\n" "${RUNTIME_BASE}"
}

drumsep_rocm_runtime_python() {
  printf "%s/.venv-drumsep-rocm/bin/python\n" "${RUNTIME_BASE}"
}

extract_safe_package_failure_detail() {
  _err_log="$1"
  [ -f "${_err_log}" ] || return 0
  "${PYTHON:-python3}" -I -B - "${_err_log}" <<'PYDETAIL' 2>/dev/null || true
from pathlib import Path
import re, sys

lines = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace").splitlines()
picked = ""
patterns = (
    "wheelcache_sdist_unsupported:",
    "wheelcache_incompatible_backend_wheel:",
    "wheelcache_offline_miss:",
    "ERROR: No matching distribution found for ",
    "ERROR: Could not find a version that satisfies the requirement ",
    "ERROR: ResolutionImpossible",
    "No matching distribution found for ",
)
for raw in reversed(lines[-120:]):
    line = raw.strip()
    if any(pat in line for pat in patterns):
        picked = line
        break
if not picked:
    for raw in reversed(lines[-80:]):
        line = raw.strip()
        if line.startswith("ERROR:"):
            picked = line
            break
if picked:
    picked = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", picked)
    picked = re.sub(r"(https?://)[^/@\s]+@", r"\1***@", picked)
    picked = re.sub(r"(https?://[^\s?#]+)[?#][^\s]*", r"\1", picked)
    picked = re.sub(r"\s+", " ", picked).strip()
    if len(picked) > 180:
        picked = picked[:177].rstrip() + "..."
    print(picked)
PYDETAIL
}

write_drumsep_state() {
  _status="$1"
  _model_status="${2:-missing}"
  _detail="${3:-}"
  local _marker_source="${4:-cpu}"
  _py="$(drumsep_runtime_python "${_marker_source}")"
  _state="$(drumsep_state_file "${_marker_source}")"
  _model_dir="$(model_cache_dir)"
  _model_file="${_model_dir}/${DRUMSEP_MODEL_FILE}"
  _model_yaml="${_model_dir}/${DRUMSEP_MODEL_YAML}"
  _last_check="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date)"
  _failure_detail=""
  if [ "${_status}" != "ok" ]; then
    case "${_detail}" in
      package_install_failed|cpu_torch_install_failed|cuda_torch_install_failed|pip_upgrade_failed|pip_check_failed)
        _failure_detail="$(extract_safe_package_failure_detail "$(drumsep_log_file "${_marker_source}")")"
        ;;
    esac
  fi

  _versions=""
  if [ -x "${_py}" ]; then
    _versions="$("${_py}" - <<'PY' 2>/dev/null || true
import importlib.metadata as metadata
for env_key, dist_name in (
    ("DRUMSEP_AUDIO_SEPARATOR_VERSION", "audio-separator"),
    ("DRUMSEP_NUMPY_VERSION", "numpy"),
    ("DRUMSEP_TORCH_VERSION", "torch"),
    ("DRUMSEP_ONNX_VERSION", "onnx"),
    ("DRUMSEP_ONNXRUNTIME_VERSION", "onnxruntime"),
    ("DRUMSEP_ONNX2TORCH_VERSION", "onnx2torch"),
    ("DRUMSEP_ONNX2TORCH_PY313_VERSION", "onnx2torch-py313"),
):
    try:
        value = metadata.version(dist_name)
    except Exception:
        value = ""
    print(f"{env_key}={value}")
PY
)"
  fi

  {
    echo "STATUS=${_status}"
    [ -n "${_detail}" ] && echo "STATUS_REASON=${_detail}"
    [ -n "${_failure_detail}" ] && echo "DRUMSEP_FAILURE_DETAIL=${_failure_detail}"
    if [ "${_marker_source}" = "cuda" ]; then
      echo "BACKEND=cuda"
      echo "DRUMSEP_CUDA_RUNTIME_STATUS=${_status}"
    fi
    echo "DRUMSEP_RUNTIME_STATUS=${_status}"
    [ -n "${_detail}" ] && echo "DRUMSEP_RUNTIME_DETAIL=${_detail}"
    echo "DRUMSEP_PYTHON=${_py}"
    if [ -n "${_versions}" ]; then
      printf "%s\n" "${_versions}"
    else
      echo "DRUMSEP_AUDIO_SEPARATOR_VERSION="
      echo "DRUMSEP_NUMPY_VERSION="
      echo "DRUMSEP_TORCH_VERSION="
      echo "DRUMSEP_ONNX_VERSION="
      echo "DRUMSEP_ONNXRUNTIME_VERSION="
      echo "DRUMSEP_ONNX2TORCH_VERSION="
      echo "DRUMSEP_ONNX2TORCH_PY313_VERSION="
    fi
    echo "DRUMSEP_LAST_CHECK_UTC=${_last_check}"
    echo "DRUMSEP_MODEL_STATUS=${_model_status}"
    echo "DRUMSEP_MODEL_FILE=${_model_file}"
    echo "DRUMSEP_MODEL_YAML=${_model_yaml}"
  } > "${_state}"
}

write_drumsep_cuda_state() {
  write_drumsep_state "$1" "$2" "$3" cuda
}

write_drumsep_rocm_state() {
  _status="$1"
  _model_status="${2:-missing}"
  _detail="${3:-}"
  _py="$(drumsep_rocm_runtime_python)"
  _state="$(drumsep_rocm_state_file)"
  _model_dir="$(model_cache_dir)"
  _model_file="${_model_dir}/${DRUMSEP_MODEL_FILE}"
  _model_yaml="${_model_dir}/${DRUMSEP_MODEL_YAML}"
  _last_check="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date)"
  _tmp_dir="${DRUMSEP_ROCM_TMPDIR:-}"
  _rocm_failure_detail=""
  if [ "${_status}" != "ok" ]; then
    case "${_detail}" in
      package_install_failed|rocm_torch_install_failed|pip_upgrade_failed|pip_check_failed)
        _rocm_failure_detail="$(extract_safe_package_failure_detail "$(drumsep_rocm_log_file)")"
        ;;
    esac
  fi

  _versions=""
  if [ -x "${_py}" ]; then
    _versions="$("${_py}" - <<'PY' 2>/dev/null || true
import importlib.metadata as metadata
for env_key, dist_name in (
    ("DRUMSEP_ROCM_AUDIO_SEPARATOR_VERSION", "audio-separator"),
    ("DRUMSEP_ROCM_NUMPY_VERSION", "numpy"),
    ("DRUMSEP_ROCM_TORCH_VERSION", "torch"),
    ("DRUMSEP_ROCM_ONNX_VERSION", "onnx"),
    ("DRUMSEP_ROCM_ONNXRUNTIME_VERSION", "onnxruntime"),
    ("DRUMSEP_ROCM_ONNX2TORCH_VERSION", "onnx2torch"),
):
    try:
        value = metadata.version(dist_name)
    except Exception:
        value = ""
    print(f"{env_key}={value}")
PY
)"
  fi

  _gpu_probe=""
  if [ -x "${_py}" ]; then
    _gpu_probe="$("${_py}" - <<'PY' 2>/dev/null || true
import json
try:
    import torch
    hip = str(getattr(getattr(torch, "version", None), "hip", "") or "")
    avail = bool(torch.cuda.is_available())
    names = []
    if avail:
        for i in range(int(torch.cuda.device_count())):
            try:
                names.append(str(torch.cuda.get_device_name(i)))
            except Exception:
                pass
    print(json.dumps({
        "hip": hip,
        "cuda_available": avail,
        "device_names": names,
    }))
except Exception:
    print("{}")
PY
)"
  fi
  _hip=""
  _cuda_available="false"
  _device_names=""
  if [ -n "${_gpu_probe}" ]; then
    _hip="$(printf "%s" "${_gpu_probe}" | sed -n 's/.*"hip"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | tail -n1)"
    if printf "%s" "${_gpu_probe}" | grep -q '"cuda_available"[[:space:]]*:[[:space:]]*true'; then
      _cuda_available="true"
    fi
    _device_names="$(printf "%s" "${_gpu_probe}" | sed -n 's/.*"device_names"[[:space:]]*:[[:space:]]*\[\(.*\)\].*/\1/p' | tail -n1 | tr -d '"' | tr ',' '|' | tr -d ' ')"
  fi

  {
    echo "STATUS=${_status}"
    [ -n "${_detail}" ] && echo "STATUS_REASON=${_detail}"
    [ -n "${_rocm_failure_detail}" ] && echo "DRUMSEP_ROCM_FAILURE_DETAIL=${_rocm_failure_detail}"
    echo "DRUMSEP_ROCM_RUNTIME_STATUS=${_status}"
    [ -n "${_detail}" ] && echo "DRUMSEP_ROCM_RUNTIME_DETAIL=${_detail}"
    echo "DRUMSEP_ROCM_PYTHON=${_py}"
    if [ -n "${_versions}" ]; then
      printf "%s\n" "${_versions}"
    else
      echo "DRUMSEP_ROCM_AUDIO_SEPARATOR_VERSION="
      echo "DRUMSEP_ROCM_NUMPY_VERSION="
      echo "DRUMSEP_ROCM_TORCH_VERSION="
      echo "DRUMSEP_ROCM_ONNX_VERSION="
      echo "DRUMSEP_ROCM_ONNXRUNTIME_VERSION="
      echo "DRUMSEP_ROCM_ONNX2TORCH_VERSION="
    fi
    echo "DRUMSEP_ROCM_TORCH_HIP=${_hip}"
    echo "DRUMSEP_ROCM_CUDA_AVAILABLE=${_cuda_available}"
    echo "DRUMSEP_ROCM_DEVICE_NAMES=${_device_names}"
    echo "DRUMSEP_ROCM_LAST_CHECK_UTC=${_last_check}"
    echo "DRUMSEP_ROCM_MODEL_STATUS=${_model_status}"
    echo "DRUMSEP_ROCM_MODEL_FILE=${_model_file}"
    echo "DRUMSEP_ROCM_MODEL_YAML=${_model_yaml}"
    echo "DRUMSEP_ROCM_TEMP_DIR=${_tmp_dir}"
  } > "${_state}"
}

write_state() {
  if [ -n "${STATE_FILE}" ]; then
    py_path_out="${PYTHON_PATH}"
    case "${STATUS}:${STATUS_REASON}" in
      deps_failed:*|venv_failed:*|*:audio_separator_install_failed)
        py_path_out=""
        ;;
    esac
    {
      echo "STATUS=${STATUS}"
      [ -n "${STEMWERK_PROVISIONING_ATTEMPT_ID:-}" ] && echo "PROVISIONING_ATTEMPT_ID=${STEMWERK_PROVISIONING_ATTEMPT_ID}"
      [ -n "${STATUS_REASON}" ] && echo "STATUS_REASON=${STATUS_REASON}"
      [ -n "${STEP_INDEX}" ] && echo "STEP_INDEX=${STEP_INDEX}"
      [ -n "${STEP_TOTAL}" ] && echo "STEP_TOTAL=${STEP_TOTAL}"
      [ -n "${STEP_LABEL}" ] && echo "STEP_LABEL=${STEP_LABEL}"
      [ -n "${DRUMSEP_STEP_INDEX}" ] && echo "DRUMSEP_STEP_INDEX=${DRUMSEP_STEP_INDEX}"
      [ -n "${DRUMSEP_STEP_TOTAL}" ] && echo "DRUMSEP_STEP_TOTAL=${DRUMSEP_STEP_TOTAL}"
      [ -n "${DRUMSEP_STEP_LABEL}" ] && echo "DRUMSEP_STEP_LABEL=${DRUMSEP_STEP_LABEL}"
      [ -n "${PROFILE}" ] && echo "PROFILE=${PROFILE}"
      [ -n "${BACKEND}" ] && echo "BACKEND=${BACKEND}"
      [ -n "${BACKEND_REASON}" ] && echo "BACKEND_REASON=${BACKEND_REASON}"
      [ -n "${BACKEND_NOTE}" ] && echo "BACKEND_NOTE=${BACKEND_NOTE}"
      [ -n "${SELECTED_TORCH_INDEX}" ] && echo "SELECTED_TORCH_INDEX=${SELECTED_TORCH_INDEX}"
      [ -n "${SELECTED_TORCH_STACK}" ] && echo "SELECTED_TORCH_STACK=${SELECTED_TORCH_STACK}"
      [ -n "${ROCM_DETECTED_DEVICES}" ] && echo "ROCM_DETECTED_DEVICES=${ROCM_DETECTED_DEVICES}"
      [ -n "${ROCM_SELECTED_DEVICE}" ] && echo "ROCM_SELECTED_DEVICE=${ROCM_SELECTED_DEVICE}"
      [ -n "${ROCM_FALLBACK_REASON}" ] && echo "ROCM_FALLBACK_REASON=${ROCM_FALLBACK_REASON}"
      [ -n "${TORCH_RUNTIME_POLICY}" ] && echo "TORCH_RUNTIME_POLICY=${TORCH_RUNTIME_POLICY}"
      [ -n "${RUNTIME_VERIFY_DETAIL}" ] && echo "RUNTIME_VERIFY_DETAIL=${RUNTIME_VERIFY_DETAIL}"
      echo "AUDIO_SEPARATOR_IMPORT=${AUDIO_SEPARATOR_IMPORT}"
      echo "AUDIO_SEPARATOR_DEPS_COMPLETE=${AUDIO_SEPARATOR_DEPS_COMPLETE}"
      echo "BACKEND_DEPS_COMPLETE=${BACKEND_DEPS_COMPLETE}"
      [ -n "${BACKEND_DEPS_REASON}" ] && echo "BACKEND_DEPS_REASON=${BACKEND_DEPS_REASON}"
      echo "BUILD_TOOLS_MISSING=${BUILD_TOOLS_MISSING}"
      [ -n "${SUPPORTED_PYTHON_FOUND}" ] && echo "SUPPORTED_PYTHON_FOUND=${SUPPORTED_PYTHON_FOUND}"
      [ -n "${DETECTED_PYTHON_VERSION}" ] && echo "DETECTED_PYTHON_VERSION=${DETECTED_PYTHON_VERSION}"
      [ -n "${DETECTED_PYTHON_PATH}" ] && echo "DETECTED_PYTHON_PATH=${DETECTED_PYTHON_PATH}"
      echo "SUPPORTED_PYTHON_RANGE=3.10-3.12"
      echo "MANAGED_PYTHON_ENABLED=${MANAGED_PYTHON_ENABLED}"
      echo "MANAGED_PYTHON_STATUS=${MANAGED_PYTHON_STATUS}"
      echo "MANAGED_PYTHON_VERSION=${MANAGED_PYTHON_VERSION}"
      echo "MANAGED_PYTHON_RELEASE=${MANAGED_PYTHON_RELEASE}"
      echo "MANAGED_PYTHON_PLATFORM=${MANAGED_PYTHON_PLATFORM}"
      echo "MANAGED_PYTHON_ARCH=${MANAGED_PYTHON_ARCH}"
      echo "MANAGED_PYTHON_URL=${MANAGED_PYTHON_URL}"
      echo "MANAGED_PYTHON_SHA256_OK=${MANAGED_PYTHON_SHA256_OK}"
      echo "MANAGED_PYTHON_PATH=${MANAGED_PYTHON_PATH}"
      echo "MANAGED_PYTHON_REPLACED=${MANAGED_PYTHON_REPLACED}"
      echo "MANAGED_PYTHON_ROLLBACK=${MANAGED_PYTHON_ROLLBACK}"
      [ -n "${MANAGED_PYTHON_ERROR}" ] && echo "MANAGED_PYTHON_ERROR=${MANAGED_PYTHON_ERROR}"
      echo "SYSTEM_PYTHON_PATH=${SYSTEM_PYTHON_PATH}"
      echo "SYSTEM_PYTHON_VERSION=${SYSTEM_PYTHON_VERSION}"
      echo "SYSTEM_PYTHON_USED=${SYSTEM_PYTHON_USED}"
      echo "PYTHON_PATH=${py_path_out}"
      [ -n "${VENV_PY}" ] && echo "VENV_PYTHON=${VENV_PY}"
      [ -n "${VENV_PY}" ] && echo "VENV_PYTHON_PATH=${VENV_PY}"
      [ -n "${FFMPEG}" ] && echo "FFMPEG_PATH=${FFMPEG}"
      [ -n "${STEMWERK_INSTALLER:-}" ] && echo "INSTALLER=1"
      [ -n "${RUNTIME_BASE}" ] && echo "RUNTIME_BASE=${RUNTIME_BASE}"
    } > "${STATE_FILE}"
  fi
}

set_status() {
  if [ "${STATUS}" = "ok" ]; then
    STATUS="$1"
    STATUS_REASON="$2"
    log "STATUS=${STATUS} REASON=${STATUS_REASON}"
    write_state
  fi
}

audio_dependency_failure_is_deterministic() {
  [ -f "$1" ] || return 1
  grep -Eiq 'ResolutionImpossible|No matching distribution found|wheelcache_offline_miss:|wheelcache_sdist_unsupported:|wheelcache_incompatible_backend_wheel:|wheelcache_bundle_integrity:|wheelcache_bundle_identity_untrusted:|unsupported or incomplete pip option:' "$1"
}

detect_build_tools_missing_log() {
  _log="$1"
  [ -f "${_log}" ] || return 1
  grep -Eiq "command 'clang' failed: No such file or directory|command 'gcc' failed: No such file or directory|command 'cc' failed: No such file or directory|error: command 'clang' failed|error: command 'gcc' failed|error: command 'cc' failed" "${_log}"
}

mark_build_tools_missing() {
  BUILD_TOOLS_MISSING="yes"
  BACKEND_DEPS_COMPLETE="no"
  BACKEND_DEPS_REASON="missing_diffq_or_build_tools"
  BACKEND_REASON="audio_separator_install_failed"
  log_step "Backend dependency build failed because no C compiler was found. Install clang/gcc/build tools, then run Repair/Rebuild again."
}

is_managed_python_312_linux_x86_64() {
  _os_name="${OS_NAME:-}"
  if [ -z "${_os_name}" ]; then
    _os_name="$(uname -s 2>/dev/null | tr '[:upper:]' '[:lower:]')"
  fi
  _arch="${ARCH:-}"
  if [ -z "${_arch}" ]; then
    _arch="$(uname -m 2>/dev/null)"
  fi
  [ "${_os_name}" = "linux" ] || return 1
  [ "${_arch}" = "x86_64" ] || return 1
  [ -n "${MANAGED_PYTHON_PATH:-}" ] || return 1
  [ -n "${PYTHON:-}" ] || return 1
  [ "${PYTHON}" = "${MANAGED_PYTHON_PATH}" ] || return 1
  [ -n "${DETECTED_PYTHON_VERSION:-}" ] || return 1
  case "${DETECTED_PYTHON_VERSION}" in
    3.12.*|3.12) return 0 ;;
    *) return 1 ;;
  esac
}

find_managed_diffq_wheel() {
  for wheel_dir in \
    "${SCRIPT_DIR}/vendor/wheels/linux-x86_64-cp312" \
    "${BUNDLED_PAYLOAD_DIR}/wheels/main" \
    "${SCRIPT_DIR}/../../installer/linux/payload/wheels/linux-x86_64-cp312" \
    "${RUNTIME_BASE}/wheels/linux-x86_64-cp312" \
    "${RUNTIME_BASE}/cache/wheels"
  do
    [ -d "${wheel_dir}" ] || continue
    for wheel in "${wheel_dir}"/diffq-*.whl; do
      [ -f "${wheel}" ] || continue
      printf "%s\n" "${wheel}"
      return 0
    done
  done
  return 1
}

install_managed_diffq_wheel() {
  [ -n "${VENV_PY:-}" ] || return 1
  [ -x "${VENV_PY}" ] || return 1
  diffq_wheel="$(find_managed_diffq_wheel || true)"
  if [ -z "${diffq_wheel}" ]; then
    BACKEND_DEPS_COMPLETE="no"
    BACKEND_DEPS_REASON="managed_diffq_wheel_missing"
    BACKEND_REASON="managed_diffq_wheel_missing"
    log_step "Managed dependency wheel missing for diffq on Linux Python 3.12. Repair/Rebuild could not complete."
    return 1
  fi
  log_step "Installing managed diffq wheel: ${diffq_wheel}"
  # The helper admits this path only when its digest matches the pinned vendor
  # digest or a trusted bundle manifest record.
  pip_install_with_scope main "${VENV_PY}" --no-deps "${diffq_wheel}" >> "${LOG_FILE}" 2>&1
}

resolve_managed_ffmpeg_from_venv() {
  [ -n "${VENV_PY:-}" ] || return 1
  [ -x "${VENV_PY}" ] || return 1
  "${VENV_PY}" - <<'PY' 2>/dev/null
import os
try:
    import imageio_ffmpeg
    exe = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    raise SystemExit(1)
if exe and os.path.isfile(exe) and os.access(exe, os.X_OK):
    print(exe)
    raise SystemExit(0)
raise SystemExit(1)
PY
}

install_managed_ffmpeg() {
  [ -n "${VENV_PY:-}" ] || return 1
  [ -x "${VENV_PY}" ] || return 1
  log_step "System FFmpeg missing; installing managed FFmpeg runtime (imageio-ffmpeg==${PINNED_IMAGEIO_FFMPEG_VERSION})"
  if [ -n "${CONSTRAINTS_FILE:-}" ]; then
    pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "imageio-ffmpeg==${PINNED_IMAGEIO_FFMPEG_VERSION}" >> "${LOG_FILE}" 2>&1 || return 1
  else
    pip_install_with_scope main "${VENV_PY}" "imageio-ffmpeg==${PINNED_IMAGEIO_FFMPEG_VERSION}" >> "${LOG_FILE}" 2>&1 || return 1
  fi
  return 0
}

clear_stale_python_backend_reason() {
  case "${BACKEND_REASON:-}" in
    python_missing|python_not_found|python_unsupported)
      if [ -n "${VENV_PY:-}" ] && [ -x "${VENV_PY}" ]; then
        log_step "Clearing stale backend reason after valid venv Python: ${BACKEND_REASON}"
        BACKEND_REASON=""
      fi
      ;;
  esac
}

verify_audio_separator_runtime_deps() {
  if [ -z "${VENV_PY}" ] || [ ! -x "${VENV_PY}" ]; then
    AUDIO_SEPARATOR_IMPORT="failed"
    AUDIO_SEPARATOR_DEPS_COMPLETE="no"
    BACKEND_DEPS_COMPLETE="no"
    BACKEND_DEPS_REASON="${BACKEND_DEPS_REASON:-missing_venv_python}"
    return 1
  fi
  _probe="$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${VENV_PY}" -I -B - <<'PY' 2>/dev/null || true
import os
import sys

sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import (
    AUDIO_SEPARATOR_RUNTIME_IMPORTS,
    evaluate_main_runtime_dependencies,
)

expected_contract = set((
    "beartype",
    "diffq",
    "einops",
    "julius",
    "librosa",
    "ml_collections",
    "onnx",
    "onnx2torch",
    "pydub",
    "requests",
    "resampy",
    "rotary_embedding_torch",
    "samplerate",
    "scipy",
    "six",
    "tqdm",
    "yaml",
))
if not expected_contract.issubset(AUDIO_SEPARATOR_RUNTIME_IMPORTS):
    print("missing|shared_contract_incomplete")
    raise SystemExit(0)

report = evaluate_main_runtime_dependencies(scope="audio_separator")
if report["ok"]:
    print("ok")
else:
    print("missing|" + ";".join(report["errors"]))
PY
)"
  case "${_probe}" in
    ok)
      AUDIO_SEPARATOR_IMPORT="ok"
      AUDIO_SEPARATOR_DEPS_COMPLETE="yes"
      BACKEND_DEPS_COMPLETE="yes"
      BACKEND_DEPS_REASON=""
      return 0
      ;;
  esac
  AUDIO_SEPARATOR_IMPORT="failed"
  AUDIO_SEPARATOR_DEPS_COMPLETE="no"
  BACKEND_DEPS_COMPLETE="no"
  BACKEND_DEPS_REASON="${BACKEND_DEPS_REASON:-audio_separator_deps_missing}"
  log_step "audio-separator dependency verification failed: ${_probe}"
  return 1
}

classify_venv_failure() {
  _log="$1"
  if [ -f "${_log}" ] && grep -Eiq "ensurepip is not available|No module named ensurepip|python[0-9.]*-venv|install python[0-9.]*-venv" "${_log}"; then
    printf "venv_create_failed_missing_ensurepip"
  else
    printf "venv_create_failed"
  fi
}

create_venv_with_selected_python() {
  rm -rf "${RUNTIME_BASE}/.venv"
  _venv_log="${RUNTIME_BASE}/logs/venv_create.log"
  : > "${_venv_log}" || true
  log_step "Creating venv at ${RUNTIME_BASE}/.venv"
  if "${PYTHON}" -m venv "${RUNTIME_BASE}/.venv" >> "${_venv_log}" 2>&1; then
    cat "${_venv_log}" >> "${LOG_FILE}" 2>/dev/null || true
    return 0
  fi
  cat "${_venv_log}" >> "${LOG_FILE}" 2>/dev/null || true
  VENV_CREATE_REASON="$(classify_venv_failure "${_venv_log}")"
  log_step "Venv creation failed with ${PYTHON}: ${VENV_CREATE_REASON}"
  rm -rf "${RUNTIME_BASE}/.venv"
  return 1
}

selected_python_is_managed() {
  case "${PYTHON}" in
    "${RUNTIME_BASE}/python"/*) return 0 ;;
  esac
  return 1
}

try_managed_python_after_venv_failure() {
  selected_python_is_managed && return 1
  log_step "System Python could not create a venv; trying STEMwerk-managed Python fallback."
  if install_managed_python_runtime && find_managed_python; then
    MANAGED_PYTHON_PATH="${PYTHON}"
    SYSTEM_PYTHON_USED="no"
    log_step "Using managed Python after system venv failure: ${PYTHON}"
    create_venv_with_selected_python
    return $?
  fi
  return 1
}

set_progress() {
  STEP_INDEX="$1"
  STEP_TOTAL="$2"
  STEP_LABEL="$3"
  log "STEP ${STEP_INDEX}/${STEP_TOTAL}: ${STEP_LABEL}"
  write_state
}

clear_drumsep_substep_state() {
  DRUMSEP_STEP_INDEX=""
  DRUMSEP_STEP_TOTAL=""
  DRUMSEP_STEP_LABEL=""
}

set_drumsep_substep_progress() {
  _drumsep_idx="$1"
  _drumsep_total="$2"
  _drumsep_label="$3"
  if [ "${MODE}" = "drumsep-runtime" ]; then
    set_progress "${_drumsep_idx}" "${_drumsep_total}" "${_drumsep_label}"
    return 0
  fi
  DRUMSEP_STEP_INDEX="${_drumsep_idx}"
  DRUMSEP_STEP_TOTAL="${_drumsep_total}"
  DRUMSEP_STEP_LABEL="${_drumsep_label}"
  log "DRUMSEP STEP ${DRUMSEP_STEP_INDEX}/${DRUMSEP_STEP_TOTAL}: ${DRUMSEP_STEP_LABEL}"
  write_state
}

check_gpu_math() (
  # Prints "ok", or the problem. A GPU that hangs is stopped after five minutes.
  if [ -n "${STEMWERK_ROCM_VERIFY_GFX:-}" ]; then
    export HSA_OVERRIDE_GFX_VERSION="${STEMWERK_ROCM_VERIFY_GFX}"
  fi
  set -- "$1" -I -B - "${SCRIPT_DIR}/vendor/stemwerk-core/src/stemwerk_core/devices.py" "$2"
  if command -v timeout >/dev/null 2>&1; then set -- timeout -k 10 300 "$@"; fi
  "$@" <<'PYGPUCHECK' 2>>"${LOG_FILE}"
import importlib.util, sys
spec = importlib.util.spec_from_file_location("_stemwerk_devices", sys.argv[1])
devices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(devices)
try:
    if sys.argv[2] == "cuda":
        usable = [adapter["device"] for adapter in devices.discover_cuda_devices()]
    else:
        torch, adapters, arches = devices.discover_hip_devices()
        usable = [f"cuda:{i}" for i in devices.rocm_usable_adapters(torch.__version__, adapters, arches)]
    problem = devices.check_gpu_math(usable[0]) if usable else "no card that this PyTorch supports"
except Exception as exc:
    problem = f"{type(exc).__name__}: {exc}"
print(" ".join(str(problem or "ok").split()), flush=True)
PYGPUCHECK
)

select_drumsep_rocm_torch_stack() {
  DRUMSEP_ACTIVE_ROCM_TORCH_VERSION="${DRUMSEP_ROCM_TORCH_VERSION}"
  DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION="${DRUMSEP_ROCM_TORCHVISION_VERSION}"
  DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION="${DRUMSEP_ROCM_TORCHAUDIO_VERSION}"
  DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL="${DRUMSEP_ROCM_TORCH_INDEX_URL}"
  DRUMSEP_ACTIVE_ROCM_STACK_POLICY="rocm6_4_default"
  _device_probe_py="$(main_runtime_python)"
  if [ -x "${_device_probe_py}" ]; then
    _gpu_probe="$("${_device_probe_py}" - <<'PY' 2>/dev/null || true
try:
    import torch
    hip = str(getattr(getattr(torch, "version", None), "hip", "") or "")
    cuda_available = bool(torch.cuda.is_available())
    device_count = int(torch.cuda.device_count()) if cuda_available else 0
    names = []
    if cuda_available:
        for i in range(device_count):
            try:
                names.append(str(torch.cuda.get_device_name(i)))
            except Exception:
                pass
    print(f"hip={hip}")
    print(f"cuda_available={'yes' if cuda_available else 'no'}")
    print(f"device_count={device_count}")
    print(f"device_names={'|'.join(names)}")
except Exception:
    pass
PY
)"
    _hip="$(printf "%s\n" "${_gpu_probe}" | awk -F= '/^hip=/{print $2; exit}')"
    _cuda_available="$(printf "%s\n" "${_gpu_probe}" | awk -F= '/^cuda_available=/{print $2; exit}')"
    _device_count="$(printf "%s\n" "${_gpu_probe}" | awk -F= '/^device_count=/{print $2; exit}')"
    _device_names="$(printf "%s\n" "${_gpu_probe}" | awk -F= '/^device_names=/{print $2; exit}')"
    if [ "${ROCM_RUNTIME}" = "rocm7" ]; then
      _device_names="gfx1201"  # this card uses the same Kit Split runtime as the RX 9070
    fi
    if [ -n "${_hip}" ] && [ "${_cuda_available}" = "yes" ] && [ "${_device_count:-0}" -gt 0 ] \
      && printf "%s\n" "${_device_names}" | grep -Eiq "rx 9070|gfx1201"; then
      DRUMSEP_ACTIVE_ROCM_TORCH_VERSION="${DRUMSEP_ROCM7_GFX1201_TORCH_VERSION}"
      DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION="${DRUMSEP_ROCM7_GFX1201_TORCHVISION_VERSION}"
      DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION="${DRUMSEP_ROCM7_GFX1201_TORCHAUDIO_VERSION}"
      DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL="${DRUMSEP_ROCM7_GFX1201_TORCH_INDEX_URL}"
      DRUMSEP_ACTIVE_ROCM_STACK_POLICY="rocm7_gfx1201_align_main_runtime"
    fi
  fi
  # Both shell ROCm stacks must equal the authoritative Python profiles in
  # full (torch, torchvision, torchaudio, index URL, policy); drift fails closed.
  _contract_py="${PYTHON:-}"
  if [ -n "${_contract_py}" ] && [ -f "${SCRIPT_DIR}/_internal/stemwerk_component_setup.py" ]; then
    if ! STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${_contract_py}" -I -B - \
        "${DRUMSEP_ROCM_TORCH_VERSION}" "${DRUMSEP_ROCM_TORCHVISION_VERSION}" "${DRUMSEP_ROCM_TORCHAUDIO_VERSION}" \
        "${DRUMSEP_ROCM_TORCH_INDEX_URL}" rocm6_4_default \
        "${DRUMSEP_ROCM7_GFX1201_TORCH_VERSION}" "${DRUMSEP_ROCM7_GFX1201_TORCHVISION_VERSION}" \
        "${DRUMSEP_ROCM7_GFX1201_TORCHAUDIO_VERSION}" "${DRUMSEP_ROCM7_GFX1201_TORCH_INDEX_URL}" \
        rocm7_gfx1201_align_main_runtime <<'PYROCMCONTRACT' >/dev/null 2>&1
import os, sys
sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import DRUMSEP_ROCM_PROFILES

keys = ("torch", "torchvision", "torchaudio", "index_url", "policy")
for name, values in (("rocm6.4", sys.argv[1:6]), ("rocm7.0", sys.argv[6:11])):
    if [DRUMSEP_ROCM_PROFILES[name][key] for key in keys] != values:
        raise SystemExit(1)
PYROCMCONTRACT
    then
      log_step "drumsep_rocm_profile_contract_mismatch"
      DRUMSEP_ACTIVE_ROCM_STACK_POLICY=""
      return 1
    fi
  fi
  log_step "drumsep_rocm_stack_policy=${DRUMSEP_ACTIVE_ROCM_STACK_POLICY}"
  log_step "drumsep_rocm_torch_index=${DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL}"
  log_step "drumsep_rocm_torch_stack=torch==${DRUMSEP_ACTIVE_ROCM_TORCH_VERSION} torchvision==${DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION} torchaudio==${DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION}"
}

verify_drumsep_runtime() {
  verify_drumsep_local_runtime cpu "${1:-cpu}"
}

free_kb_for_path() {
  _path="$1"
  df -Pk "${_path}" 2>/dev/null | awk 'NR==2{print $4}'
}

resolve_drumsep_rocm_tmpdir() {
  _required_kb="$1"
  for _cand in \
    "/mnt/PRODUCTION/TMP/stemwerk-rocm-tmp" \
    "${RUNTIME_BASE}/tmp/stemwerk-rocm-tmp" \
    "${HOME:-/tmp}/.cache/STEMwerk/tmp/stemwerk-rocm-tmp"
  do
    _parent="$(dirname "${_cand}")"
    mkdir -p "${_parent}" >/dev/null 2>&1 || true
    mkdir -p "${_cand}" >/dev/null 2>&1 || continue
    if [ ! -w "${_cand}" ]; then
      continue
    fi
    _avail_kb="$(free_kb_for_path "${_cand}")"
    if [ -n "${_avail_kb}" ] && [ "${_avail_kb}" -ge "${_required_kb}" ]; then
      printf "%s\n" "${_cand}"
      return 0
    fi
  done
  return 1
}

validate_explicit_drumsep_rocm_tmpdir() {
  _requested_tmpdir="$1"
  DRUMSEP_ROCM_TMPDIR_RESOLVED=""
  DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL=""

  case "${_requested_tmpdir}" in
    /*) ;;
    *)
      DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="relative_path"
      return 1
      ;;
  esac

  if ! command -v realpath >/dev/null 2>&1; then
    DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="realpath_unavailable"
    return 1
  fi
  _resolved_tmpdir="$(realpath -m -- "${_requested_tmpdir}" 2>/dev/null || true)"
  if [ -z "${_resolved_tmpdir}" ]; then
    DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="resolve_failed"
    return 1
  fi
  if [ "${_resolved_tmpdir}" = "/" ]; then
    DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="root_path"
    return 1
  fi

  _model_dir="$(model_cache_dir)"
  case "${_resolved_tmpdir}" in
    "${RUNTIME_BASE}")
      DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="runtime_root"
      return 1
      ;;
    "${SCRIPT_DIR}"|"${SCRIPT_DIR}"/*)
      DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="source_path"
      return 1
      ;;
    "${_model_dir}"|"${_model_dir}"/*)
      DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="model_path"
      return 1
      ;;
  esac

  if ! mkdir -p "${_resolved_tmpdir}" >/dev/null 2>&1; then
    DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="create_failed"
    return 1
  fi
  if [ ! -d "${_resolved_tmpdir}" ] || [ ! -w "${_resolved_tmpdir}" ]; then
    DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL="not_writable"
    return 1
  fi

  DRUMSEP_ROCM_TMPDIR_RESOLVED="${_resolved_tmpdir}"
  return 0
}

drumsep_rocm_disk_preflight() {
  _required_kb="$((DRUMSEP_ROCM_MIN_FREE_GB * 1024 * 1024))"
  _target_dir="${RUNTIME_BASE}"
  _target_avail_kb="$(free_kb_for_path "${_target_dir}")"
  _target_avail_gb="0"
  if [ -n "${_target_avail_kb}" ]; then
    _target_avail_gb=$(( _target_avail_kb / 1024 / 1024 ))
  fi
  log_step "ROCm disk preflight target=${_target_dir} free_gb=${_target_avail_gb} required_gb=${DRUMSEP_ROCM_MIN_FREE_GB}"
  if [ -z "${_target_avail_kb}" ] || [ "${_target_avail_kb}" -lt "${_required_kb}" ]; then
    DRUMSEP_ROCM_PREFLIGHT_DETAIL="target_free_space_insufficient"
    return 1
  fi

  if [ -n "${DRUMSEP_ROCM_TMPDIR:-}" ]; then
    DRUMSEP_ROCM_TMPDIR_SOURCE="explicit"
    if ! validate_explicit_drumsep_rocm_tmpdir "${DRUMSEP_ROCM_TMPDIR}"; then
      DRUMSEP_ROCM_PREFLIGHT_DETAIL="explicit_temp_dir_${DRUMSEP_ROCM_TMPDIR_VALIDATION_DETAIL:-invalid}"
      log_step "DRUMSEP_ROCM_TMPDIR_SOURCE=${DRUMSEP_ROCM_TMPDIR_SOURCE}"
      log_step "DRUMSEP_ROCM_TMPDIR_RESOLVED="
      return 1
    fi
    DRUMSEP_ROCM_TMPDIR="${DRUMSEP_ROCM_TMPDIR_RESOLVED}"
  else
    DRUMSEP_ROCM_TMPDIR_SOURCE="auto"
    DRUMSEP_ROCM_TMPDIR="$(resolve_drumsep_rocm_tmpdir "${_required_kb}" || true)"
  fi
  if [ -z "${DRUMSEP_ROCM_TMPDIR}" ]; then
    DRUMSEP_ROCM_PREFLIGHT_DETAIL="temp_dir_free_space_insufficient"
    return 1
  fi
  log_step "DRUMSEP_ROCM_TMPDIR_SOURCE=${DRUMSEP_ROCM_TMPDIR_SOURCE}"
  log_step "DRUMSEP_ROCM_TMPDIR_RESOLVED=${DRUMSEP_ROCM_TMPDIR}"
  _tmp_avail_kb="$(free_kb_for_path "${DRUMSEP_ROCM_TMPDIR}")"
  _tmp_avail_gb=$(( _tmp_avail_kb / 1024 / 1024 ))
  log_step "ROCm disk preflight tmp=${DRUMSEP_ROCM_TMPDIR} free_gb=${_tmp_avail_gb} required_gb=${DRUMSEP_ROCM_MIN_FREE_GB}"
  return 0
}

verify_drumsep_rocm_runtime() {
  verify_drumsep_local_runtime rocm rocm || return 1
  if [ "${MODE}" = "drumsep-verify-only" ] && [ "${DRUMSEP_VERIFY_CPU}" = "yes" ]; then
    verify_drumsep_local_runtime cpu rocm checked || true
  fi
  return 0
}

run_drumsep_runtime_check() (
  _backend="$1"
  _source="$2"
  _py="$3"
  _model_dir="$(model_cache_dir)"
  if [ "${_backend}" = "cpu" ]; then
    export CUDA_VISIBLE_DEVICES="" NVIDIA_VISIBLE_DEVICES="" HIP_VISIBLE_DEVICES="" ROCR_VISIBLE_DEVICES=""
  elif [ "${_backend}:${_source}" = "rocm:rocm" ] && [ -n "${ROCM_RUNTIME}" ] && [ -n "${STEMWERK_ROCM_VERIFY_GFX:-}" ]; then
    # Check the card the way processing runs it (gfx1032 as gfx1030, or the user's own override).
    export HSA_OVERRIDE_GFX_VERSION="${STEMWERK_ROCM_VERIFY_GFX}"
  elif [ "${_backend}:${_source}" = "cuda:cuda" ]; then
    # A preloaded dlopen wrapper (e.g. NX) can bypass cuDNN's $ORIGIN.
    # Mirror the worker's torch/NVIDIA search order in this subshell only.
    # Use the locked cp312 venv, not the managed Python behind its symlink.
    _site="${_py%/bin/python}/lib/python3.12/site-packages"
    for _lib in libcudnn.so.9 libcudnn_graph.so.9; do
      if [ ! -r "${_site}/nvidia/cudnn/lib/${_lib}" ]; then
        printf 'DRUMSEP_VERIFY broken missing CUDA runtime library: %s\n' "${_lib}"
        return 1
      fi
    done
    LD_LIBRARY_PATH="${_site}/torch/lib"
    for _dir in "${_site}"/nvidia/*/lib; do
      [ -d "${_dir}" ] && LD_LIBRARY_PATH="${LD_LIBRARY_PATH}:${_dir}"
    done
    export LD_LIBRARY_PATH
  fi
  AUDIO_SEPARATOR_MODEL_DIR="${_model_dir}" STEMWERK_PROCESSING_MAY_DOWNLOAD=no "${_py}" -I -B - \
    "${SCRIPT_DIR}" "${_model_dir}" "${_backend}" "${_source}" "${COMPONENT_BACKEND}" \
    "${DRUMSEP_AUDIO_SEPARATOR_VERSION}" "${DRUMSEP_NUMPY_VERSION}" "${DRUMSEP_ONNXRUNTIME_VERSION}" \
    "${DRUMSEP_ONNX_VERSION}" "${DRUMSEP_ONNX2TORCH_VERSION}" "${DRUMSEP_NUMBA_VERSION}" \
    "${DRUMSEP_TORCH_VERSION}" "${DRUMSEP_ROCM_TORCH_VERSION}" "${DRUMSEP_ROCM7_GFX1201_TORCH_VERSION}" \
    "${DRUMSEP_ACTIVE_ROCM_STACK_POLICY:-}" \
    "${DRUMSEP_ROCM_TORCHVISION_VERSION}" "${DRUMSEP_ROCM_TORCHAUDIO_VERSION}" "${DRUMSEP_ROCM_TORCH_INDEX_URL}" \
    "${DRUMSEP_ROCM7_GFX1201_TORCHVISION_VERSION}" "${DRUMSEP_ROCM7_GFX1201_TORCHAUDIO_VERSION}" \
    "${DRUMSEP_ROCM7_GFX1201_TORCH_INDEX_URL}" "${ROCM_RUNTIME}" <<'PYVERIFY'
import importlib
import importlib.metadata as metadata
from pathlib import Path
import sys

scripts, models, backend, source, modular = sys.argv[1:6]
pins = dict(zip(("audio-separator", "numpy", "onnxruntime", "onnx", "onnx2torch", "numba"), sys.argv[6:12]))
cpu_torch, legacy_rocm_torch, rx9070_torch = sys.argv[12:15]
active_rocm_policy = sys.argv[15] if len(sys.argv) > 15 else ""
shell_rocm = {
    "rocm6.4": [legacy_rocm_torch, *sys.argv[16:19]],
    "rocm7.0": [rx9070_torch, *sys.argv[19:22]],
}
other_card = len(sys.argv) > 22 and bool(sys.argv[22])
label = "DRUMSEP_ROCM_VERIFY" if backend == "rocm" else "DRUMSEP_VERIFY"
sys.path.insert(0, str(Path(scripts) / "_internal"))

try:
    for module in ("numpy", "onnxruntime", "onnx", "onnx2torch"):
        importlib.import_module(module)
    for distribution, expected in pins.items():
        actual = metadata.version(distribution)
        if actual.split("+", 1)[0] != expected:
            raise ValueError(f"{distribution} expected {expected}, found {actual}")
    import torch
    from audio_separator.separator import Separator
    from stemwerk_component_setup import (
        DRUMSEP_ROCM_PROFILES, drumsep_rocm_profile_for_stack, evaluate_drumsep_runtime_dependencies,
    )
    from stemwerk_drumsep_process import (
        DirectDemixValidationError, _apply_separator_requested_device, load_verified_drumsep_model,
    )

    for name, values in shell_rocm.items():
        spec = DRUMSEP_ROCM_PROFILES[name]
        if [spec["torch"], spec["torchvision"], spec["torchaudio"], spec["index_url"]] != values:
            raise RuntimeError("drumsep_rocm_profile_contract_mismatch")
    rocm_profile = None
    if source == "rocm":
        # Profile order: the installer's active policy, the modular ROCm route
        # of the RX 9070, else the unique profile the installed stack satisfies.
        by_policy = {spec["policy"]: name for name, spec in DRUMSEP_ROCM_PROFILES.items()}
        if active_rocm_policy:
            rocm_profile = by_policy.get(active_rocm_policy)
            if rocm_profile is None:
                raise RuntimeError("drumsep_rocm_policy_unknown")
        elif modular and backend == "rocm" and not other_card:
            rocm_profile = "rocm7.0"
        else:
            import torchaudio
            rocm_profile = drumsep_rocm_profile_for_stack(
                str(torch.__version__), str(metadata.version("torchvision")), str(torchaudio.__version__),
                torch.version.hip, torch.version.cuda,
            )
            if rocm_profile is None:
                raise RuntimeError(f"drumsep_rocm_stack_unrecognized:{torch.__version__}:{torch.version.hip}")
    dep_report = evaluate_drumsep_runtime_dependencies(
        source=source, backend=backend, rocm_profile=rocm_profile, check_torch=True
    )
    if not dep_report["ok"]:
        raise RuntimeError("drumsep_dependency_consistency_failed:" + ";".join(dep_report["errors"]))
    version = str(torch.__version__)
    hip = torch.version.hip
    if source == "cpu":
        if version.split("+", 1)[0] != cpu_torch or hip or torch.version.cuda:
            raise ValueError(f"expected CPU Torch {cpu_torch}, found {version}")
    elif source == "rocm" and (not hip or "+rocm" not in version):
        raise ValueError(f"expected HIP-enabled Torch, found {version}")
    if backend == "cpu":
        if source == "rocm" and version not in (legacy_rocm_torch, rx9070_torch):
            raise ValueError(f"unsupported ROCm Torch for CPU fallback: {version}")
        torch.cuda.is_available = lambda: False
        device = torch.device("cpu")
    elif backend == "cuda":
        sys.path.insert(0, str(Path(scripts) / "vendor/stemwerk-core/src"))
        from stemwerk_component_setup import is_cuda_qualified_adapter
        from stemwerk_core.devices import discover_cuda_devices
        adapter = next((row for row in discover_cuda_devices() if is_cuda_qualified_adapter(row)), None)
        if adapter is None:
            raise ValueError("qualified NVIDIA CUDA adapter is unavailable")
        device = torch.device(adapter["device"])
        tensor = torch.ones((1, 1, 8, 8), device=device)
        torch.nn.functional.conv2d(tensor, tensor[:, :, :3, :3].contiguous())
        torch.cuda.synchronize(device)
    elif modular and other_card:
        sys.path.insert(0, str(Path(scripts) / "vendor/stemwerk-core/src"))
        from stemwerk_core import devices

        _, adapters, arches = devices.discover_hip_devices()
        usable = devices.rocm_usable_adapters(version, adapters, arches)
        if not usable:
            raise ValueError("no AMD card with Kit Split kernels is visible to HIP")
        device = torch.device(f"cuda:{usable[0]}")
    elif modular or DRUMSEP_ROCM_PROFILES[rocm_profile]["device_policy"] == "rx9070_qualified":
        # The ROCm 7.0 profile is for the RX 9070 series only, on every route.
        sys.path.insert(0, str(Path(scripts) / "vendor/stemwerk-core/src"))
        from stemwerk_core import devices

        if version != rx9070_torch or hip != "7.0.51831" or devices.has_rocm_gfx_override():
            raise ValueError(f"RX 9070 runtime requires {rx9070_torch}, HIP 7.0.51831 and no GFX override")
        _, adapters, arches = devices.discover_hip_devices()
        index = next(iter(devices.rocm_usable_adapters(version, adapters, arches)), None)
        if index is None:
            raise ValueError("no RX 9070 series card is visible to HIP")
        device = torch.device(f"cuda:{index}")
    else:
        names = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())] if torch.cuda.is_available() else []
        if not any("amd" in name.lower() or "radeon" in name.lower() for name in names):
            raise ValueError("no AMD ROCm device is available")
        device = torch.device(f"cuda:{torch.cuda.current_device()}")
except Exception as exc:
    print(f"{label} broken {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(1)

try:
    if not Path(models).is_dir():
        raise DirectDemixValidationError("model_missing", models)
    sep = Separator(model_file_dir=models, output_dir=".", output_format="wav")
    if backend == "cpu":
        _apply_separator_requested_device(sep, "cpu")
    else:
        sep.torch_device = device
    load_verified_drumsep_model(sep, Path(models))
    loaded_device = next(sep.model_instance.model_run.parameters()).device
    if loaded_device != device:
        raise RuntimeError(f"model loaded on {loaded_device}, expected {device}")
except (Exception, SystemExit) as exc:
    reason = exc.reason if isinstance(exc, DirectDemixValidationError) else "model_load_failed"
    print(f"{label} {reason} {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit({"model_missing": 2, "model_integrity_failed": 4}.get(reason, 3))

print(f"{label} ok device={loaded_device}", flush=True)
PYVERIFY
)

verify_drumsep_local_runtime() (
  _backend="$1"
  _source="$2"
  case "${_source}" in
    cpu|cuda) _py="$(drumsep_runtime_python "${_source}")" ;;
    rocm) _py="$(drumsep_rocm_runtime_python)" ;;
    *) return 1 ;;
  esac
  if [ "${MODE}" = "drumsep-verify-only" ]; then
    _verify_log="${LOG_FILE}"
  elif [ "${_source}" = "rocm" ]; then
    _verify_log="$(drumsep_rocm_log_file)"
  else
    _verify_log="$(drumsep_log_file "${_source}")"
  fi
  if [ ! -x "${_py}" ]; then
    _rc=1
    _status="missing"
    _model_status="missing"
    _reason="python_missing"
  else
    if [ "${MODE}" = "drumsep-verify-only" ] && [ "${3:-}" != "checked" ] &&
        ! verify_drumsep_package_integrity "${_py}" >> "${_verify_log}" 2>&1; then
      _rc=5
    else
      run_drumsep_runtime_check "${_backend}" "${_source}" "${_py}" >> "${_verify_log}" 2>&1
      _rc=$?
    fi
    case "${_rc}" in
      0) _status="ok"; _model_status="ok"; _reason="ok" ;;
      2) _status="model_missing"; _model_status="missing"; _reason="model_missing" ;;
      3) _status="broken"; _model_status="load_failed"; _reason="model_load_failed" ;;
      4) _status="broken"; _model_status="invalid"; _reason="model_integrity_failed" ;;
      5) _status="broken"; _model_status="unverified"; _reason="pip_check_failed" ;;
      *) _status="broken"; _model_status="unverified"; _reason="verify_failed" ;;
    esac
  fi
  if [ -n "${DRUMSEP_VERIFY_RC_FILE:-}" ]; then
    printf '%s\n' "${_rc}" > "${DRUMSEP_VERIFY_RC_FILE}" 2>/dev/null || true
  fi
  # CPU via ROCm has its own verdict in modular Setup. It must never change
  # the native ROCm (GPU) marker or claim there is a dedicated CPU venv.
  if [ "${_backend}" = "${_source}" ]; then
    if [ "${_source}" = "rocm" ]; then
      write_drumsep_rocm_state "${_status}" "${_model_status}" "${_reason}" || return 1
    else
      write_drumsep_state "${_status}" "${_model_status}" "${_reason}" "${_source}" || return 1
    fi
  fi
  if [ "${MODE}" = "drumsep-verify-only" ]; then
    printf '%s\n' "${_reason}"
  fi
  [ "${_rc}" -eq 0 ]
)

drumsep_rocm_profile_name() {
  case "${DRUMSEP_ACTIVE_ROCM_STACK_POLICY:-}" in
    rocm7_gfx1201_align_main_runtime) printf 'rocm7.0\n' ;;
    rocm6_4_default) printf 'rocm6.4\n' ;;
    *) return 1 ;;
  esac
}

clear_drumsep_constraints() {
  if [ -n "${DRUMSEP_CONSTRAINTS_FILE:-}" ]; then
    rm -f "${DRUMSEP_CONSTRAINTS_FILE}" >/dev/null 2>&1 || true
  fi
  DRUMSEP_CONSTRAINTS_FILE=""
  DRUMSEP_CONSTRAINTS_SHA256=""
  DRUMSEP_CONSTRAINTS_MODE=""
  DRUMSEP_CONSTRAINTS_PROFILE=""
  STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256=""
}

write_drumsep_pip_constraints() {
  # The constraint set is generated from the authoritative Python contract
  # (stemwerk_component_setup), written to a per-attempt file and bound to its
  # SHA-256. Shell pin constants must equal the contract or generation fails.
  _dc_py="$1"
  _dc_mode="${2:-cpu}"
  clear_drumsep_constraints
  [ -n "${RUNTIME_BASE:-}" ] || return 1
  [ -n "${_dc_py}" ] && [ -x "${_dc_py}" ] || return 1
  mkdir -p "${RUNTIME_BASE}/state" >/dev/null 2>&1 || return 1
  _dc_profile=""
  if [ "${_dc_mode}" = "rocm" ]; then
    _dc_profile="$(drumsep_rocm_profile_name)" || return 1
    _dc_t="${DRUMSEP_ACTIVE_ROCM_TORCH_VERSION:-}"
    _dc_v="${DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION:-}"
    _dc_a="${DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION:-}"
  elif [ "${_dc_mode}" = "cuda" ]; then
    _dc_t="${ACTIVE_TORCH_VERSION}"
    _dc_v="${ACTIVE_TORCHVISION_VERSION}"
    _dc_a="${ACTIVE_TORCHAUDIO_VERSION}"
  else
    _dc_t="${DRUMSEP_TORCH_VERSION}+cpu"
    _dc_v="${DRUMSEP_TORCHVISION_VERSION}+cpu"
    _dc_a=""
  fi
  _dc_file="$(mktemp "${RUNTIME_BASE}/state/drumsep_pip_constraints.XXXXXX")" || return 1
  _dc_sha="$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${_dc_py}" -I -B - "${_dc_mode}" "${_dc_profile}" "${_dc_file}" \
    "${DRUMSEP_AUDIO_SEPARATOR_VERSION}" "${DRUMSEP_NUMPY_VERSION}" "${DRUMSEP_ONNXRUNTIME_VERSION}" \
    "${DRUMSEP_ONNX_VERSION}" "${DRUMSEP_ONNX2TORCH_VERSION}" "${DRUMSEP_ONNX2TORCH_PY313_VERSION}" \
    "${DRUMSEP_NUMBA_VERSION}" "${_dc_t}" "${_dc_v}" "${_dc_a}" <<'PYCONSTRAINTS' 2>>"${LOG_FILE:-/dev/null}"
import hashlib
import importlib.metadata as md
import os
import sys

sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import DRUMSEP_MDXC_PINS, drumsep_constraints_text, drumsep_torch_pins

mode, profile, out = sys.argv[1:4]
shell_pins = dict(zip(
    ("audio-separator", "numpy", "onnxruntime", "onnx", "onnx2torch", "onnx2torch-py313", "numba"), sys.argv[4:11]
))
shell_torch = dict(zip(("torch", "torchvision", "torchaudio"), sys.argv[11:14]))
for name, version in shell_pins.items():
    if DRUMSEP_MDXC_PINS.get(name) != version:
        raise SystemExit(f"drumsep_pin_contract_mismatch:{name}")
torch_pins = drumsep_torch_pins(mode, profile or None)
for name, version in torch_pins.items():
    if shell_torch.get(name) != version:
        raise SystemExit(f"drumsep_pin_contract_mismatch:{name}")
    try:
        installed = md.version(name)
    except md.PackageNotFoundError:
        continue
    if installed != version:
        raise SystemExit(f"drumsep_installed_torch_mismatch:{name}")
text = drumsep_constraints_text(mode, profile or None).encode("utf-8")
with open(out, "wb") as handle:
    handle.write(text)
    handle.flush()
    os.fsync(handle.fileno())
print(hashlib.sha256(text).hexdigest())
PYCONSTRAINTS
)" || _dc_sha=""
  case "${_dc_sha}" in
    [0-9a-f]*) [ "${#_dc_sha}" -eq 64 ] || _dc_sha="" ;;
    *) _dc_sha="" ;;
  esac
  if [ -z "${_dc_sha}" ]; then
    rm -f "${_dc_file}" >/dev/null 2>&1 || true
    log_step "drumsep_constraints_generation_failed mode=${_dc_mode}"
    return 1
  fi
  DRUMSEP_CONSTRAINTS_FILE="${_dc_file}"
  DRUMSEP_CONSTRAINTS_SHA256="${_dc_sha}"
  DRUMSEP_CONSTRAINTS_MODE="${_dc_mode}"
  DRUMSEP_CONSTRAINTS_PROFILE="${_dc_profile}"
  return 0
}

drumsep_constraints_verified_specs() {
  # Prints the MDXC install roots only when the constraints file is byte-for-byte
  # the complete contract generated for this attempt.
  _cv_py="$1"
  [ -n "${DRUMSEP_CONSTRAINTS_FILE:-}" ] && [ -n "${DRUMSEP_CONSTRAINTS_SHA256:-}" ] || return 1
  STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${_cv_py}" -I -B - "${DRUMSEP_CONSTRAINTS_FILE}" \
    "${DRUMSEP_CONSTRAINTS_SHA256}" "${DRUMSEP_CONSTRAINTS_MODE:-cpu}" "${DRUMSEP_CONSTRAINTS_PROFILE:-}" <<'PYCHECK'
import hashlib
import os
import sys

sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import drumsep_constraints_text, drumsep_mdxc_install_specs

path, digest, mode, profile = sys.argv[1:5]
data = open(path, "rb").read()
if hashlib.sha256(data).hexdigest() != digest:
    raise SystemExit("drumsep_constraints_digest_mismatch")
if data != drumsep_constraints_text(mode, profile or None).encode("utf-8"):
    raise SystemExit("drumsep_constraints_incomplete")
print("\n".join(drumsep_mdxc_install_specs()))
PYCHECK
}

install_drumsep_mdxc_packages() {
  _py="$1"
  if ! _mdxc_specs="$(drumsep_constraints_verified_specs "${_py}")" || [ -z "${_mdxc_specs}" ]; then
    log_step "drumsep_constraints_invalid: refusing unconstrained MDXC installation"
    return 1
  fi
  STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256="${DRUMSEP_CONSTRAINTS_SHA256}"
  set -- -c "${DRUMSEP_CONSTRAINTS_FILE}"
  # audio-separator also declares diffq for its Demucs model family. STEMwerk's
  # managed Direct Kit model is MDX23C and never imports that compiled module.
  if ! pip_install_with_scope drumsep "${_py}" --no-cache-dir --no-deps --only-binary=:all: "$@" \
    "audio-separator==${DRUMSEP_AUDIO_SEPARATOR_VERSION}"; then
    STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256=""
    return 1
  fi
  # shellcheck disable=SC2086 # one PEP 508 name==version per line, no spaces
  set -- "$@" ${_mdxc_specs}
  pip_install_with_scope drumsep "${_py}" --no-cache-dir --only-binary=:all: "$@"
  _mdxc_rc=$?
  STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256=""
  return "${_mdxc_rc}"
}

record_drumsep_inventory() {
  # Installed distribution inventory of a verified DrumSep runtime, kept with
  # the attempt for support comparison (contract-valid transitive drift).
  _ri_py="$1"
  _ri_source="$2"
  _ri_dir="${RUNTIME_BASE}/state/provisioning_attempts"
  _ri_id="${STEMWERK_PROVISIONING_ATTEMPT_ID:-manual}"
  mkdir -p "${_ri_dir}" >/dev/null 2>&1 || return 0
  "${_ri_py}" -I -B - "${_ri_source}" > "${_ri_dir}/${_ri_id}.drumsep-${_ri_source}-inventory.json" 2>/dev/null <<'PYINVENTORY' || true
import importlib.metadata as md, json, sys
print(json.dumps({"source": sys.argv[1], "distributions": sorted(
    {(d.metadata["Name"], d.version) for d in md.distributions()})}, indent=1))
PYINVENTORY
}

verify_drumsep_package_integrity() {
  _py="$1"
  _allowed="audio-separator ${DRUMSEP_AUDIO_SEPARATOR_VERSION} requires diffq, which is not installed."
  if _check_output="$("${_py}" -m pip check 2>&1)"; then
    log_step "DrumSep package integrity check passed"
    return 0
  else
    _check_rc=$?
  fi
  if [ "${_check_rc}" -ne 1 ] || [ "${_check_output}" != "${_allowed}" ]; then
    log_step "DrumSep package integrity check failed: ${_check_output}"
    return 1
  fi
  log_step "DrumSep package integrity check accepted unused Demucs-only diffq metadata dependency"
  return 0
}

drumsep_existing_runtime_verdict() {
  # Runs the source's existing-runtime verification and prints its rc:
  # 0 ok, 2 model missing, 3 model load failed, 4 model integrity failed,
  # anything else a repairable runtime failure.
  _ev_source="$1"
  _ev_rc_file="$(mktemp "${TMPDIR:-/tmp}/stemwerk-drumsep-verify.XXXXXX")" || { printf '1\n'; return 0; }
  if [ "${_ev_source}" = "rocm" ]; then
    DRUMSEP_VERIFY_RC_FILE="${_ev_rc_file}" verify_drumsep_rocm_runtime >&2 || true
  elif [ "${_ev_source}" = "cuda" ]; then
    DRUMSEP_VERIFY_RC_FILE="${_ev_rc_file}" verify_drumsep_local_runtime cuda cuda >&2 || true
  else
    DRUMSEP_VERIFY_RC_FILE="${_ev_rc_file}" verify_drumsep_runtime >&2 || true
  fi
  _ev_rc="$(cat "${_ev_rc_file}" 2>/dev/null || true)"
  rm -f "${_ev_rc_file}" >/dev/null 2>&1 || true
  case "${_ev_rc}" in
    ''|*[!0-9]*) printf '1\n' ;;
    *) printf '%s\n' "${_ev_rc}" ;;
  esac
}

drumsep_verdict_is_terminal() {
  # Model integrity (4) and model load (3) failures are terminal: no runtime
  # rebuild or package repair can fix them, and none may be started.
  case "$1" in
    3|4) return 0 ;;
  esac
  return 1
}

repair_drumsep_packages_preserving_torch() {
  # Shared CPU/ROCm targeted repair: non-torch packages only, torch untouched.
  _rp_source="$1"
  _rp_py="$2"
  _rp_log="$3"
  _rp_writer="$4"
  _rp_profile=""
  if [ "${_rp_source}" = "rocm" ]; then
    _rp_profile="$(drumsep_rocm_profile_name)" || { "${_rp_writer}" "install_failed" "missing" "package_install_failed"; return 1; }
  fi
  if [ "${_rp_source}" != "cuda" ] && wheelcache_pip_available && [ -z "$(bundled_drumsep_wheelhouse_dir || true)" ]; then
    if [ "${_rp_source}" = "rocm" ]; then
      _rp_prepared=0
      prepare_drumsep_torch_wheelcache "rocm" "${_rp_py}" "${DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL}" || _rp_prepared=1
    else
      _rp_prepared=0
      prepare_drumsep_torch_wheelcache "cpu" "${_rp_py}" "${DRUMSEP_CPU_TORCH_INDEX_URL}" || _rp_prepared=1
    fi
    if [ "${_rp_prepared}" -ne 0 ]; then
      STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
      "${_rp_writer}" "install_failed" "missing" "package_install_failed"
      return 1
    fi
  fi
  if ! write_drumsep_pip_constraints "${_rp_py}" "${_rp_source}"; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    "${_rp_writer}" "install_failed" "missing" "package_install_failed"
    return 1
  fi
  _rp_plan="$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${_rp_py}" -I -B - "${_rp_source}" "${_rp_profile}" <<'PYREPAIR' 2>/dev/null || true
import os, sys
sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import evaluate_drumsep_runtime_dependencies, repair_targets_for_drumsep_dependencies
source, profile = sys.argv[1], sys.argv[2] or None
plan = repair_targets_for_drumsep_dependencies(
    evaluate_drumsep_runtime_dependencies(source=source, backend=source, rocm_profile=profile, check_torch=False)
)
for pkg in plan["force_reinstall_no_deps"]:
    print("reinstall|" + pkg)
for pkg in plan["install_packages"]:
    print("install|" + pkg)
PYREPAIR
)"
  _repair_rc=0
  if [ -n "${_rp_plan}" ]; then
    STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256="${DRUMSEP_CONSTRAINTS_SHA256}"
    set -- -c "${DRUMSEP_CONSTRAINTS_FILE}"
    while IFS='|' read -r _rkind _rpkg; do
      [ -n "${_rpkg}" ] || continue
      if [ "${_rkind}" = "reinstall" ] || [ "${_rpkg}" = "audio-separator" ]; then
        pip_install_with_scope drumsep "${_rp_py}" --no-cache-dir --only-binary=:all: "$@" --force-reinstall --no-deps "${_rpkg}" >> "${_rp_log}" 2>&1 || _repair_rc=1
      elif [ "${_rkind}" = "install" ]; then
        pip_install_with_scope drumsep "${_rp_py}" --no-cache-dir --only-binary=:all: "$@" --upgrade "${_rpkg}" >> "${_rp_log}" 2>&1 || _repair_rc=1
      fi
    done <<EOF
${_rp_plan}
EOF
    STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256=""
  fi
  if [ "${_repair_rc}" -ne 0 ] || ! install_drumsep_mdxc_packages "${_rp_py}" >> "${_rp_log}" 2>&1; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    clear_drumsep_constraints
    "${_rp_writer}" "install_failed" "missing" "package_install_failed"
    return 1
  fi
  STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
  clear_drumsep_constraints
  if ! verify_drumsep_package_integrity "${_rp_py}" >> "${_rp_log}" 2>&1; then
    "${_rp_writer}" "install_failed" "missing" "pip_check_failed"
    return 1
  fi
  record_drumsep_inventory "${_rp_py}" "${_rp_source}"
  return 0
}

drumsep_assets_or_fail() {
  _da_py="$1"
  _da_writer="$2"
  if ensure_drumsep_assets "${_da_py}" "$(model_cache_dir)"; then
    return 0
  fi
  case "${DRUMSEP_PREFETCH_DETAIL:-}" in
    asset_integrity_mismatch:*)
      "${_da_writer}" "install_failed" "missing" "model_integrity_failed"
      ;;
    *)
      "${_da_writer}" "install_failed" "missing" "model_download_failed"
      ;;
  esac
  return 1
}

verify_drumsep_rocm_torch_stack() {
  _vr_py="$1"
  [ -n "${_vr_py}" ] && [ -x "${_vr_py}" ] || return 1
  "${_vr_py}" -m pip --version >/dev/null 2>&1 || return 1
  STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${_vr_py}" -I -B - "${DRUMSEP_ACTIVE_ROCM_STACK_POLICY:-}" <<'PYROCMTORCH' >/dev/null 2>&1
import importlib.metadata as md
import os
import sys

sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
import torch, torchvision, torchaudio
from stemwerk_component_setup import DRUMSEP_ROCM_PROFILES, drumsep_rocm_profile_for_stack

versions = (str(torch.__version__), str(torchvision.__version__), str(torchaudio.__version__))
name = drumsep_rocm_profile_for_stack(*versions, torch.version.hip, torch.version.cuda)
if name is None or DRUMSEP_ROCM_PROFILES[name]["policy"] != sys.argv[1]:
    raise SystemExit(1)
for dist, loaded in zip(("torch", "torchvision", "torchaudio"), versions):
    if md.version(dist) != loaded:
        raise SystemExit(1)
PYROCMTORCH
}

install_drumsep_rocm_runtime() {
  _log="$(drumsep_rocm_log_file)"
  _py="$(drumsep_rocm_runtime_python)"
  : > "${_log}" || true
  log_stage "Installing optional DrumSep ROCm runtime"
  log_step "DrumSep ROCm runtime path: ${RUNTIME_BASE}/.venv-drumsep-rocm"
  log_step "DrumSep ROCm install log: ${_log}"

  if ! select_drumsep_rocm_torch_stack; then
    write_drumsep_rocm_state "install_failed" "missing" "rocm_profile_contract_mismatch"
    return 1
  fi
  STEMWERK_DRUMSEP_TORCH_PROFILE="$(basename "${DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL}")"

  # Repair path: a verified runtime is left untouched; a terminal model verdict
  # stops here; a healthy selected ROCm torch stack gets non-torch repair only.
  if [ -x "${_py}" ]; then
    log_step "Existing DrumSep ROCm runtime detected; running verification before reinstall"
    _verdict="$(drumsep_existing_runtime_verdict rocm)"
    if [ "${_verdict}" = "0" ]; then
      log_step "Existing DrumSep ROCm runtime verified; skipping reinstall"
      return 0
    fi
    if drumsep_verdict_is_terminal "${_verdict}"; then
      log_step "drumsep_terminal_verdict=${_verdict}; runtime repair not authorized"
      return 1
    fi
    if verify_drumsep_rocm_torch_stack "${_py}"; then
      log_step "drumsep_rocm_torch_stack_preserved=targeted_repair_without_reinstall"
      repair_drumsep_packages_preserving_torch rocm "${_py}" "${_log}" write_drumsep_rocm_state || return 1
      drumsep_assets_or_fail "${_py}" write_drumsep_rocm_state || return 1
      if verify_drumsep_rocm_runtime; then
        log_step "DrumSep ROCm targeted repair verification complete"
        return 0
      fi
      log_step "Targeted DrumSep ROCm post-repair verification failed; preserving healthy ROCm torch stack"
      return 1
    fi
    log_step "Existing DrumSep ROCm runtime failed verification; rebuilding"
  fi

  if ! drumsep_rocm_disk_preflight; then
    log_step "ROCm preflight failed: ${DRUMSEP_ROCM_PREFLIGHT_DETAIL:-unknown}"
    write_drumsep_rocm_state "disk_space_insufficient" "missing" "${DRUMSEP_ROCM_PREFLIGHT_DETAIL:-disk_space_insufficient}"
    return 1
  fi
  log_step "ROCm temp dir selected: ${DRUMSEP_ROCM_TMPDIR}"
  export TMPDIR="${DRUMSEP_ROCM_TMPDIR}"

  STEP_TOTAL="5"
  set_progress "1" "${STEP_TOTAL}" "Creating DrumSep ROCm runtime"
  rm -rf "${RUNTIME_BASE}/.venv-drumsep-rocm"
  if ! "${PYTHON}" -m venv "${RUNTIME_BASE}/.venv-drumsep-rocm" >> "${_log}" 2>&1; then
    write_drumsep_rocm_state "install_failed" "missing" "venv_create_failed"
    return 1
  fi
  if [ ! -x "${_py}" ]; then
    write_drumsep_rocm_state "install_failed" "missing" "python_missing_after_create"
    return 1
  fi

  set_progress "2" "${STEP_TOTAL}" "Upgrading ROCm runtime pip"
  if ! pip_install_with_scope drumsep "${_py}" --no-cache-dir --upgrade pip setuptools wheel >> "${_log}" 2>&1; then
    write_drumsep_rocm_state "install_failed" "missing" "pip_upgrade_failed"
    return 1
  fi

  set_progress "3" "${STEP_TOTAL}" "Installing ROCm torch stack"
  if ! prepare_drumsep_torch_wheelcache "rocm" "${_py}" "${DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL}"; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    write_drumsep_rocm_state "install_failed" "missing" "rocm_torch_install_failed"
    return 1
  fi
  if ! pip_install_with_scope drumsep "${_py}" --no-cache-dir --index-url "${DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL}" \
    "torch==${DRUMSEP_ACTIVE_ROCM_TORCH_VERSION}" \
    "torchvision==${DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION}" \
    "torchaudio==${DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION}" >> "${_log}" 2>&1; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    write_drumsep_rocm_state "install_failed" "missing" "rocm_torch_install_failed"
    return 1
  fi

  set_progress "4" "${STEP_TOTAL}" "Installing DrumSep packages"
  if ! write_drumsep_pip_constraints "${_py}" "rocm"; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    write_drumsep_rocm_state "install_failed" "missing" "package_install_failed"
    return 1
  fi
  if ! install_drumsep_mdxc_packages "${_py}" >> "${_log}" 2>&1; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    clear_drumsep_constraints
    write_drumsep_rocm_state "install_failed" "missing" "package_install_failed"
    return 1
  fi
  STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
  clear_drumsep_constraints
  if ! verify_drumsep_package_integrity "${_py}" >> "${_log}" 2>&1; then
    write_drumsep_rocm_state "install_failed" "missing" "pip_check_failed"
    return 1
  fi
  record_drumsep_inventory "${_py}" rocm

  set_progress "5" "${STEP_TOTAL}" "Verifying DrumSep ROCm runtime"
  drumsep_assets_or_fail "${_py}" write_drumsep_rocm_state || return 1
  if ! verify_drumsep_rocm_runtime; then
    return 1
  fi
  log_step "DrumSep ROCm runtime verification complete"
  return 0
}

verify_drumsep_cpu_torch_stack() {
  _vt_py="$1"
  [ -n "${_vt_py}" ] && [ -x "${_vt_py}" ] || return 1
  "${_vt_py}" -m pip --version >/dev/null 2>&1 || return 1
  "${_vt_py}" -I -B - "${DRUMSEP_TORCH_VERSION}+cpu" "${DRUMSEP_TORCHVISION_VERSION}+cpu" <<'PYDRUMTORCH' >/dev/null 2>&1
import importlib.metadata as md, sys
import torch, torchvision

exp_t, exp_v = sys.argv[1], sys.argv[2]
if md.version("torch") != exp_t or md.version("torchvision") != exp_v:
    raise SystemExit(1)
if str(getattr(torch, "__version__", "")) != exp_t or str(getattr(torchvision, "__version__", "")) != exp_v:
    raise SystemExit(1)
if getattr(torch.version, "hip", None) or getattr(torch.version, "cuda", None):
    raise SystemExit(1)
PYDRUMTORCH
}

verify_drumsep_cuda_runtime() {
  verify_drumsep_local_runtime cuda cuda
}

verify_drumsep_cuda_torch_stack() {
  "${1}" -I -B - "${SCRIPT_DIR}/_internal" <<'PYDRUMCUDA' >/dev/null 2>&1
import sys
sys.path.insert(0, sys.argv[1])
from stemwerk_component_setup import cuda_stack_available
raise SystemExit(0 if cuda_stack_available(require_device=False) else 1)
PYDRUMCUDA
}

install_drumsep_cuda_torch() {
  pip_install_with_scope drumsep "$1" --only-binary=:all: --index-url "${SELECTED_TORCH_INDEX}" \
    "torch==${ACTIVE_TORCH_VERSION}" "torchvision==${ACTIVE_TORCHVISION_VERSION}" \
    "torchaudio==${ACTIVE_TORCHAUDIO_VERSION}"
}

install_drumsep_runtime() {
  local _drum_source="${1:-cpu}"
  local _drum_writer=write_drumsep_state
  local _drum_verify=verify_drumsep_runtime
  _drumsep_log="$(drumsep_log_file "${_drum_source}")"
  _drumsep_py="$(drumsep_runtime_python "${_drum_source}")"
  local _drum_venv="${_drumsep_py%/bin/python}"
  _drumsep_step_total="4"
  STEMWERK_DRUMSEP_TORCH_PROFILE="cpu"
  if [ "${_drum_source}" = "cuda" ]; then
    _drum_writer=write_drumsep_cuda_state
    _drum_verify=verify_drumsep_cuda_runtime
    STEMWERK_DRUMSEP_TORCH_PROFILE="${SELECTED_TORCH_INDEX##*/}"
    is_managed_python_312_linux_x86_64 && wheelcache_pip_available || {
      "${_drum_writer}" install_failed missing cuda_torch_install_failed
      return 1
    }
  fi
  : > "${_drumsep_log}" || true
  log_stage "Installing optional DrumSep runtime"
  log_step "DrumSep runtime path: ${_drum_venv}"
  log_step "DrumSep install log: ${_drumsep_log}"
  if [ -x "${_drumsep_py}" ]; then
    log_step "Existing DrumSep runtime detected; running verification before reinstall"
    _verdict="$(drumsep_existing_runtime_verdict "${_drum_source}")"
    if [ "${_verdict}" = "0" ]; then
      log_step "Existing DrumSep runtime verified; skipping reinstall"
      return 0
    fi
    if drumsep_verdict_is_terminal "${_verdict}"; then
      log_step "drumsep_terminal_verdict=${_verdict}; runtime repair not authorized"
      return 1
    fi
    if { [ "${_drum_source}" = "cuda" ] && verify_drumsep_cuda_torch_stack "${_drumsep_py}"; } ||
       { [ "${_drum_source}" = "cpu" ] && verify_drumsep_cpu_torch_stack "${_drumsep_py}"; }; then
      log_step "drumsep_torch_stack_preserved=targeted_repair_without_reinstall"
      clear_drumsep_substep_state
      set_drumsep_substep_progress "3" "${_drumsep_step_total}" "Installing DrumSep packages"
      repair_drumsep_packages_preserving_torch "${_drum_source}" "${_drumsep_py}" "${_drumsep_log}" "${_drum_writer}" || return 1
      set_drumsep_substep_progress "4" "${_drumsep_step_total}" "Verifying DrumSep runtime"
      drumsep_assets_or_fail "${_drumsep_py}" "${_drum_writer}" || return 1
      if "${_drum_verify}"; then
        log_step "DrumSep targeted repair verification complete"
        return 0
      fi
      log_step "Targeted DrumSep post-repair verification failed; preserving healthy ${_drum_source} torch stack"
      return 1
    fi
    log_step "Existing DrumSep runtime failed verification; rebuilding"
  fi
  clear_drumsep_substep_state
  set_drumsep_substep_progress "1" "${_drumsep_step_total}" "Creating DrumSep runtime"
  if [ "${_drum_source}" = "cuda" ] && [ -e "${_drum_venv}" ]; then
    # Resolve the full governed stack before replacing any installed CUDA bytes.
    if ! STEMWERK_WHEELCACHE_PREFLIGHT=1 install_drumsep_cuda_torch "${PYTHON}" >> "${_drumsep_log}" 2>&1 ||
       ! write_drumsep_pip_constraints "${PYTHON}" cuda ||
       ! STEMWERK_WHEELCACHE_PREFLIGHT=1 install_drumsep_mdxc_packages "${PYTHON}" >> "${_drumsep_log}" 2>&1; then
      clear_drumsep_constraints
      "${_drum_writer}" install_failed missing cuda_torch_install_failed
      return 1
    fi
    clear_drumsep_constraints
  fi
  rm -rf "${_drum_venv}"
  if ! "${PYTHON}" -m venv "${_drum_venv}" >> "${_drumsep_log}" 2>&1; then
    "${_drum_writer}" "install_failed" "missing" "venv_create_failed"
    return 1
  fi
  if [ ! -x "${_drumsep_py}" ]; then
    "${_drum_writer}" "install_failed" "missing" "python_missing_after_create"
    return 1
  fi

  set_drumsep_substep_progress "2" "${_drumsep_step_total}" "Upgrading DrumSep pip"
  if ! pip_install_with_scope drumsep "${_drumsep_py}" --upgrade pip setuptools wheel >> "${_drumsep_log}" 2>&1; then
    "${_drum_writer}" "install_failed" "missing" "pip_upgrade_failed"
    return 1
  fi

  set_drumsep_substep_progress "3" "${_drumsep_step_total}" "Installing DrumSep packages"
  _drumsep_wheelhouse="$(bundled_drumsep_wheelhouse_dir || true)"
  if [ "${_drum_source}" = "cuda" ]; then
    if ! install_drumsep_cuda_torch "${_drumsep_py}" >> "${_drumsep_log}" 2>&1; then
      "${_drum_writer}" install_failed missing cuda_torch_install_failed
      return 1
    fi
  elif [ -n "${_drumsep_wheelhouse}" ]; then
    # The bundle is staged under the CPU torch profile bucket it declares.
    if ! pip_install_with_scope drumsep "${_drumsep_py}" --no-cache-dir --index-url "${DRUMSEP_CPU_TORCH_INDEX_URL}" \
      "torch==${DRUMSEP_TORCH_VERSION}+cpu" \
      "torchvision==${DRUMSEP_TORCHVISION_VERSION}+cpu" >> "${_drumsep_log}" 2>&1; then
      "${_drum_writer}" "install_failed" "missing" "cpu_torch_install_failed"
      return 1
    fi
  elif command -v wheelcache_pip_available >/dev/null 2>&1 && wheelcache_pip_available; then
    if ! prepare_drumsep_torch_wheelcache "cpu" "${_drumsep_py}" "${DRUMSEP_CPU_TORCH_INDEX_URL}"; then
      STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
      "${_drum_writer}" "install_failed" "missing" "cpu_torch_install_failed"
      return 1
    fi
    if ! pip_install_with_scope drumsep "${_drumsep_py}" --index-url "${DRUMSEP_CPU_TORCH_INDEX_URL}" \
      "torch==${DRUMSEP_TORCH_VERSION}+cpu" \
      "torchvision==${DRUMSEP_TORCHVISION_VERSION}+cpu" >> "${_drumsep_log}" 2>&1; then
      STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
      "${_drum_writer}" "install_failed" "missing" "cpu_torch_install_failed"
      return 1
    fi
  else
    if ! isolated_pip "${_drumsep_py}" install --no-cache-dir --index-url "${DRUMSEP_CPU_TORCH_INDEX_URL}" \
      "torch==${DRUMSEP_TORCH_VERSION}+cpu" \
      "torchvision==${DRUMSEP_TORCHVISION_VERSION}+cpu" >> "${_drumsep_log}" 2>&1; then
      "${_drum_writer}" "install_failed" "missing" "cpu_torch_install_failed"
      return 1
    fi
  fi
  if ! write_drumsep_pip_constraints "${_drumsep_py}" "${_drum_source}"; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    "${_drum_writer}" "install_failed" "missing" "package_install_failed"
    return 1
  fi
  if ! install_drumsep_mdxc_packages "${_drumsep_py}" >> "${_drumsep_log}" 2>&1; then
    STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
    clear_drumsep_constraints
    "${_drum_writer}" "install_failed" "missing" "package_install_failed"
    return 1
  fi
  STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
  clear_drumsep_constraints
  if ! verify_drumsep_package_integrity "${_drumsep_py}" >> "${_drumsep_log}" 2>&1; then
    "${_drum_writer}" "install_failed" "missing" "pip_check_failed"
    return 1
  fi
  record_drumsep_inventory "${_drumsep_py}" "${_drum_source}"

  set_drumsep_substep_progress "4" "${_drumsep_step_total}" "Verifying DrumSep runtime"
  drumsep_assets_or_fail "${_drumsep_py}" "${_drum_writer}" || return 1
  if ! "${_drum_verify}"; then
    return 1
  fi
  log_step "DrumSep runtime verification complete"
  return 0
}

resolve_core_target() {
  CORE_TARGET=""
  CORE_TARGET_DESC=""
  CORE_SUPPORTS_EXTRAS=0

  if [ -n "${STEMWERK_CORE_PATH:-}" ] && [ -e "${STEMWERK_CORE_PATH}" ]; then
    if is_core_source_bundle "${STEMWERK_CORE_PATH}"; then
      CORE_TARGET="${STEMWERK_CORE_PATH}"
      CORE_TARGET_DESC="STEMWERK_CORE_PATH source"
      CORE_SUPPORTS_EXTRAS=1
      return 0
    fi
    log_step "STEMWERK_CORE_PATH is set but incomplete: ${STEMWERK_CORE_PATH}"
    log_step "Required: pyproject.toml, src/stemwerk_core/__init__.py, src/stemwerk_core/separator.py"
  fi

  CORE_BUNDLE_DIR="${STEMWERK_CORE_BUNDLE_DIR:-${BUNDLED_CORE_DIR}}"
  if [ -d "${CORE_BUNDLE_DIR}" ]; then
    if is_core_source_bundle "${CORE_BUNDLE_DIR}"; then
      CORE_TARGET="${CORE_BUNDLE_DIR}"
      CORE_TARGET_DESC="bundled source"
      CORE_SUPPORTS_EXTRAS=1
      return 0
    fi
    log_step "Bundled stemwerk-core source is incomplete: ${CORE_BUNDLE_DIR}"
    log_step "Required: pyproject.toml, src/stemwerk_core/__init__.py, src/stemwerk_core/separator.py"
  fi

  return 1
}

venv_torch_requires_rebuild() {
  _venv_py="$1"
  [ -x "${_venv_py}" ] || return 1
  _probe="$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" STEMWERK_BACKEND="${BACKEND:-}" "${_venv_py}" - <<'PY' 2>/dev/null || true
import os
backend = os.environ.get("STEMWERK_BACKEND", "")
try:
    import torch
    ver = getattr(torch, "__version__", "")
    core = ver.split("+", 1)[0]
    parts = core.split(".")
    major = int(parts[0])
    minor = int(parts[1])
    hip = getattr(getattr(torch, "version", None), "hip", None)
    allow_cuda = False
    if backend == "cuda":
        import sys
        sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
        from stemwerk_component_setup import cuda_stack_available
        allow_cuda = cuda_stack_available(require_device=False)
    if allow_cuda:
        print("ok|" + ver)
    elif backend == "rocm" and (major, minor) == (2, 10) and hip:
        print("ok|" + ver)
    elif major > 2 or (major == 2 and minor >= 6):
        print("rebuild|" + ver)
    else:
        print("ok|" + ver)
except Exception:
    print("missing")
PY
)"
  case "${_probe}" in
    rebuild\|*)
      log_step "Existing venv has incompatible torch ${_probe#rebuild|}; rebuilding .venv for audio-separator 0.23.0 compatibility"
      return 0
      ;;
    ok\|*)
      log_step "Existing venv torch is compatible: ${_probe#ok|}"
      ;;
  esac
  return 1
}

bundled_main_wheel_present() {
  # A public pin (2.5.1) is satisfied by a local-tagged artifact (2.5.1+cpu)
  # exactly as pip's PEP 440 matching does; an exact local pin must match.
  _bw_dir="$1"
  _bw_name="$2"
  _bw_ver="$3"
  for _bw_whl in "${_bw_dir}/${_bw_name}-${_bw_ver}-"*.whl "${_bw_dir}/${_bw_name}-${_bw_ver}+"*.whl; do
    case "${_bw_ver}" in
      *+*) case "${_bw_whl}" in "${_bw_dir}/${_bw_name}-${_bw_ver}-"*) ;; *) continue ;; esac ;;
    esac
    [ -f "${_bw_whl}" ] && return 0
  done
  return 1
}

bundled_main_has_required_torch_stack() {
  _dir="$(bundled_main_wheelhouse_dir || true)"
  [ -n "${_dir}" ] || return 1
  bundled_main_wheel_present "${_dir}" torch "${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}}" || return 1
  bundled_main_wheel_present "${_dir}" torchvision "${ACTIVE_TORCHVISION_VERSION:-${PINNED_TORCHVISION_VERSION}}" || return 1
  bundled_main_wheel_present "${_dir}" torchaudio "${ACTIVE_TORCHAUDIO_VERSION:-${PINNED_TORCHAUDIO_VERSION}}" || return 1
  return 0
}

log_nvidia_packages() {
  NVIDIA_PKGS="$("${VENV_PY}" -m pip list 2>/dev/null | awk '/^nvidia-/{print $1"=="$2}')"
  if [ -n "${NVIDIA_PKGS}" ]; then
    log_step "WARNING: NVIDIA packages detected after ${1}: ${NVIDIA_PKGS}"
  else
    log_step "No NVIDIA packages detected after ${1}"
  fi
}

# Modular CUDA uses the same pinned identity as Component Setup verification.
# Parse data as fields, never evaluate manifest text as shell commands.
configure_component_cuda_profile() {
  [ "${COMPONENT_BACKEND}" = "cuda" ] || return 0
  _cuda_settings="$("${PYTHON}" -I -B - "${SCRIPT_DIR}/_internal/stemwerk_components.json" "${CUDA_PROFILE_NAME:-}" <<'PYCUDACONFIG'
import json, sys
registry = json.load(open(sys.argv[1]))
p = registry["cuda_profile"]
if sys.argv[2]:
    p = {**p, **registry["cuda_profile_" + sys.argv[2]]}
keys = ("id", "torch", "torchvision", "torchaudio", "index_url", "numpy", "numba", "llvmlite")
values = [p[key] for key in keys]
if any(not isinstance(value, str) or not value or "|" in value or "\n" in value for value in values):
    raise SystemExit(1)
print("|".join(values))
PYCUDACONFIG
)" || return 1
  [ -n "${_cuda_settings}" ] || return 1
  IFS='|' read -r TORCH_RUNTIME_POLICY ACTIVE_TORCH_VERSION ACTIVE_TORCHVISION_VERSION ACTIVE_TORCHAUDIO_VERSION SELECTED_TORCH_INDEX PINNED_NUMPY_VERSION PINNED_NUMBA_VERSION PINNED_LLVM_VERSION <<CUDACONFIG
${_cuda_settings}
CUDACONFIG
}

install_linux_torch_stack() {
  _mode="$1"
  _index="${2:-}"
  _pip_rc=1
  TORCH_STACK_INSTALLED_THIS_RUN=0
  if verify_current_torch_stack "${VENV_PY}" "${_mode}" "before_install"; then
    log_step "torch_install_skipped=current_stack_already_matches_requested_pin"
    return 0
  fi
  # Build the pinned torch stack as literal positional arguments. POSIX sh has
  # no arrays; quoted positional parameters preserve each specifier exactly,
  # without word splitting or a second shell parse. Never assemble these into
  # a string for re-interpretation.
  set -- "torch==${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}}" \
    "torchvision==${ACTIVE_TORCHVISION_VERSION:-${PINNED_TORCHVISION_VERSION}}" \
    "torchaudio==${ACTIVE_TORCHAUDIO_VERSION:-${PINNED_TORCHAUDIO_VERSION}}"
  # Choose the route before touching the existing stack. "managed" goes
  # through the verified wheelcache; "direct" is the legacy explicit-index
  # fallback, an online-only exception.
  _route="managed"
  _managed_helper=0
  if command -v wheelcache_pip_available >/dev/null 2>&1 && wheelcache_pip_available; then
    _managed_helper=1
  elif [ -n "${BUNDLED_PAYLOAD_DIR:-}" ] && [ -d "${BUNDLED_PAYLOAD_DIR}/wheels/main" ]; then
    log_step "wheelcache_bundle_integrity: verified wheelcache helper unavailable"
    return 3
  fi
  case "${_mode}" in
    cpu)
      _route_index="https://download.pytorch.org/whl/cpu"
      log_step "Torch source index: https://download.pytorch.org/whl/cpu (torch/torchaudio pinned to ${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}})"
      if [ "${_managed_helper}" -eq 0 ] && ! bundled_main_has_required_torch_stack; then
        log_step "Bundled main wheelhouse does not contain the requested torch stack; using CPU index fallback"
        _route="direct"
      fi
      ;;
    rocm)
      _route_index="${_index}"
      log_step "Torch source index: ${_index} (torch/torchaudio pinned to ${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}})"
      if [ "${_managed_helper}" -eq 0 ] && ! bundled_main_has_required_torch_stack; then
        log_step "Bundled main wheelhouse does not contain the requested torch stack; using ROCm index fallback"
        _route="direct"
      fi
      ;;
    cuda)
      if [ "${COMPONENT_BACKEND}" = "cuda" ]; then
        _route_index="${SELECTED_TORCH_INDEX}"
      else
        _route_index="https://pypi.org/simple"
        log_step "Torch source index: default pip index (torch/torchaudio pinned to ${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}})"
        if [ "${_managed_helper}" -eq 0 ] && ! bundled_main_has_required_torch_stack; then
          log_step "Bundled main wheelhouse does not contain the requested torch stack; using default pip index fallback"
          _route="direct"
        fi
      fi
      ;;
    *)
      return 1
      ;;
  esac
  # Offline, the existing stack is removed only once the complete replacement
  # closure is known to resolve from verified local artifacts: the torch stack
  # together with the runtime pins this function re-enforces afterwards.
  if offline_policy_active; then
    if [ "${_route}" = "direct" ]; then
      log_step "offline_torch_replacement_refused: ${_mode} route=direct_index requires network; existing torch stack left unchanged"
      set_status "deps_failed" "offline_torch_replacement_unavailable"
      return 1
    fi
    _preflight_constraints=""
    [ -n "${CONSTRAINTS_FILE:-}" ] && _preflight_constraints="${CONSTRAINTS_FILE}"
    # shellcheck disable=SC2046 # pin specs are single words
    _replacement_rc=0
    STEMWERK_WHEELCACHE_PREFLIGHT=1 pip_install_with_scope main "${VENV_PY}" --upgrade --force-reinstall --no-cache-dir \
        ${_preflight_constraints:+-c "${_preflight_constraints}"} --index-url "${_route_index}" "$@" $(runtime_python_pin_specs) >> "${LOG_FILE}" 2>&1 || _replacement_rc=$?
    if [ "${_replacement_rc}" -ne 0 ]; then
      log_step "offline_torch_replacement_refused: ${_mode} replacement closure unavailable offline; existing torch stack left unchanged"
      set_status "deps_failed" "offline_torch_replacement_unavailable"
      [ "${_replacement_rc}" -ne 3 ] || return 3
      return 1
    fi
    log_step "offline_torch_replacement_verified: ${_mode} closure resolves from verified local artifacts"
  fi
  # The managed install resolves and verifies its replacement before pip
  # mutates the runtime. Only the legacy route needs the explicit uninstall.
  if [ "${_managed_helper}" -eq 0 ]; then
    log_step "Uninstalling existing torch/vision/audio before ${_mode} torch install"
    "${VENV_PY}" -m pip uninstall -y torch torchvision torchaudio >> "${LOG_FILE}" 2>&1 || true
  fi
  if [ "${_route}" = "managed" ]; then
    pip_install_with_scope main "${VENV_PY}" --upgrade --force-reinstall --no-cache-dir --index-url "${_route_index}" "$@" >> "${LOG_FILE}" 2>&1
    _pip_rc=$?
  else
    isolated_pip "${VENV_PY}" install --upgrade --force-reinstall --no-cache-dir --index-url "${_route_index}" "$@" >> "${LOG_FILE}" 2>&1
    _pip_rc=$?
  fi
  if [ "${_pip_rc}" -ne 0 ]; then
    log_step "${_mode} torch pip install failed with exit code ${_pip_rc}"
    [ "${_route}" != "managed" ] || [ "${_pip_rc}" -ne 3 ] || return 3
    return 1
  fi
  enforce_runtime_python_pins || return 1
  if verify_current_torch_stack "${VENV_PY}" "${_mode}" "after_install"; then
    TORCH_STACK_INSTALLED_THIS_RUN=1
    TORCH_STACK_VERIFY_AFTER_INSTALL="ok"
    return 0
  fi
  TORCH_STACK_VERIFY_AFTER_INSTALL="failed"
  return 1
}

assert_pinned_torch_stack() {
  _venv_py="$1"
  _probe="$("${_venv_py}" - <<PY 2>/dev/null || true
expected_torch = "${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}}"
expected_torchaudio = "${ACTIVE_TORCHAUDIO_VERSION:-${PINNED_TORCHAUDIO_VERSION}}"
def core(ver):
    return str(ver).split("+", 1)[0]
try:
    import torch
    torch_ver = getattr(torch, "__version__", "")
except Exception as exc:
    print("error|torch_import|" + str(exc))
    raise SystemExit(0)
try:
    import torchaudio
    torchaudio_ver = getattr(torchaudio, "__version__", "")
except Exception as exc:
    print("error|torchaudio_import|" + str(exc))
    raise SystemExit(0)
versions_match = core(torch_ver) == core(expected_torch) and core(torchaudio_ver) == core(expected_torchaudio)
if "${COMPONENT_BACKEND}" == "cuda":
    versions_match = torch_ver == expected_torch and torchaudio_ver == expected_torchaudio
if versions_match:
    print("ok|" + torch_ver + "|" + torchaudio_ver)
else:
    print("bad|" + torch_ver + "|" + torchaudio_ver)
PY
)"
  case "${_probe}" in
    ok\|*)
      log_step "Pinned torch assertion passed: torch=$(printf "%s" "${_probe}" | cut -d'|' -f2) torchaudio=$(printf "%s" "${_probe}" | cut -d'|' -f3)"
      return 0
      ;;
  esac
  log_step "Pinned torch assertion failed: ${_probe}"
  printf "STEMwerk bootstrap failed: expected torch=%s and torchaudio=%s after setup.\n" "${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}}" "${ACTIVE_TORCHAUDIO_VERSION:-${PINNED_TORCHAUDIO_VERSION}}" >&2
  return 1
}

verify_current_torch_stack() {
  _venv_py="$1"
  _backend="$2"
  _label="${3:-current}"
  _probe="$("${_venv_py}" - <<PY 2>/dev/null || true
expected_torch = "${ACTIVE_TORCH_VERSION:-${PINNED_TORCH_VERSION}}"
expected_torchvision = "${ACTIVE_TORCHVISION_VERSION:-${PINNED_TORCHVISION_VERSION}}"
expected_torchaudio = "${ACTIVE_TORCHAUDIO_VERSION:-${PINNED_TORCHAUDIO_VERSION}}"
expected_backend = "${_backend}"
component_backend = "${COMPONENT_BACKEND}"
def core(ver):
    return str(ver).split("+", 1)[0]
try:
    import torch
    import torchvision
    import torchaudio
except Exception as exc:
    print("error|import|" + str(exc))
    raise SystemExit(0)
torch_ver = getattr(torch, "__version__", "")
torchvision_ver = getattr(torchvision, "__version__", "")
torchaudio_ver = getattr(torchaudio, "__version__", "")
if core(torch_ver) != core(expected_torch):
    print("bad|torch_version|" + torch_ver)
    raise SystemExit(0)
if core(torchvision_ver) != core(expected_torchvision):
    print("bad|torchvision_version|" + torchvision_ver)
    raise SystemExit(0)
if core(torchaudio_ver) != core(expected_torchaudio):
    print("bad|torchaudio_version|" + torchaudio_ver)
    raise SystemExit(0)
hip = getattr(getattr(torch, "version", None), "hip", None)
cuda = getattr(getattr(torch, "version", None), "cuda", None)
if component_backend == "cuda" and (torch_ver != expected_torch or torchvision_ver != expected_torchvision or torchaudio_ver != expected_torchaudio or cuda != ("12.6" if expected_torch.endswith("+cu126") else "12.8") or hip):
    print("bad|cuda_profile|" + torch_ver)
    raise SystemExit(0)
if expected_backend == "cpu" and (hip or cuda):
    print("bad|backend|not_cpu_build")
    raise SystemExit(0)
if expected_backend == "rocm" and (hip is None or str(hip) == ""):
    print("bad|backend|missing_rocm_hip")
    raise SystemExit(0)
if expected_backend == "cuda" and (cuda is None or str(cuda) == ""):
    print("bad|backend|missing_cuda_version")
    raise SystemExit(0)
print("ok|" + torch_ver + "|" + torchvision_ver + "|" + torchaudio_ver + "|backend=" + expected_backend)
PY
)"
  case "${_probe}" in
    ok\|*)
      log_step "torch_stack_verify_after_install=ok context=${_label} detail=${_probe}"
      return 0
      ;;
  esac
  log_step "torch_stack_verify_after_install=failed context=${_label} detail=${_probe}"
  return 1
}

runtime_python_pin_specs() {
  # One list for enforcement and for the offline replacement preflight.
  printf '%s\n' "numpy==${PINNED_NUMPY_VERSION}" "llvmlite==${PINNED_LLVM_VERSION}" \
    "numba==${PINNED_NUMBA_VERSION}" "librosa==0.11.0"
}

enforce_runtime_python_pins() {
  if [ -z "${VENV_PY}" ] || [ ! -x "${VENV_PY}" ]; then
    return 1
  fi
  _pin_probe_rc=0
  "${VENV_PY}" -B - "${PINNED_NUMPY_VERSION}" "${PINNED_LLVM_VERSION}" "${PINNED_NUMBA_VERSION}" <<'PYPINS' >/dev/null 2>&1 || _pin_probe_rc=$?
import importlib, importlib.metadata as md, sys
names = ("numpy", "llvmlite", "numba", "librosa")
try:
    if any(md.version(name) != expected for name, expected in zip(names, [*sys.argv[1:], "0.11.0"])):
        raise SystemExit(1)
except md.PackageNotFoundError:
    raise SystemExit(1)
try:
    for name in names:
        importlib.import_module(name)
except Exception:
    raise SystemExit(2)
PYPINS
  if [ "${_pin_probe_rc}" -eq 0 ]; then
    log_step "runtime_python_pins_skipped=already_satisfied"
    return 0
  fi
  log_step "Enforcing runtime Python deps: numpy==${PINNED_NUMPY_VERSION} numba==${PINNED_NUMBA_VERSION} llvmlite==${PINNED_LLVM_VERSION} librosa==0.11.0"
  # shellcheck disable=SC2046 # pin specs are single words
  set -- --upgrade --no-cache-dir $(runtime_python_pin_specs)
  if [ "${_pin_probe_rc}" -eq 2 ]; then
    # Matching metadata but broken imports is a repair, not normal enforcement.
    set -- --force-reinstall "$@"
  fi
  if [ -n "${CONSTRAINTS_FILE:-}" ]; then
    set -- -c "${CONSTRAINTS_FILE}" "$@"
  fi
  pip_install_with_scope main "${VENV_PY}" "$@" >> "${LOG_FILE}" 2>&1
}

if [ -z "${RUNTIME_BASE}" ]; then
  echo "Missing runtime base" >&2
  exit 1
fi

# Retain each provisioning attempt's resolved artifact set (names, versions,
# digests, source buckets and acquisition origins) for replay and support.
case "${STEMWERK_PROVISIONING_ATTEMPT_ID:-}" in
  *[!0-9a-f]*|'') ;;
  *)
    if [ "${#STEMWERK_PROVISIONING_ATTEMPT_ID}" -eq 32 ] && [ -z "${STEMWERK_WHEELCACHE_AUDIT_LOG:-}" ]; then
      mkdir -p "${RUNTIME_BASE}/state/provisioning_attempts" >/dev/null 2>&1 || true
      STEMWERK_WHEELCACHE_AUDIT_LOG="${RUNTIME_BASE}/state/provisioning_attempts/${STEMWERK_PROVISIONING_ATTEMPT_ID}.wheelcache.jsonl"
      export STEMWERK_WHEELCACHE_AUDIT_LOG
    fi
    ;;
esac

# Exit before bootstrap discovery, provision, or log truncation.
if [ "${MODE}" = "drumsep-verify-only" ]; then
  export PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INDEX=1
  case "${COMPONENT_BACKEND}:${DRUMSEP_VERIFY_SOURCE}" in
    cpu:cpu|cpu:rocm) verify_drumsep_runtime "${DRUMSEP_VERIFY_SOURCE}" ;;
    cuda:cuda|cpu:cuda) verify_drumsep_local_runtime "${COMPONENT_BACKEND}" cuda ;;
    rocm:rocm) verify_drumsep_rocm_runtime ;;
    *) exit 64 ;;
  esac
  exit $?
fi

log_stage "Bootstrap started"
log_step "Requested mode: ${MODE}"
log_step "Downloaded models are kept at: $(model_cache_dir)"
if [ "${MODE}" = "rebuild-venv" ] && [ -d "${RUNTIME_BASE}/.venv" ]; then
  # Offline, a rebuild cannot be checked for feasibility before deletion, so
  # the existing runtime is kept and repaired in place through verified,
  # preflighted replacements.
  if offline_policy_active; then
    log_step "offline_venv_rebuild_deferred: existing ${RUNTIME_BASE}/.venv kept; repairing in place under the offline policy"
  else
    log_step "Removing existing virtual environment: ${RUNTIME_BASE}/.venv"
    rm -rf "${RUNTIME_BASE}/.venv"
  fi
fi
log_step "Preparing runtime directories"
log_step "Clearing GPU override env vars (HIP_VISIBLE_DEVICES/HSA_OVERRIDE_GFX_VERSION/ROCR_VISIBLE_DEVICES/CUDA_VISIBLE_DEVICES)"
log_step "GPU env before clear: HIP_VISIBLE_DEVICES=${HIP_VISIBLE_DEVICES:-} HSA_OVERRIDE_GFX_VERSION=${HSA_OVERRIDE_GFX_VERSION:-} ROCR_VISIBLE_DEVICES=${ROCR_VISIBLE_DEVICES:-} CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-}"
unset HIP_VISIBLE_DEVICES HSA_OVERRIDE_GFX_VERSION ROCR_VISIBLE_DEVICES CUDA_VISIBLE_DEVICES
log_step "GPU env after clear: HIP_VISIBLE_DEVICES=${HIP_VISIBLE_DEVICES:-} HSA_OVERRIDE_GFX_VERSION=${HSA_OVERRIDE_GFX_VERSION:-} ROCR_VISIBLE_DEVICES=${ROCR_VISIBLE_DEVICES:-} CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-}"
if command -v rocminfo >/dev/null 2>&1; then
  log_step "rocminfo summary (filtered)"
  env -u HIP_VISIBLE_DEVICES -u HSA_OVERRIDE_GFX_VERSION -u ROCR_VISIBLE_DEVICES -u CUDA_VISIBLE_DEVICES \
    rocminfo 2>/dev/null | grep -E "Name:|Marketing Name:|gfx|Device Type|Vendor Name" | head -n 40 | \
    while read -r line; do log_step "rocminfo: ${line}"; done
fi
if command -v rocm-smi >/dev/null 2>&1; then
  log_step "rocm-smi summary"
  env -u HIP_VISIBLE_DEVICES -u HSA_OVERRIDE_GFX_VERSION -u ROCR_VISIBLE_DEVICES -u CUDA_VISIBLE_DEVICES \
    rocm-smi 2>/dev/null | head -n 40 | while read -r line; do log_step "rocm-smi: ${line}"; done
fi
mkdir -p "${RUNTIME_BASE}/state" "${RUNTIME_BASE}/logs" "${RUNTIME_BASE}/bin" "${RUNTIME_BASE}/ffmpeg" "${RUNTIME_BASE}/python"

STATUS="ok"
STATUS_REASON=""
TORCH_STACK_INSTALLED_THIS_RUN=0
TORCH_STACK_VERIFY_AFTER_INSTALL="not_run"
TORCH_PIN_REAPPLY_REASON="not_needed"
PYTHON=""
FFMPEG=""
VENV_PY=""
PYTHON_PATH=""
SUPPORTED_PYTHON_FOUND="no"
DETECTED_PYTHON_VERSION=""
DETECTED_PYTHON_PATH=""
# Conservative default on Linux to avoid extra GPU deps unless explicitly needed.
PACKAGE="audio-separator==0.23.0"
ONNX_PACKAGE="onnxruntime"
CORE_EXTRA=""
PROFILE="linux-cpu"
BACKEND="cpu"
BACKEND_REASON=""
BACKEND_NOTE=""
BACKEND_DEPS_COMPLETE="unknown"
BACKEND_DEPS_REASON=""
ACTIVE_TORCH_VERSION="${PINNED_TORCH_VERSION}"
ACTIVE_TORCHVISION_VERSION="${PINNED_TORCHVISION_VERSION}"
ACTIVE_TORCHAUDIO_VERSION="${PINNED_TORCHAUDIO_VERSION}"
SELECTED_TORCH_STACK=""
ROCM_DETECTED_DEVICES=""
ROCM_SELECTED_DEVICE=""
ROCM_FALLBACK_REASON=""
TORCH_RUNTIME_POLICY="service_line_default_torch_lt_2_6"
RUNTIME_VERIFY_DETAIL=""
BUILD_TOOLS_MISSING="no"
AUDIO_SEPARATOR_IMPORT="unknown"
AUDIO_SEPARATOR_DEPS_COMPLETE="unknown"
CONSTRAINTS_FILE=""
DRUMSEP_CONSTRAINTS_FILE=""
STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
SELECTED_TORCH_INDEX=""
STEP_INDEX=""
STEP_TOTAL="5"
STEP_LABEL=""
DRUMSEP_STEP_INDEX=""
DRUMSEP_STEP_TOTAL=""
DRUMSEP_STEP_LABEL=""
VENV_CREATE_REASON=""
MANAGED_PYTHON_ENABLED="yes"
MANAGED_PYTHON_STATUS="missing"
MANAGED_PYTHON_VERSION=""
MANAGED_PYTHON_RELEASE=""
MANAGED_PYTHON_PLATFORM=""
MANAGED_PYTHON_ARCH=""
MANAGED_PYTHON_URL=""
MANAGED_PYTHON_SHA256_OK="no"
MANAGED_PYTHON_PATH=""
MANAGED_PYTHON_ERROR=""
MANAGED_PYTHON_REPLACED="no"
MANAGED_PYTHON_ROLLBACK="no"
SYSTEM_PYTHON_PATH=""
SYSTEM_PYTHON_VERSION=""
SYSTEM_PYTHON_USED="no"

if [ -f "${SCRIPT_DIR}/_internal/STEMwerk_Managed_Python.sh" ]; then
  . "${SCRIPT_DIR}/_internal/STEMwerk_Managed_Python.sh"
  managed_python_init_state
fi

set_progress "1" "${STEP_TOTAL}" "Preparing runtime"

GPU_MODE=0
if command -v nvidia-smi >/dev/null 2>&1; then
  if nvidia-smi -L >/dev/null 2>&1; then
    GPU_MODE=1
  fi
fi
if [ "${GPU_MODE}" -eq 0 ] && [ -c "/dev/nvidia0" ]; then
  GPU_MODE=1
fi

ROCM_MODE=0
if [ -d "/opt/rocm" ] || [ -n "${ROCM_PATH:-}" ] || command -v rocminfo >/dev/null 2>&1 || command -v rocm-smi >/dev/null 2>&1; then
  ROCM_MODE=1
fi
ROCM_GFX1201=0
if command -v rocminfo >/dev/null 2>&1; then
  if env -u HIP_VISIBLE_DEVICES -u HSA_OVERRIDE_GFX_VERSION -u ROCR_VISIBLE_DEVICES -u CUDA_VISIBLE_DEVICES \
    rocminfo 2>/dev/null | grep -qi "gfx1201\\|rx 9070\\|radeon rx 9070"; then
    ROCM_GFX1201=1
  fi
fi

case "${ROCM_RUNTIME}" in
  rocm7) ROCM_GFX1201=1 ;;
  legacy) ROCM_GFX1201=0 ;;
esac

if [ "${ROCM_MODE}" -eq 1 ] && [ "${GPU_MODE}" -eq 0 ]; then
  log_step "ROCm detected; enabling ROCm packages"
  CORE_EXTRA="[rocm]"
  PROFILE="linux-rocm"
  BACKEND="rocm"
elif [ "${GPU_MODE}" -eq 1 ]; then
  log_step "CUDA-capable NVIDIA detected; enabling GPU packages"
  PACKAGE="audio-separator[gpu]==0.23.0"
  CORE_EXTRA="[gpu]"
  PROFILE="linux-cuda"
  BACKEND="cuda"
elif [ "${ROCM_MODE}" -eq 1 ]; then
  log_step "ROCm detected; enabling ROCm packages"
  CORE_EXTRA="[rocm]"
  PROFILE="linux-rocm"
  BACKEND="rocm"
fi

# Component setup has an explicit profile. Legacy Setup retains auto detection.
if [ "${COMPONENT_BACKEND}" = "cpu" ]; then
  BACKEND="cpu"
  PROFILE="linux-cpu"
  PACKAGE="audio-separator==0.23.0"
  CORE_EXTRA=""
elif [ "${COMPONENT_BACKEND}" = "cuda" ]; then
  BACKEND="cuda"
  PROFILE="linux-cuda"
  PACKAGE="audio-separator==0.23.0"
  CORE_EXTRA=""
  ONNX_PACKAGE="onnxruntime==1.29.0"
elif [ "${COMPONENT_BACKEND}" = "rocm" ]; then
  if [ "${ROCM_GFX1201}" -ne 1 ] && [ "${ROCM_RUNTIME}" != "legacy" ]; then
    log_step "Selected ROCm profile requires a detected gfx1201 adapter"
    exit 1
  fi
  BACKEND="rocm"
  PROFILE="linux-rocm"
  CORE_EXTRA="[rocm]"
fi

if [ "${MODE}" = "ready-to-go-verify" ]; then
  run_ready_to_go_verify_only
fi

set_progress "2" "${STEP_TOTAL}" "Installing Python runtime"
log_step "Checking Python"
is_pyenv_shim() {
  case "$1" in
    *"/.pyenv/shims/"*) return 0 ;;
    *) return 1 ;;
  esac
}

command_path() {
  local cmd="$1"
  command -v "${cmd}" 2>/dev/null | while IFS= read -r line; do
    case "${line}" in
      /*)
        if [ -x "${line}" ]; then
          printf "%s\n" "${line}"
          exit 0
        fi
        ;;
    esac
  done
}

UNSUPPORTED_PYTHON_VERSION=""
UNSUPPORTED_PYTHON_PATH=""
MANAGED_PYTHON=""

python_major_minor() {
  local py="$1"
  if [ ! -x "$py" ]; then
    return 1
  fi
  local out
  out="$("$py" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || true)"
  if [ -z "${out}" ]; then
    return 1
  fi
  printf "%s" "${out}"
  return 0
}

python_full_version() {
  local py="$1"
  if [ ! -x "$py" ]; then
    return 1
  fi
  local out
  out="$("$py" -c 'import platform; print(platform.python_version())' 2>/dev/null || true)"
  if [ -z "${out}" ]; then
    return 1
  fi
  printf "%s" "${out}"
  return 0
}

is_supported_python() {
  local py="$1"
  local mm
  mm="$(python_major_minor "$py" || true)"
  case "${mm}" in
    3.10|3.11|3.12)
      SUPPORTED_PYTHON_FOUND="yes"
      DETECTED_PYTHON_VERSION="$(python_full_version "$py" || printf "%s" "${mm}")"
      DETECTED_PYTHON_PATH="${py}"
      return 0
      ;;
  esac
  if [ -n "${mm}" ]; then
    local full
    full="$(python_full_version "$py" || printf "%s" "${mm}")"
    if [ -z "${SYSTEM_PYTHON_PATH}" ]; then
      SYSTEM_PYTHON_PATH="${py}"
      SYSTEM_PYTHON_VERSION="${full}"
    fi
    log_step "Ignoring unsupported Python ${full} at ${py} (need 3.10-3.12)"
    UNSUPPORTED_PYTHON_VERSION="${full}"
    UNSUPPORTED_PYTHON_PATH="${py}"
    if [ -z "${DETECTED_PYTHON_VERSION}" ]; then
      DETECTED_PYTHON_VERSION="${full}"
      DETECTED_PYTHON_PATH="${py}"
    fi
  fi
  return 1
}

find_pyenv_real() {
  if [ -d "${HOME}/.pyenv/versions" ]; then
    for p in \
      "${HOME}/.pyenv/versions/"*/bin/python3.12 \
      "${HOME}/.pyenv/versions/"*/bin/python3.11 \
      "${HOME}/.pyenv/versions/"*/bin/python3.10 \
      "${HOME}/.pyenv/versions/"*/bin/python3
    do
      if [ -x "$p" ] && is_supported_python "$p"; then
        PYTHON="$p"
        return 0
      fi
    done
  fi
  return 1
}

find_managed_python() {
  for p in \
    "${RUNTIME_BASE}/python/bin/python3.12" \
    "${RUNTIME_BASE}/python/bin/python3.11" \
    "${RUNTIME_BASE}/python/bin/python3.10" \
    "${RUNTIME_BASE}/python/bin/python3" \
    "${RUNTIME_BASE}/python/python3.12" \
    "${RUNTIME_BASE}/python/python3.11" \
    "${RUNTIME_BASE}/python/python3.10" \
    "${RUNTIME_BASE}/python/python3"
  do
    if [ -x "$p" ] && is_supported_python "$p"; then
      MANAGED_PYTHON="$p"
      PYTHON="$p"
      return 0
    fi
  done
  return 1
}

install_managed_python_runtime() {
  log_step "Attempting STEMwerk-managed Python runtime acquisition"
  for src in \
    "${STEMWERK_MANAGED_PYTHON_SOURCE:-}" \
    "${SCRIPT_DIR}/python" \
    "${SCRIPT_DIR}/runtime/python" \
    "${SCRIPT_DIR}/_runtime/python" \
    "${SCRIPT_DIR}/../runtime/python"
  do
    if [ -n "${src}" ] && [ -d "${src}" ]; then
      log_step "Found local managed Python source: ${src}"
      rm -rf "${RUNTIME_BASE}/python.tmp"
      mkdir -p "${RUNTIME_BASE}/python.tmp" || return 1
      if cp -R "${src}/." "${RUNTIME_BASE}/python.tmp/" >> "${LOG_FILE}" 2>&1; then
        if find_managed_python_from_dir "${RUNTIME_BASE}/python.tmp"; then
          rm -rf "${RUNTIME_BASE}/python"
          mv "${RUNTIME_BASE}/python.tmp" "${RUNTIME_BASE}/python" || return 1
          log_step "Installed STEMwerk-managed Python runtime under ${RUNTIME_BASE}/python"
          return 0
        fi
      fi
      rm -rf "${RUNTIME_BASE}/python.tmp"
    fi
  done
  log_step "No local STEMwerk-managed Python runtime payload is available"
  return 1
}

find_managed_python_from_dir() {
  local base="$1"
  for p in \
    "${base}/bin/python3.12" \
    "${base}/bin/python3.11" \
    "${base}/bin/python3.10" \
    "${base}/bin/python3" \
    "${base}/python3.12" \
    "${base}/python3.11" \
    "${base}/python3.10" \
    "${base}/python3"
  do
    if [ -x "$p" ] && is_supported_python "$p"; then
      return 0
    fi
  done
  return 1
}

if [ -f "${SCRIPT_DIR}/_internal/STEMwerk_Managed_Python.sh" ]; then
  . "${SCRIPT_DIR}/_internal/STEMwerk_Managed_Python.sh"
  managed_python_init_state
fi

if find_managed_python; then
  MANAGED_PYTHON_STATUS="existing"
  MANAGED_PYTHON_PATH="${PYTHON}"
  log_step "Using managed Python: ${PYTHON}"
fi

if [ -z "${PYTHON}" ]; then
  if install_managed_python_runtime && find_managed_python; then
    log_step "Using managed Python after acquisition: ${PYTHON}"
  fi
fi

if [ -z "${PYTHON}" ] && ! find_pyenv_real; then
  for p in \
    "/usr/local/bin/python3.12" \
    "/usr/bin/python3.12" \
    "/usr/local/bin/python3.11" \
    "/usr/bin/python3.11" \
    "/usr/local/bin/python3.10" \
    "/usr/bin/python3.10" \
    "/usr/local/bin/python3" \
    "/usr/bin/python3" \
    "/snap/bin/python3"
  do
    if [ -x "$p" ] && is_supported_python "$p"; then
      PYTHON="$p"
      break
    fi
  done
fi

if [ -z "${PYTHON}" ]; then
  for cmd in python3.12 python3.11 python3.10 python3; do
    candidate="$(command_path "${cmd}" || true)"
    if [ -n "${candidate}" ]; then
      if ! is_pyenv_shim "${candidate}"; then
        if is_supported_python "${candidate}"; then
          PYTHON="${candidate}"
          break
        fi
      fi
    fi
  done
fi

if [ -z "${PYTHON}" ]; then
  candidate="$(command_path python3 || true)"
  if [ -n "${candidate}" ]; then
    if is_supported_python "${candidate}"; then
      PYTHON="${candidate}"
    fi
  fi
fi

if [ -z "${PYTHON}" ]; then
  if [ -n "${UNSUPPORTED_PYTHON_VERSION}" ]; then
    log_step "System Python ${UNSUPPORTED_PYTHON_VERSION} is unsupported. STEMwerk will use its managed Python runtime for Repair/Rebuild."
  fi
fi

if [ -n "${PYTHON}" ]; then
  case "${PYTHON}" in
    "${RUNTIME_BASE}/python"/*)
      MANAGED_PYTHON_PATH="${PYTHON}"
      ;;
    *)
      SYSTEM_PYTHON_USED="yes"
      SYSTEM_PYTHON_PATH="${PYTHON}"
      SYSTEM_PYTHON_VERSION="$(python_full_version "${PYTHON}" || true)"
      ;;
  esac
  log_step "Using Python: ${PYTHON}"
fi

if [ -z "${PYTHON}" ]; then
  if [ -n "${UNSUPPORTED_PYTHON_VERSION}" ]; then
    BACKEND_REASON="python_unsupported"
    if [ "${MANAGED_PYTHON_ERROR}" = "unsupported_platform" ]; then
      msg="STEMwerk managed Python is not available for this platform yet."
    elif [ "${MANAGED_PYTHON_ERROR}" = "sha256_mismatch" ]; then
      msg="Managed Python download failed verification and was not installed."
    elif [ "${MANAGED_PYTHON_ERROR}" = "download_failed" ] || [ "${MANAGED_PYTHON_ERROR}" = "download_tool_missing" ]; then
      msg="STEMwerk could not download its managed Python runtime. Check your internet connection or use a bundled/offline installer."
    else
      msg="STEMwerk could not install its managed Python runtime: ${MANAGED_PYTHON_ERROR:-managed_python_unavailable}."
    fi
    log_step "${msg}"
    printf "%s\n" "${msg}" >&2
    set_status "missing_python" "managed_python_unavailable"
    if [ "${MODE}" = "drumsep-runtime" ]; then
      write_drumsep_state "install_failed" "missing" "python_missing"
      exit 1
    fi
    if [ "${MODE}" = "drumsep-rocm-runtime" ]; then
      write_drumsep_rocm_state "install_failed" "missing" "python_missing"
      exit 1
    fi
    if [ "${MODE}" = "drumsep-cuda-runtime" ]; then
      write_drumsep_cuda_state "install_failed" "missing" "python_missing"
      exit 1
    fi
  else
    BACKEND_REASON="python_not_found"
    if [ "${MANAGED_PYTHON_ERROR}" = "unsupported_platform" ]; then
      msg="STEMwerk managed Python is not available for this platform yet."
    elif [ "${MANAGED_PYTHON_ERROR}" = "sha256_mismatch" ]; then
      msg="Managed Python download failed verification and was not installed."
    elif [ "${MANAGED_PYTHON_ERROR}" = "download_failed" ] || [ "${MANAGED_PYTHON_ERROR}" = "download_tool_missing" ]; then
      msg="STEMwerk could not download its managed Python runtime. Check your internet connection or use a bundled/offline installer."
    else
      msg="STEMwerk could not install its managed Python runtime: ${MANAGED_PYTHON_ERROR:-managed_python_unavailable}."
    fi
    log_step "${msg}"
    printf "%s\n" "${msg}" >&2
    set_status "missing_python" "managed_python_unavailable"
    if [ "${MODE}" = "drumsep-runtime" ]; then
      write_drumsep_state "install_failed" "missing" "python_missing"
      exit 1
    fi
    if [ "${MODE}" = "drumsep-rocm-runtime" ]; then
      write_drumsep_rocm_state "install_failed" "missing" "python_missing"
      exit 1
    fi
    if [ "${MODE}" = "drumsep-cuda-runtime" ]; then
      write_drumsep_cuda_state "install_failed" "missing" "python_missing"
      exit 1
    fi
  fi
else
  if ! configure_component_cuda_profile; then
    set_status "deps_failed" "cuda_profile_invalid"
    write_state
    exit 1
  fi
  if [ "${MODE}" = "drumsep-runtime" ]; then
    if install_drumsep_runtime; then
      STATUS="ok"
      STATUS_REASON=""
      write_drumsep_state "ok" "ok" "ok"
      log_stage "DrumSep runtime install finished"
      exit 0
    fi
    log "DrumSep runtime install failed"
    exit 1
  elif [ "${MODE}" = "drumsep-cuda-runtime" ]; then
    if install_drumsep_runtime cuda; then
      log_stage "DrumSep CUDA runtime install finished"
      exit 0
    fi
    log "DrumSep CUDA runtime install failed"
    exit 1
  elif [ "${MODE}" = "drumsep-rocm-runtime" ]; then
    if install_drumsep_rocm_runtime; then
      STATUS="ok"
      STATUS_REASON=""
      write_drumsep_rocm_state "ok" "ok" "ok"
      log_stage "DrumSep ROCm runtime install finished"
      exit 0
    fi
    log "DrumSep ROCm runtime install failed"
    exit 1
  fi
  log_stage "Creating venv"
  log_step "Creating STEMwerk virtual environment..."
  if [ -x "${RUNTIME_BASE}/.venv/bin/python" ] && venv_torch_requires_rebuild "${RUNTIME_BASE}/.venv/bin/python"; then
    if offline_policy_active; then
      log_step "offline_venv_rebuild_deferred: existing ${RUNTIME_BASE}/.venv kept; torch replacement is preflighted in place"
    else
      log_step "Removing existing virtual environment: ${RUNTIME_BASE}/.venv"
      rm -rf "${RUNTIME_BASE}/.venv"
    fi
  fi
  if [ ! -x "${RUNTIME_BASE}/.venv/bin/python" ]; then
    if ! create_venv_with_selected_python; then
      if ! try_managed_python_after_venv_failure; then
        if [ "${VENV_CREATE_REASON}" = "venv_create_failed_missing_ensurepip" ]; then
          msg="Could not create Python virtual environment because Python venv/ensurepip is missing. STEMwerk could not use or install a managed Python runtime. Install python3.12-venv or use the STEMwerk Linux/macOS package with managed runtime, then run Repair/Rebuild."
          log_step "${msg}"
          printf "%s\n" "${msg}" >&2
        fi
        set_status "venv_failed" "${VENV_CREATE_REASON:-venv_create_failed}"
      fi
    fi
  fi
  if [ "${STATUS}" != "ok" ]; then
    log_step "Stopping setup after venv creation failure; dependency installation will not run."
  elif [ -x "${RUNTIME_BASE}/.venv/bin/python" ]; then
    if ! "${RUNTIME_BASE}/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
      if [ -z "${VENV_CREATE_REASON}" ]; then
        VENV_CREATE_REASON="venv_create_failed_missing_ensurepip"
      fi
      msg="Could not create Python virtual environment because Python venv/ensurepip is missing. STEMwerk could not use or install a managed Python runtime. Install python3.12-venv or use the STEMwerk Linux/macOS package with managed runtime, then run Repair/Rebuild."
      log_step "${msg}"
      printf "%s\n" "${msg}" >&2
      rm -rf "${RUNTIME_BASE}/.venv"
      set_status "venv_failed" "${VENV_CREATE_REASON}"
    fi
  fi
  if [ "${STATUS}" = "ok" ] && [ -x "${RUNTIME_BASE}/.venv/bin/python" ]; then
    set_progress "3" "${STEP_TOTAL}" "Installing STEMwerk runtime"
    VENV_PY="${RUNTIME_BASE}/.venv/bin/python"
    clear_stale_python_backend_reason
    log_step "Upgrading pip/setuptools/wheel"
    pip_install_with_scope main "${VENV_PY}" --upgrade pip setuptools wheel >> "${LOG_FILE}" 2>&1 || {
      _tooling_rc=$?
      set_status "pip_failed" "pip_upgrade_failed"
      if [ "${_tooling_rc}" -eq 3 ]; then
        exit 1
      fi
    }
    log_step "Selected profile=${PROFILE} backend=${BACKEND}"
    log_step "Installing pinned STEMwerk backend packages..."

    if [ "${BACKEND}" = "cpu" ]; then
      log_stage "Installing CPU torch"
      prepare_main_torch_wheelcache "cpu"
      install_linux_torch_stack "cpu" || {
        _torch_rc=$?
        set_status "deps_failed" "torch_cpu_install_failed"
        [ "${_torch_rc}" -ne 3 ] || exit 1
      }
      log_nvidia_packages "CPU torch install"
      PACKAGE="audio-separator==0.23.0"
      CORE_EXTRA=""
    elif [ "${BACKEND}" = "cuda" ]; then
      log_stage "Installing CUDA torch"
      prepare_main_torch_wheelcache "cuda" "${SELECTED_TORCH_INDEX}"
      install_linux_torch_stack "cuda" || {
        # F1: without the pinned CUDA torch stack nothing downstream may be
        # resolved; a later step would otherwise pull an unpinned torch.
        set_status "deps_failed" "torch_cuda_install_failed"
        exit 1
      }
      # NV-02A: the pinned local-version wheels must remain visible to the
      # downstream download resolver, including dependency repair. PyPI stays
      # the general index; only the selected backend bucket is added as links.
      # The same holds for the CPU and ROCm stacks: without their bucket the
      # resolver takes the CUDA build of torch from PyPI.
      log_nvidia_packages "CUDA torch install"
      if [ -n "${CUDA_PROFILE_NAME}" ]; then
        # Not one of our own test cards: the GPU has to calculate the same as the CPU.
        _gpu_check="$(check_gpu_math "${VENV_PY}" cuda)"
        log_step "GPU check: ${_gpu_check:-no answer}"
        if [ "${_gpu_check}" != "ok" ]; then
          set_status "deps_failed" "gpu_check_failed"
          write_state
          exit 1
        fi
      fi
    fi

if [ "${BACKEND}" = "rocm" ]; then
      log_stage "Installing ROCm torch"
      rocm_ok=0
      rocm_fail_reason="rocm_wheel_not_found"
      rocm_platform_supported=0
      BACKEND_NOTE=""
      OS_ID=""
      OS_VERSION=""
      if [ -r "/etc/os-release" ]; then
        . /etc/os-release
        OS_ID="${ID:-}"
        OS_VERSION="${VERSION_ID:-}"
      fi
      case "${OS_ID}" in
        ubuntu)
          case "${OS_VERSION}" in
            22.04*|24.04*) rocm_platform_supported=1 ;;
          esac
          ;;
        rhel)
          OS_MAJOR="${OS_VERSION%%.*}"
          if [ -n "${OS_MAJOR}" ] && [ "${OS_MAJOR}" -ge 9 ]; then
            rocm_platform_supported=1
          fi
          ;;
        sles|sles_sap)
          OS_MAJOR="${OS_VERSION%%.*}"
          if [ -n "${OS_MAJOR}" ] && [ "${OS_MAJOR}" -ge 15 ]; then
            rocm_platform_supported=1
          fi
          ;;
      esac
      log_step "ROCm platform check: id=${OS_ID} version=${OS_VERSION} supported=${rocm_platform_supported}"
      if [ "${rocm_platform_supported}" -ne 1 ]; then
        BACKEND_NOTE="non_official_rocm_distro"
      fi
      ROCM_VER=""
      if [ -f "/opt/rocm/.info/version" ]; then
        ROCM_VER="$(tr -d ' \n' </opt/rocm/.info/version)"
      elif [ -f "/opt/rocm/.info/rocm_version" ]; then
        ROCM_VER="$(tr -d ' \n' </opt/rocm/.info/rocm_version)"
      fi
      ROCM_MM=""
      if [ -n "${ROCM_VER}" ]; then
        ROCM_MM="$(printf "%s" "${ROCM_VER}" | awk -F. '{print $1"."$2}')"
      fi

      IDX_LIST=""
      if [ -n "${ROCM_MM}" ]; then
        IDX_LIST="https://download.pytorch.org/whl/rocm${ROCM_MM}"
      fi
      if [ "${ROCM_GFX1201}" -eq 1 ]; then
        log_step "Detected gfx1201/RX 9070; trying experimental ROCm 7.x torch indexes first"
        TORCH_RUNTIME_POLICY="rocm_gfx1201_allow_2_10_rocm7"
        ACTIVE_TORCH_VERSION="${ROCM7_GFX1201_TORCH_VERSION}"
        ACTIVE_TORCHVISION_VERSION="${ROCM7_GFX1201_TORCHVISION_VERSION}"
        ACTIVE_TORCHAUDIO_VERSION="${ROCM7_GFX1201_TORCHAUDIO_VERSION}"
        IDX_LIST="https://download.pytorch.org/whl/rocm7.0 https://download.pytorch.org/whl/rocm7.1 https://download.pytorch.org/whl/rocm7.2"
        case "${ROCM_MM}" in
          7.*)
            IDX_LIST="${IDX_LIST} https://download.pytorch.org/whl/rocm${ROCM_MM}"
            ;;
        esac
      else
        TORCH_RUNTIME_POLICY="service_line_default_torch_lt_2_6"
        ACTIVE_TORCH_VERSION="${PINNED_TORCH_VERSION}"
        ACTIVE_TORCHVISION_VERSION="${PINNED_TORCHVISION_VERSION}"
        ACTIVE_TORCHAUDIO_VERSION="${PINNED_TORCHAUDIO_VERSION}"
      fi
      if [ "${ROCM_GFX1201}" -eq 1 ]; then
        IDX_LIST="${IDX_LIST}"
      else
        IDX_LIST="${IDX_LIST} https://download.pytorch.org/whl/rocm6.1 https://download.pytorch.org/whl/rocm6.0 https://download.pytorch.org/whl/rocm5.7 https://download.pytorch.org/whl/rocm5.6"
      fi

      if [ "${COMPONENT_BACKEND}" = "rocm" ] && [ "${ROCM_RUNTIME}" = "legacy" ]; then
        # The only ROCm builds of the pinned torch; the one that matches the system goes first.
        IDX_LIST="https://download.pytorch.org/whl/rocm6.1 https://download.pytorch.org/whl/rocm6.2"
        if [ "${ROCM_MM}" = "6.2" ]; then
          IDX_LIST="https://download.pytorch.org/whl/rocm6.2 https://download.pytorch.org/whl/rocm6.1"
        fi
      elif [ "${COMPONENT_BACKEND}" = "rocm" ]; then
        IDX_LIST="https://download.pytorch.org/whl/rocm7.0"
      fi

      for idx in ${IDX_LIST}
      do
        log_step "Trying ROCm torch index: ${idx} (no extra index; CUDA deps blocked)"
        prepare_main_torch_wheelcache "rocm" "${idx}"
        _torch_rc=0
        install_linux_torch_stack "rocm" "${idx}" || _torch_rc=$?
        if [ "${_torch_rc}" -eq 3 ]; then
          set_status "deps_failed" "wheelcache_bundle_integrity"
          exit 1
        fi
        if [ "${_torch_rc}" -ne 0 ]; then
          STEMWERK_ACTIVE_MAIN_TORCH_CACHE=""
          log_step "ROCm torch pip install failed for ${idx}"
          rocm_fail_reason="rocm_wheel_not_found"
          continue
        fi
        log_nvidia_packages "ROCm torch install"

        probe_line="$("${VENV_PY}" - <<'PY' 2>&1
import torch
ver = getattr(torch, "__version__", "")
hip = getattr(getattr(torch, "version", None), "hip", None)
cuda_avail = bool(torch.cuda.is_available())
cuda_count = int(torch.cuda.device_count()) if cuda_avail else 0
names = []
if cuda_avail:
    for i in range(torch.cuda.device_count()):
        try:
            names.append(torch.cuda.get_device_name(i))
        except Exception:
            names.append("unknown")
props = []
if cuda_avail:
    for i in range(torch.cuda.device_count()):
        try:
            p = torch.cuda.get_device_properties(i)
            props.append({
                "name": p.name,
                "total_memory": getattr(p, "total_memory", None),
                "multi_processor_count": getattr(p, "multi_processor_count", None),
                "major": getattr(p, "major", None),
                "minor": getattr(p, "minor", None),
                "gcn_arch": getattr(p, "gcnArchName", None),
                "pci_bus_id": getattr(p, "pciBusID", None),
            })
        except Exception:
            props.append("unknown")
print(f"ROCM_DEVICE_NAMES={'|'.join(names)}")
print(f"ROCM_DEVICE_PROPS={props}")
print(f"ROCM_PROBE_RESULT={ver}|{hip}|{int(cuda_avail)}|{cuda_count}")
PY
)"
        log_step "ROCm probe output: ${probe_line}"

        probe_result="$(printf "%s\n" "$probe_line" | sed -n 's/^ROCM_PROBE_RESULT=//p' | tail -n 1)"
        device_names="$(printf "%s\n" "$probe_line" | sed -n 's/^ROCM_DEVICE_NAMES=//p' | tail -n 1)"
        device_props="$(printf "%s\n" "$probe_line" | sed -n 's/^ROCM_DEVICE_PROPS=//p' | tail -n 1)"
        if [ -n "${device_names}" ]; then
          log_step "ROCm device names: ${device_names}"
          ROCM_DETECTED_DEVICES="${device_names}"
        else
          log_step "ROCm device names: (none)"
          ROCM_DETECTED_DEVICES=""
        fi
        if [ -n "${device_props}" ]; then
          log_step "ROCm device props: ${device_props}"
        fi
        if [ -z "${probe_result}" ]; then
          rocm_fail_reason="rocm_probe_failed"
          continue
        fi

        IFS='|' read -r ver hip cuda_avail cuda_count <<EOF
${probe_result}
EOF
        log_step "ROCm torch version: ${ver}"
        log_step "ROCm torch hip: ${hip}"
        log_step "ROCm torch cuda_available: ${cuda_avail}"
        log_step "ROCm torch cuda_count: ${cuda_count}"

        if printf "%s" "${ver}" | grep -q "+cpu"; then
          log_step "ROCm torch is CPU build (${ver})"
          rocm_fail_reason="rocm_torch_cpu_fallback"
          continue
        fi
        if [ "${hip}" = "None" ] || [ -z "${hip}" ]; then
          log_step "ROCm torch hip missing"
          rocm_fail_reason="rocm_torch_cpu_fallback"
          continue
        fi
        if [ "${cuda_avail}" != "1" ] || [ -z "${cuda_count}" ] || [ "${cuda_count}" = "0" ]; then
          log_step "ROCm torch runtime reports no devices: cuda_available=${cuda_avail} cuda_count=${cuda_count}"
          rocm_fail_reason="rocm_runtime_no_device"
          # ROCm build installed but runtime sees no device; stop trying older indexes.
          break
        fi
        if [ -n "${ROCM_RUNTIME}" ]; then
          # Not one of our own test cards: the GPU has to calculate the same as the CPU.
          _gpu_check="$(check_gpu_math "${VENV_PY}" rocm)"
          log_step "GPU check: ${_gpu_check:-no answer}"
          if [ "${_gpu_check}" != "ok" ]; then
            rocm_fail_reason="gpu_check_failed"
            break
          fi
          ROCM_SELECTED_DEVICE="${ROCM_RUNTIME}"
        elif [ "${ROCM_GFX1201}" -eq 1 ]; then
          if printf "%s %s\n" "${device_names}" "${device_props}" | grep -Eiq "rx 9070|gfx1201"; then
            ROCM_SELECTED_DEVICE="rx9070_gfx1201"
          else
            log_step "ROCm runtime probe missing RX 9070/gfx1201 device on gfx1201 machine; rejecting index ${idx}"
            rocm_fail_reason="rocm_gfx1201_device_not_selected"
            continue
          fi
        fi

        rocm_ok=1
        SELECTED_TORCH_INDEX="${idx}"
        SELECTED_TORCH_STACK="torch==${ACTIVE_TORCH_VERSION}+$(basename "${idx}") torchvision==${ACTIVE_TORCHVISION_VERSION}+$(basename "${idx}") torchaudio==${ACTIVE_TORCHAUDIO_VERSION}+$(basename "${idx}")"
        break
      done

      if [ "${rocm_ok}" -ne 1 ]; then
        if [ "${ROCM_GFX1201}" -eq 1 ] && [ "${rocm_fail_reason}" = "rocm_wheel_not_found" ]; then
          rocm_fail_reason="rocm7_stack_unavailable_for_gfx1201"
        fi
        ROCM_FALLBACK_REASON="${rocm_fail_reason}"
        if [ "${COMPONENT_BACKEND}" = "rocm" ]; then
          set_status "deps_failed" "${rocm_fail_reason}"
          write_state
          exit 1
        fi
        log_step "ROCm torch install/probe failed; falling back to CPU (reason=${rocm_fail_reason})"
        ACTIVE_TORCH_VERSION="${PINNED_TORCH_VERSION}"
        ACTIVE_TORCHVISION_VERSION="${PINNED_TORCHVISION_VERSION}"
        ACTIVE_TORCHAUDIO_VERSION="${PINNED_TORCHAUDIO_VERSION}"
        prepare_main_torch_wheelcache "cpu"
        install_linux_torch_stack "cpu" || {
          _torch_rc=$?
          [ "${_torch_rc}" -ne 3 ] || exit 1
        }
        TORCH_RUNTIME_POLICY="service_line_default_torch_lt_2_6"
        PROFILE="linux-cpu"
        BACKEND="cpu"
        BACKEND_REASON="${rocm_fail_reason}"
        PACKAGE="audio-separator==0.23.0"
        CORE_EXTRA=""
      fi
    fi

    TORCH_VER="$("${VENV_PY}" - <<'PY' 2>/dev/null
import torch
print(getattr(torch, "__version__", ""))
PY
)"
    if [ -n "${TORCH_VER}" ]; then
      CONSTRAINTS_FILE="${RUNTIME_BASE}/state/pip_constraints.txt"
      mkdir -p "${RUNTIME_BASE}/state"
      log_step "Pinned torch version for downstream installs: ${TORCH_VER}"
      {
        echo "numpy==${PINNED_NUMPY_VERSION}"
        if [ "${COMPONENT_BACKEND}" = "cuda" ]; then
          "${PYTHON}" -I -B - "${SCRIPT_DIR}/_internal/stemwerk_components.json" <<'PYCUDAPINS'
import json, sys
profile = json.load(open(sys.argv[1]))["cuda_profile"]
for name in ("scipy", "soundfile", "ml-collections", "onnx", "onnxruntime", "onnx2torch"):
    print(name + "==" + profile[name])
PYCUDAPINS
        fi
        if [ -n "${COMPONENT_BACKEND}" ]; then
          echo "onnx2torch==1.5.15"
          if [ "${COMPONENT_BACKEND}" = "rocm" ] || [ "${COMPONENT_BACKEND}" = "cuda" ]; then
            echo "onnx==1.22.0"
            echo "onnxruntime==1.29.0"
          fi
        fi
        echo "llvmlite==${PINNED_LLVM_VERSION}"
        echo "numba==${PINNED_NUMBA_VERSION}"
        echo "librosa==0.11.0"
        "${VENV_PY}" - <<'PY' 2>/dev/null
import importlib
for name in ("torch","torchvision","torchaudio"):
    try:
        m = importlib.import_module(name)
        # Keep the local version (+rocm7.0, +cpu, +cu128): the wheel cache
        # compares pins exactly and would reject the installed build without it.
        ver = str(getattr(m, "__version__", ""))
        if ver:
            print(f"{name}=={ver}")
    except Exception:
        pass
PY
      } > "${CONSTRAINTS_FILE}"
      log_step "CUDA/NVIDIA package overrides blocked via constraints"
    else
      # F1: without an importable pinned torch there is nothing to constrain
      # the downstream resolution to; audio-separator and the core would pull
      # an unpinned torch and CUDA runtime. Stop instead.
      log_step "torch_missing_before_downstream: no pinned torch stack in the runtime; downstream installs refused"
      set_status "deps_failed" "torch_missing_before_downstream"
      exit 1
    fi

    enforce_runtime_python_pins || set_status "deps_failed" "runtime_python_pins_failed"

    log_stage "Installing STEMwerk-core"
    core_install_rc=0
    resolve_core_target || true
    if [ -n "${CORE_TARGET:-}" ]; then
      INSTALL_TARGET="${CORE_TARGET}"
      if [ "${CORE_SUPPORTS_EXTRAS:-0}" -eq 1 ] && [ -n "${CORE_EXTRA}" ]; then
        INSTALL_TARGET="${CORE_TARGET}${CORE_EXTRA}"
      fi
      log_step "Installing stemwerk-core from ${CORE_TARGET_DESC}: ${INSTALL_TARGET}"
      if [ -n "${CONSTRAINTS_FILE}" ]; then
        log_step "Installing stemwerk-core with constraints (torch pinned)"
        pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${INSTALL_TARGET}" >> "${LOG_FILE}" 2>&1 || core_install_rc=$?
      else
        pip_install_with_scope main "${VENV_PY}" "${INSTALL_TARGET}" >> "${LOG_FILE}" 2>&1 || core_install_rc=$?
      fi
    else
      log_step "stemwerk-core source bundle is missing or incomplete"
      log_step "Expected bundle directory: ${CORE_BUNDLE_DIR:-${BUNDLED_CORE_DIR}}"
      log_step "Required files: pyproject.toml, src/stemwerk_core/__init__.py, src/stemwerk_core/separator.py"
      log_step "Recovery: run STEMwerk-SETUP.lua again after fixing or reinstalling STEMwerk."
      set_status "deps_failed" "stemwerk_core_bundle_incomplete"
      write_state
      exit 1
    fi

    if [ "${core_install_rc}" -ne 0 ] && [ -n "${CORE_EXTRA}" ] && [ "${CORE_SUPPORTS_EXTRAS:-0}" -eq 1 ] && [ -n "${CORE_TARGET:-}" ]; then
      if [ "${COMPONENT_BACKEND}" = "rocm" ]; then
        set_status "deps_failed" "rocm_core_install_failed"
        write_state
        exit 1
      fi
      log_step "GPU/ROCm core install failed; falling back to CPU packages"
      CORE_EXTRA=""
      PROFILE="linux-cpu"
      BACKEND="cpu"
      BACKEND_REASON="backend_install_failed"
      if [ -n "${CONSTRAINTS_FILE}" ]; then
        log_step "Installing stemwerk-core with constraints (torch pinned)"
        pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${CORE_TARGET}" >> "${LOG_FILE}" 2>&1 || core_install_rc=$?
      else
        pip_install_with_scope main "${VENV_PY}" "${CORE_TARGET}" >> "${LOG_FILE}" 2>&1 || core_install_rc=$?
      fi
    fi
    if [ "${core_install_rc}" -ne 0 ]; then
      set_status "deps_failed" "stemwerk_core_install_failed"
    fi

    log_stage "Checking/installing audio_separator"
    audio_install_rc=0
    audio_repair_rc=0
    audio_import_rc=0
    audio_repair_attempted=0
    audio_deterministic_failure=0
    managed_diffq_required=0
    managed_diffq_ready=0
    audio_install_log="${RUNTIME_BASE}/logs/audio_separator_install.log"
    : > "${audio_install_log}" || true
    if is_managed_python_312_linux_x86_64; then
      managed_diffq_required=1
      if install_managed_diffq_wheel; then
        managed_diffq_ready=1
      else
        audio_install_rc=1
      fi
    fi
    "${VENV_PY}" -c "import audio_separator" >/dev/null 2>&1 || audio_import_rc=$?
    if [ "${audio_import_rc}" -ne 0 ] && [ "${audio_install_rc}" -eq 0 ]; then
      if [ -n "${CONSTRAINTS_FILE}" ]; then
        log_step "Installing audio-separator 0.23.0 with constraints (torch pinned)"
        if [ "${managed_diffq_required}" -eq 1 ] && [ "${managed_diffq_ready}" -eq 1 ]; then
          pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" --only-binary=diffq "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_install_rc=$?
        else
          pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_install_rc=$?
        fi
      else
        if [ "${managed_diffq_required}" -eq 1 ] && [ "${managed_diffq_ready}" -eq 1 ]; then
          pip_install_with_scope main "${VENV_PY}" --only-binary=diffq "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_install_rc=$?
        else
          pip_install_with_scope main "${VENV_PY}" "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_install_rc=$?
        fi
      fi
      cat "${audio_install_log}" >> "${LOG_FILE}" 2>/dev/null || true
    fi
    if [ "${audio_install_rc}" -ne 0 ] && audio_dependency_failure_is_deterministic "${audio_install_log}"; then
      audio_deterministic_failure=1
      log_step "audio_dependency_retry_skipped=deterministic_resolver_failure"
    fi
    if [ "${audio_deterministic_failure}" -eq 0 ] && [ "${audio_install_rc}" -ne 0 ] && [ "${PACKAGE}" != "audio-separator==0.23.0" ]; then
      if detect_build_tools_missing_log "${audio_install_log}"; then
        mark_build_tools_missing
      fi
      if [ "${COMPONENT_BACKEND}" = "rocm" ]; then
        set_status "deps_failed" "rocm_audio_install_failed"
        write_state
        exit 1
      fi
      log_step "GPU audio-separator install failed; falling back to CPU package"
      PACKAGE="audio-separator==0.23.0"
      PROFILE="linux-cpu"
      BACKEND="cpu"
      BACKEND_REASON="${BACKEND_REASON:-backend_install_failed}"
      audio_install_rc=0
      : > "${audio_install_log}" || true
      if [ -n "${CONSTRAINTS_FILE}" ]; then
        pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_install_rc=$?
      else
        pip_install_with_scope main "${VENV_PY}" "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_install_rc=$?
      fi
      cat "${audio_install_log}" >> "${LOG_FILE}" 2>/dev/null || true
    fi
    if [ "${audio_deterministic_failure}" -eq 0 ] && [ "${audio_install_rc}" -ne 0 ] && [ "${managed_diffq_required}" -eq 0 ]; then
      if detect_build_tools_missing_log "${audio_install_log}"; then
        mark_build_tools_missing
      fi
      log_step "audio-separator dependency install failed; retrying package install without dependency resolution"
      audio_install_rc=0
      pip_install_with_scope main "${VENV_PY}" --no-deps "${PACKAGE}" >> "${LOG_FILE}" 2>&1 || audio_install_rc=$?
    elif [ "${audio_install_rc}" -ne 0 ]; then
      log_step "Managed wheel path required for Linux managed Python 3.12; skipping no-deps fallback"
    fi
    if [ "${audio_install_rc}" -eq 0 ]; then
      verify_audio_separator_runtime_deps || audio_install_rc=1
    fi
    if [ "${audio_install_rc}" -ne 0 ] && [ "${audio_deterministic_failure}" -eq 0 ]; then
      log_step "audio-separator runtime dependencies incomplete; attempting full dependency repair install"
      audio_repair_attempted=1
      PACKAGE="audio-separator==0.23.0"
      audio_repair_rc=0
      : > "${audio_install_log}" || true
      if [ "${managed_diffq_required}" -eq 1 ]; then
        if install_managed_diffq_wheel; then
          managed_diffq_ready=1
        else
          audio_repair_rc=1
        fi
      fi
      if [ "${audio_repair_rc}" -ne 0 ] && [ "${managed_diffq_required}" -eq 1 ]; then
        log_step "Managed wheel path required for Linux managed Python 3.12; full dependency repair cannot continue without diffq wheel"
      fi
      if [ "${audio_repair_rc}" -eq 0 ]; then
        if [ -n "${CONSTRAINTS_FILE}" ]; then
          if [ "${managed_diffq_required}" -eq 1 ] && [ "${managed_diffq_ready}" -eq 1 ]; then
            pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" --only-binary=diffq "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_repair_rc=$?
          else
            pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_repair_rc=$?
          fi
        else
          if [ "${managed_diffq_required}" -eq 1 ] && [ "${managed_diffq_ready}" -eq 1 ]; then
            pip_install_with_scope main "${VENV_PY}" --only-binary=diffq "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_repair_rc=$?
          else
            pip_install_with_scope main "${VENV_PY}" "${PACKAGE}" >> "${audio_install_log}" 2>&1 || audio_repair_rc=$?
          fi
        fi
      fi
      cat "${audio_install_log}" >> "${LOG_FILE}" 2>/dev/null || true
      if [ "${audio_repair_rc}" -eq 0 ]; then
        verify_audio_separator_runtime_deps || audio_repair_rc=1
      fi
      if [ "${audio_repair_rc}" -ne 0 ] && ! audio_dependency_failure_is_deterministic "${audio_install_log}"; then
        _targeted_repair_plan="$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${VENV_PY}" -I -B - <<'PY' 2>/dev/null || true
import os
import sys

sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import (
    evaluate_main_runtime_dependencies,
    repair_targets_for_main_dependencies,
)

plan = repair_targets_for_main_dependencies(
    evaluate_main_runtime_dependencies(scope="audio_separator")
)
for pkg in plan["force_reinstall_no_deps"]:
    print("reinstall|" + pkg)
for pkg in plan["install_packages"]:
    print("install|" + pkg)
PY
)"
        if [ -n "${_targeted_repair_plan}" ]; then
          log_step "Attempting targeted non-torch package repair for broken imports or metadata"
          : > "${audio_install_log}" || true
          _target_rc=0
          while IFS='|' read -r _repair_kind _repair_pkg; do
            [ -n "${_repair_pkg}" ] || continue
            if [ "${managed_diffq_required}" -eq 1 ] && [ "${_repair_pkg}" = "diffq" ]; then
              if ! install_managed_diffq_wheel; then
                _target_rc=1
              fi
              continue
            fi
            if [ "${_repair_kind}" = "reinstall" ]; then
              if [ -n "${CONSTRAINTS_FILE}" ]; then
                pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" --force-reinstall --no-deps "${_repair_pkg}" >> "${audio_install_log}" 2>&1 || _target_rc=1
              else
                pip_install_with_scope main "${VENV_PY}" --force-reinstall --no-deps "${_repair_pkg}" >> "${audio_install_log}" 2>&1 || _target_rc=1
              fi
            else
              if [ -n "${CONSTRAINTS_FILE}" ]; then
                pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${_repair_pkg}" >> "${audio_install_log}" 2>&1 || _target_rc=1
              else
                pip_install_with_scope main "${VENV_PY}" "${_repair_pkg}" >> "${audio_install_log}" 2>&1 || _target_rc=1
              fi
            fi
          done <<EOF
${_targeted_repair_plan}
EOF
          cat "${audio_install_log}" >> "${LOG_FILE}" 2>/dev/null || true
          if [ "${_target_rc}" -eq 0 ]; then
            audio_repair_rc=0
            verify_audio_separator_runtime_deps || audio_repair_rc=1
          fi
        fi
      fi
      audio_install_rc="${audio_repair_rc}"
    fi
    if [ "${audio_install_rc}" -ne 0 ]; then
      if [ "${audio_repair_attempted}" -eq 1 ] && detect_build_tools_missing_log "${audio_install_log}"; then
        mark_build_tools_missing
      fi
      BACKEND_REASON="${BACKEND_REASON:-audio_separator_install_failed}"
      set_status "deps_failed" "audio_separator_install_failed"
    fi
    if [ "${audio_install_rc}" -eq 0 ] && [ "${STATUS}" = "ok" ]; then
      if verify_current_torch_stack "${VENV_PY}" "${BACKEND}" "before_reapply"; then
        if [ "${TORCH_STACK_INSTALLED_THIS_RUN}" = "1" ]; then
          TORCH_PIN_REAPPLY_REASON="already_installed_this_run"
          log_step "torch_pin_reapply_skipped=already_installed_this_run"
        else
          TORCH_PIN_REAPPLY_REASON="current_stack_already_matches_requested_pin"
          log_step "torch_pin_reapply_skipped=current_stack_already_matches_requested_pin"
        fi
      else
        TORCH_PIN_REAPPLY_REASON="current_stack_verify_failed"
        log_step "torch_pin_reapply_reason=${TORCH_PIN_REAPPLY_REASON}"
        log_stage "Re-applying pinned torch stack"
        case "${BACKEND}" in
          rocm)
            if [ -n "${SELECTED_TORCH_INDEX}" ]; then
              install_linux_torch_stack "rocm" "${SELECTED_TORCH_INDEX}" || set_status "deps_failed" "torch_pin_repair_failed"
            else
              install_linux_torch_stack "cpu" || set_status "deps_failed" "torch_pin_repair_failed"
            fi
            ;;
          cuda)
            install_linux_torch_stack "cuda" || set_status "deps_failed" "torch_pin_repair_failed"
            ;;
          *)
            install_linux_torch_stack "cpu" || set_status "deps_failed" "torch_pin_repair_failed"
            ;;
        esac
      fi
      if ! assert_pinned_torch_stack "${VENV_PY}"; then
        set_status "deps_failed" "torch_pin_assert_failed"
      fi
      enforce_runtime_python_pins || set_status "deps_failed" "runtime_python_pins_failed"

      log_stage "Checking/installing ONNX Runtime"
      onnx_install_rc=0
      if ! STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" "${VENV_PY}" -I -B - <<'PY' >/dev/null 2>&1
import os
import sys

import onnxruntime  # noqa: F401
sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import evaluate_distribution_consistency

if not evaluate_distribution_consistency(required_roots=("onnxruntime",))["ok"]:
    raise SystemExit(1)
PY
      then
        log_step "Installing ${ONNX_PACKAGE}"
        if [ -n "${CONSTRAINTS_FILE}" ]; then
          pip_install_with_scope main "${VENV_PY}" -c "${CONSTRAINTS_FILE}" "${ONNX_PACKAGE}" >> "${LOG_FILE}" 2>&1 || onnx_install_rc=$?
        else
          pip_install_with_scope main "${VENV_PY}" "${ONNX_PACKAGE}" >> "${LOG_FILE}" 2>&1 || onnx_install_rc=$?
        fi
      fi
      if [ "${onnx_install_rc}" -ne 0 ]; then
        set_status "deps_failed" "onnxruntime_install_failed"
      fi
    else
      log_step "Skipping torch pin repair and ONNX install after audio-separator dependency failure"
    fi
  fi
fi

set_progress "4" "${STEP_TOTAL}" "Checking FFmpeg"
log_stage "Checking/installing FFmpeg"
for p in \
  "${RUNTIME_BASE}/bin/ffmpeg" \
  "${RUNTIME_BASE}/ffmpeg/bin/ffmpeg" \
  "/usr/local/bin/ffmpeg" \
  "/usr/bin/ffmpeg" \
  "/snap/bin/ffmpeg"
do
  if [ -x "$p" ]; then
    FFMPEG="$p"
    break
  fi
done

if [ -z "${FFMPEG}" ]; then
  managed_ffmpeg=""
  if install_managed_ffmpeg; then
    managed_ffmpeg="$(resolve_managed_ffmpeg_from_venv || true)"
  fi
  if [ -n "${managed_ffmpeg}" ] && [ -x "${managed_ffmpeg}" ]; then
    FFMPEG="${managed_ffmpeg}"
    log_step "Using managed FFmpeg from Python runtime: ${FFMPEG}"
  else
    set_status "missing_ffmpeg" "ffmpeg_not_found"
  fi
elif ! "${FFMPEG}" -version >/dev/null 2>&1; then
  set_status "ffmpeg_unusable" "ffmpeg_version_check_failed"
fi

if [ -z "${FFMPEG}" ] || ! "${FFMPEG}" -version >/dev/null 2>&1; then
  FINAL_OK=0
fi

set_progress "5" "${STEP_TOTAL}" "Preparing Drum Kit runtime"
RUNTIME_STRICT_OK=1

if [ -n "${PYTHON}" ] && [ -n "${VENV_PY}" ]; then
  log_step "Final verification"
  if ! verify_audio_separator_runtime_deps; then
    set_status "deps_failed" "audio_separator_install_failed"
  fi
  RUNTIME_VERIFY_PROBE=$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" STEMWERK_BACKEND="${BACKEND}" "${VENV_PY}" -I -B - <<'PY'
import os
import sys

backend = os.environ.get("STEMWERK_BACKEND", "cpu")
errors = []
sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
from stemwerk_component_setup import (
    cuda_runtime_available,
    cuda_stack_available,
    rocm7_stack_available,
    evaluate_main_runtime_dependencies,
)
try:
    import numpy as np
    if int(str(getattr(np, "__version__", "0")).split(".", 1)[0]) >= 2:
        errors.append("numpy_major_gte_2")
except Exception as exc:
    errors.append("numpy_import_failed:" + str(exc))
dep_report = evaluate_main_runtime_dependencies(
    profile="cuda" if backend == "cuda" else None,
    scope="main",
)
if not dep_report["ok"]:
    for mod_name in dep_report.get("missing_imports", ()):
        errors.append("audio_separator_dep_import_failed:" + mod_name)
    for err in dep_report.get("errors", ()):
        if not err.startswith("import_failed:"):
            errors.append("dependency_consistency_failed:" + err)
try:
    import torch
    ver = str(getattr(torch, "__version__", "0.0.0")).split("+", 1)[0]
    try:
        major, minor = [int(x) for x in ver.split(".")[:2]]
    except Exception:
        major, minor = 999, 999
    hip = getattr(getattr(torch, "version", None), "hip", None)
    cuda_available = bool(torch.cuda.is_available())
    cuda_count = int(torch.cuda.device_count()) if cuda_available else 0
    names = []
    if cuda_available:
        for i in range(cuda_count):
            try:
                names.append(str(torch.cuda.get_device_name(i)))
            except Exception:
                pass
    dev_text = "|".join(names).lower()
    allow_rocm7_gfx1201 = (
        backend == "rocm"
        and (major, minor) == (2, 10)
        and hip is not None
        and cuda_available
        and cuda_count > 0
        and ("rx 9070" in dev_text or "gfx1201" in dev_text)
    )
    allow_rocm7_gfx1201 = allow_rocm7_gfx1201 or (backend == "rocm" and rocm7_stack_available())
    allow_cuda = False
    if backend == "cuda":
        allow_cuda = cuda_stack_available(require_device=False)
        if allow_cuda and not cuda_runtime_available(require_device=False):
            errors.append("cuda_component_dependencies_incomplete")
        if allow_cuda and not cuda_stack_available():
            errors.append("cuda_runtime_device_unverified")
    if (major > 2 or (major == 2 and minor >= 6)) and not (allow_rocm7_gfx1201 or allow_cuda):
        errors.append("torch_too_new_for_demucs:" + ver)
    if backend == "rocm":
        if not (hip is not None and cuda_available and cuda_count > 0):
            errors.append("rocm_runtime_probe_failed")
    elif backend == "cuda":
        if not (torch.cuda.is_available() and int(torch.cuda.device_count()) > 0):
            errors.append("cuda_runtime_probe_failed")
except Exception as exc:
    errors.append("torch_import_failed:" + str(exc))
try:
    import torchaudio  # noqa: F401
except Exception as exc:
    errors.append("torchaudio_missing_for_demucs:" + str(exc))
if errors:
    print(";".join(errors))
    sys.exit(1)
print("ok")
PY
)
  if [ $? -ne 0 ]; then
    log_step "Final runtime probe failed: ${RUNTIME_VERIFY_PROBE}"
    RUNTIME_VERIFY_DETAIL="${RUNTIME_VERIFY_PROBE}"
    set_status "deps_failed" "runtime_verify_failed"
    RUNTIME_STRICT_OK=0
  else
    RUNTIME_VERIFY_DETAIL="ok"
  fi
  if ! "${VENV_PY}" -m pip show audio-separator >/dev/null 2>&1; then
    set_status "audio_separator_check_failed" "audio_separator_missing_after_setup"
  fi
  if ! "${VENV_PY}" -c "import audio_separator" >/dev/null 2>&1; then
    set_status "audio_separator_check_failed" "audio_separator_import_failed"
  fi
  if ! "${VENV_PY}" -c "import onnxruntime" >/dev/null 2>&1; then
    set_status "onnxruntime_check_failed" "onnxruntime_missing_after_setup"
  fi
  if ! "${VENV_PY}" -c "import stemwerk_core" >/dev/null 2>&1; then
    set_status "stemwerk_core_check_failed" "stemwerk_core_missing_after_setup"
  fi
  if ! assert_pinned_torch_stack "${VENV_PY}"; then
    set_status "deps_failed" "torch_pin_assert_failed"
  fi
fi

# verify venv runtime is complete (torch backend + audio_separator + onnxruntime + stemwerk_core)
VENV_TORCH_OK=0
VENV_TORCH_PROBE=""
FINAL_OK=0
if [ -n "${VENV_PY}" ] && [ -x "${VENV_PY}" ]; then
  VENV_TORCH_PROBE=$(STEMWERK_SETUP_INTERNAL="${SCRIPT_DIR}/_internal" STEMWERK_BACKEND="${BACKEND}" "${VENV_PY}" - <<'PY'
import os
backend = os.environ.get("STEMWERK_BACKEND", "cpu")
try:
    import torch
    ver = getattr(torch, "__version__", "unknown")
    core = str(ver).split("+", 1)[0]
    try:
        major, minor = [int(x) for x in core.split(".")[:2]]
    except Exception:
        major, minor = 999, 999
    hip = getattr(getattr(torch, "version", None), "hip", None)
    cuda_avail = torch.cuda.is_available()
    cuda_cnt = torch.cuda.device_count()
    names = []
    if cuda_avail:
        for i in range(cuda_cnt):
            try:
                names.append(str(torch.cuda.get_device_name(i)))
            except Exception:
                pass
    dev_text = "|".join(names).lower()
    allow_rocm7_gfx1201 = (
        backend == "rocm"
        and (major, minor) == (2, 10)
        and (hip is not None)
        and cuda_avail
        and cuda_cnt > 0
        and ("rx 9070" in dev_text or "gfx1201" in dev_text)
    )
    if backend == "rocm" and not allow_rocm7_gfx1201:
        import sys
        sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
        from stemwerk_component_setup import rocm7_stack_available
        allow_rocm7_gfx1201 = rocm7_stack_available()
    allow_cuda = False
    if backend == "cuda":
        import sys
        sys.path.insert(0, os.environ["STEMWERK_SETUP_INTERNAL"])
        from stemwerk_component_setup import cuda_stack_available
        allow_cuda = cuda_stack_available(require_device=False)
    ok = ((major, minor) < (2, 6)) or allow_rocm7_gfx1201 or allow_cuda
    try:
        import torchaudio  # noqa: F401
        torchaudio_present = True
    except Exception:
        torchaudio_present = False
    ok = ok and torchaudio_present
    if backend == "rocm":
        ok = ok and (hip is not None) and cuda_avail and cuda_cnt > 0
    elif backend == "cuda":
        ok = ok and cuda_avail and cuda_cnt > 0 and cuda_stack_available()
    print("ok=%s|ver=%s|torchaudio=%s|hip=%s|cuda=%s|cnt=%s" % (ok, ver, torchaudio_present, hip, cuda_avail, cuda_cnt))
except Exception as e:
    print("ok=False|err=%s" % e)
PY
)
  if echo "${VENV_TORCH_PROBE}" | grep -q "ok=True"; then
    VENV_TORCH_OK=1
  fi
fi
log_step "Venv torch probe: ${VENV_TORCH_PROBE}"

if [ "${STATUS}" = "ok" ] && \
   [ "${RUNTIME_STRICT_OK}" -eq 1 ] && \
   [ "${AUDIO_SEPARATOR_DEPS_COMPLETE}" = "yes" ] && \
   [ -n "${VENV_PY}" ] && [ -x "${VENV_PY}" ] && \
   "${VENV_PY}" -c "import audio_separator" >/dev/null 2>&1 && \
   "${VENV_PY}" -c "import onnxruntime" >/dev/null 2>&1 && \
   "${VENV_PY}" -c "import stemwerk_core" >/dev/null 2>&1 && \
   [ "${VENV_TORCH_OK}" -eq 1 ]; then
  PYTHON_PATH="${VENV_PY}"
  log_step "Venv runtime verified; PYTHON_PATH set to venv"
  FINAL_OK=1
else
  set_status "deps_failed" "runtime_python_split_brain"
  log_step "Venv runtime incomplete; refusing to set PYTHON_PATH"
  audio_rc="na"
  onnx_rc="na"
  core_rc="na"
  if [ -n "${VENV_PY}" ] && [ -x "${VENV_PY}" ]; then
    audio_rc=$("${VENV_PY}" -c "import audio_separator" >/dev/null 2>&1; echo $?)
    onnx_rc=$("${VENV_PY}" -c "import onnxruntime" >/dev/null 2>&1; echo $?)
    core_rc=$("${VENV_PY}" -c "import stemwerk_core" >/dev/null 2>&1; echo $?)
  fi
  log_step "Venv failure detail: audio_separator=${audio_rc} onnxruntime=${onnx_rc} stemwerk_core=${core_rc} VENV_TORCH_OK=${VENV_TORCH_OK}"
  PYTHON_PATH=""
  FINAL_OK=0
fi

if [ -n "${PYTHON_PATH}" ] && [ "${STATUS}" = "deps_failed" ] && [ "${RUNTIME_STRICT_OK}" -eq 1 ]; then
  log_step "Clearing sticky deps_failed status after successful verification"
  STATUS="ok"
  STATUS_REASON=""
fi

if [ "${FINAL_OK}" -eq 1 ] && [ "${RUNTIME_STRICT_OK}" -eq 1 ] && { [ "${STATUS}" = "ok" ] || [ "${STATUS}" = "deps_failed" ]; }; then
  STATUS="ok"
  STATUS_REASON=""
  log_step "Runtime verification passed."
fi

if [ "${MODE}" = "component-main" ]; then
  if [ "${STATUS}" = "ok" ] && [ "${FINAL_OK}" -eq 1 ] && [ "${RUNTIME_STRICT_OK}" -eq 1 ]; then
    if ! "${VENV_PY}" -I -B "${SCRIPT_DIR}/_internal/stemwerk_component_setup.py"         verify-models --base "${RUNTIME_BASE}" --models "$(model_cache_dir)" >> "${LOG_FILE}" 2>&1; then
      set_status "deps_failed" "normal_model_verification_failed"
      write_state
      exit 1
    fi
    CORE_MODEL_PREFETCH_STATUS="ok"
    write_ready_to_go_state "cpu" "skipped" "missing" "" "ok"
    write_state
    exit 0
  fi
  write_state
  exit 1
fi

READY_RUNTIME_KIND="cpu"
READY_RUNTIME_STATUS="missing"
READY_DRUMSEP_MODEL_STATUS="missing"
READY_DETAIL="${STATUS_REASON}"
if [ "${STATUS}" = "ok" ] && [ "${FINAL_OK}" -eq 1 ] && [ -n "${VENV_PY}" ] && [ -x "${VENV_PY}" ]; then
  if ensure_core_model_cache "${VENV_PY}" "$(model_cache_dir)"; then
    CORE_MODEL_PREFETCH_STATUS="ok"
    CORE_MODEL_PREFETCH_DETAIL=""
  else
    CORE_MODEL_PREFETCH_STATUS="skipped"
    CORE_MODEL_PREFETCH_DETAIL="non_blocking_prefetch_failure"
    log_step "core_model_prefetch_skipped=${CORE_MODEL_PREFETCH_DETAIL}"
  fi
fi
if [ "${STATUS}" = "ok" ] && [ "${FINAL_OK}" -eq 1 ] && [ -n "${VENV_PY}" ] && [ -x "${VENV_PY}" ]; then
  if [ "${BACKEND}" = "rocm" ]; then
    READY_RUNTIME_KIND="rocm"
    if ! install_drumsep_rocm_runtime; then
      set_status "deps_failed" "drumsep_ready_runtime_failed"
    fi
  else
    READY_RUNTIME_KIND="cpu"
    if ! install_drumsep_runtime; then
      set_status "deps_failed" "drumsep_ready_runtime_failed"
    fi
  fi
fi
if [ "${READY_RUNTIME_KIND}" = "rocm" ] && [ -f "$(drumsep_rocm_state_file)" ]; then
  READY_RUNTIME_STATUS="$(awk -F= '/^DRUMSEP_ROCM_RUNTIME_STATUS=/{print $2; exit} /^STATUS=/{print $2; exit}' "$(drumsep_rocm_state_file)")"
  READY_DRUMSEP_MODEL_STATUS="$(awk -F= '/^DRUMSEP_ROCM_MODEL_STATUS=/{print $2; exit} /^DRUMSEP_MODEL_STATUS=/{print $2; exit}' "$(drumsep_rocm_state_file)")"
  READY_DETAIL="$(awk -F= '/^DRUMSEP_ROCM_RUNTIME_DETAIL=/{print $2; exit} /^STATUS_REASON=/{print $2; exit}' "$(drumsep_rocm_state_file)")"
else
  load_ready_runtime_state "cpu" || true
fi
if [ -z "${READY_RUNTIME_STATUS}" ]; then READY_RUNTIME_STATUS="missing"; fi
if [ -z "${READY_DRUMSEP_MODEL_STATUS}" ]; then READY_DRUMSEP_MODEL_STATUS="missing"; fi
if [ -z "${READY_DETAIL}" ]; then READY_DETAIL="${STATUS_REASON}"; fi
READY_STATE_FILE="$(ready_to_go_output_file)"
write_ready_to_go_state "${READY_RUNTIME_KIND}" "${READY_RUNTIME_STATUS}" "${READY_DRUMSEP_MODEL_STATUS}" "${READY_DETAIL}" "ok" "${CORE_MODEL_PREFETCH_STATUS}" "${CORE_MODEL_PREFETCH_DETAIL}"

if [ -n "${STATE_FILE}" ] && [ "${STATE_FILE}" = "${READY_STATE_FILE}" ]; then
  log_step "ready_to_go_state_persists_in_state_file=1"
  STATE_FILE=""
fi

if [ -n "${STATE_FILE}" ] && [ "${STATE_FILE}" != "${READY_STATE_FILE}" ]; then
  log_stage "Writing bootstrap.env"
  write_state
fi

if [ "${STATUS}" != "ok" ]; then
  log "Bootstrap failed with status=${STATUS} reason=${STATUS_REASON}"
  exit 1
fi

log_stage "Bootstrap finished"
log "Bootstrap finished successfully"
exit 0

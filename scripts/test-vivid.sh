#!/usr/bin/env bash
# Run the vivid integration tests in a Linux container with the CEC (and,
# for hotplug, video) device nodes passed through. Works with podman or
# docker; on macOS, the podman machine VM must have vivid loaded (see
# scripts/vivid-setup.sh and the README).
#
#   CEC_TEST_TV=/dev/cec0 CEC_TEST_PLAYBACK=/dev/cec1 \
#   CEC_TEST_VIDEO=/dev/video0 CEC_TEST_CONNECT=2 scripts/test-vivid.sh [pytest args...]
#
# Optional: CONTAINER_ENGINE (podman), IMAGE, PLATFORM (linux/arm64 on arm64
# hosts, linux/amd64 otherwise), CEC_TEST_CONTROL (the "Is Connected To"
# control id, if not vivid's first HDMI input).
# UV_CACHE_VOLUME (cec-py-uv-cache) keeps downloads between runs.
# WHEELHOUSE=dir installs pytest from wheels in dir with pip, offline, instead
# of uv: for when the container can't reach PyPI. Fill it on the host with
#   pip download --only-binary=:all: --platform manylinux2014_aarch64 \
#     --python-version 3.13 -d dir pytest
set -euo pipefail

: "${CEC_TEST_TV:?set CEC_TEST_TV to the vivid HDMI input CEC node (the TV), e.g. /dev/cec0}"
: "${CEC_TEST_PLAYBACK:?set CEC_TEST_PLAYBACK to the vivid HDMI output CEC node, e.g. /dev/cec1}"

engine="${CONTAINER_ENGINE:-podman}"
image="${IMAGE:-ghcr.io/astral-sh/uv:python3.13-bookworm-slim}"
case "$(uname -m)" in
  arm64 | aarch64) platform="${PLATFORM:-linux/arm64}" ;;
  *) platform="${PLATFORM:-linux/amd64}" ;;
esac
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

args=(--rm --platform "$platform" --security-opt label=disable
  --device "$CEC_TEST_TV" --device "$CEC_TEST_PLAYBACK"
  -e CEC_TEST_TV -e CEC_TEST_PLAYBACK
  -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_LINK_MODE=copy
  -v "$root:/src" -w /src -v "${UV_CACHE_VOLUME:-cec-py-uv-cache}:/root/.cache/uv")
if [[ -n "${CEC_TEST_VIDEO:-}" ]]; then
  args+=(--device "$CEC_TEST_VIDEO" -e CEC_TEST_VIDEO -e CEC_TEST_CONNECT)
fi
if [[ -n "${CEC_TEST_CONTROL:-}" ]]; then
  args+=(-e CEC_TEST_CONTROL)
fi

pytest_args=(-m vivid -p no:cacheprovider "$@")
if [[ -n "${WHEELHOUSE:-}" ]]; then
  args+=(-v "$(cd "$WHEELHOUSE" && pwd):/wheels:ro" -e PYTHONPATH=/src/src)
  exec "$engine" run "${args[@]}" "$image" sh -c \
    'python -m venv /tmp/venv && /tmp/venv/bin/pip install -q --no-index --find-links /wheels pytest &&
     exec /tmp/venv/bin/python -m pytest "$@"' sh "${pytest_args[@]}"
fi
exec "$engine" run "${args[@]}" "$image" \
  uv run --frozen --no-default-groups --group test pytest "${pytest_args[@]}"

#!/usr/bin/env bash
# Set up the kernel's vivid driver as a virtual TV + playback device pair for
# the integration tests, on a plain Linux host (or VM) with root access:
#
#   sudo scripts/vivid-setup.sh            # then paste the exports it prints
#   eval "$(sudo scripts/vivid-setup.sh)"  # or let the shell take them
#
# vivid gets one HDMI input (its CEC adapter is the TV, 0.0.0.0) and one HDMI
# output (its CEC adapter is the playback device, 1.0.0.0 once connected), and
# the input's "Is Connected To" control is pointed at the output.
#
# Needs the vivid module (Ubuntu: linux-modules-extra-$(uname -r)) and
# v4l-utils (v4l2-ctl, cec-ctl). If vivid is already loaded it is left as it
# is and its first HDMI input with a free matching output is used.
# Set CHMOD=1 to make the nodes world read/writable (for CI runners and
# containers; on a desktop, being in the video group is enough).
set -euo pipefail

log() { echo "vivid-setup: $*" >&2; }

for tool in v4l2-ctl cec-ctl; do
  command -v "$tool" >/dev/null || {
    log "$tool not found: install v4l-utils"
    exit 1
  }
done

if ! grep -q '^vivid ' /proc/modules; then
  # One instance; node_types: video capture (bit 0) and video output (bit 8);
  # input_types 3 = HDMI; output_types bit 0 set = HDMI.
  log "loading vivid"
  modprobe vivid n_devs=1 node_types=0x101 num_inputs=1 input_types=0x03 \
    num_outputs=1 output_types=0x01
  udevadm settle 2>/dev/null || sleep 1
fi

# Find a capture node with an HDMI "Is Connected To" control.
video="" ctrl="" inst=""
for v in /dev/video*; do
  [[ -c "$v" ]] || continue
  v4l2-ctl -d "$v" -D 2>/dev/null | grep -q 'Driver name *: vivid' || continue
  name=$(v4l2-ctl -d "$v" -l 2>/dev/null | awk '/hdmi_[0-9]+_0_is_connected_to/ {print $1; exit}')
  [[ -n "$name" ]] || continue
  video="$v" ctrl="$name"
  inst=$(sed -E 's/^hdmi_([0-9]+)_0_.*/\1/' <<<"$name")
  break
done
[[ -n "$video" ]] || {
  log "no vivid capture node with an HDMI input found"
  exit 1
}

# The menu entry for this instance's own HDMI output, e.g. "2: Output HDMI 000-0".
connect=$(v4l2-ctl -d "$video" -L | awk -v want="Output HDMI ${inst}-0" '
  $0 ~ /is_connected_to/ { inmenu = 1; next }
  inmenu && /^\t\t\t\t[0-9]+:/ { if (index($0, want)) { sub(/:.*/, ""); gsub(/[ \t]/, ""); print; exit } next }
  inmenu { exit }')
[[ -n "$connect" ]] || {
  log "$video: no 'Output HDMI ${inst}-0' entry in $ctrl"
  exit 1
}
ctrl_id=$(v4l2-ctl -d "$video" -l | awk -v c="$ctrl" '$1 == c {print $2; exit}')
v4l2-ctl -d "$video" -c "$ctrl=$connect"

# The CEC adapters are named after the instance: vivid-NNN-vid-cap0 / -vid-out0.
tv="" playback=""
for c in /dev/cec*; do
  [[ -c "$c" ]] || continue
  case "$(cec-ctl -d "$c" 2>/dev/null | awk -F': ' '/Adapter Name/ {print $2; exit}')" in
    "vivid-${inst}-vid-cap0") tv="$c" ;;
    "vivid-${inst}-vid-out0") playback="$c" ;;
  esac
done
[[ -n "$tv" && -n "$playback" ]] || {
  log "CEC adapters for vivid instance $inst not found (is CONFIG_VIDEO_VIVID_CEC enabled?)"
  exit 1
}

if [[ "${CHMOD:-0}" == 1 ]]; then
  chmod 0666 "$tv" "$playback" "$video"
fi

log "TV $tv, playback $playback, capture $video ($ctrl=$connect connects them)"
echo "export CEC_TEST_TV=$tv"
echo "export CEC_TEST_PLAYBACK=$playback"
echo "export CEC_TEST_VIDEO=$video"
echo "export CEC_TEST_CONNECT=$connect"
if [[ "$ctrl_id" != "0x00f0f071" ]]; then
  echo "export CEC_TEST_CONTROL=$ctrl_id"
fi

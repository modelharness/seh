#!/usr/bin/env bash
set -euo pipefail

# If /opt/capella is bind-mounted at runtime without pre-installed SEH plugins,
# build and install them into an isolated writable copy before launching Xvfb.
if [ -d "${CAPELLA_HOME:-/opt/capella}/plugins" ] && [ ! -f "${CAPELLA_HOME:-/opt/capella}/plugins/seh.validation.session_1.0.0.jar" ]; then
  ISOLATED_CAPELLA="/tmp/seh-capella-runtime"
  rm -rf "$ISOLATED_CAPELLA"
  cp -a "${CAPELLA_HOME:-/opt/capella}" "$ISOLATED_CAPELLA"
  python3 /opt/seh/tools/build_plugins.py \
    --capella-dir "$ISOLATED_CAPELLA" \
    --output-dir /tmp/seh-plugins-out \
    --install-into "$ISOLATED_CAPELLA"
  export CAPELLA_HOME="$ISOLATED_CAPELLA"
fi

exec xvfb-run -a --server-args="-screen 0 1920x1080x24" "$@"

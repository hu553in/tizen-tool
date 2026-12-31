#!/bin/bash
trap 'cat /home/tizen/tizen-studio-data/cli/logs/cli.log 2>/dev/null || true' ERR
package_name="$1"
tv_serial="$2"
package_dir="$3"

# Tizen CLI extracts config.xml beside the package.
install_dir="$(mktemp -d)"
cp -- "$package_dir/$package_name" "$install_dir/$package_name"

cleanup() {
  sdb disconnect "$tv_serial" >/dev/null 2>&1 || true
}
trap cleanup EXIT

if ! sdb devices | awk 'NR > 1 {print $1}' | grep -Fx -- "$tv_serial" >/dev/null 2>&1; then
  sdb connect "$tv_serial"
fi

tizen install --name "$package_name" --serial "$tv_serial" -- "$install_dir"

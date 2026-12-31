#!/bin/bash
trap 'cat /home/tizen/tizen-studio-data/cli/logs/cli.log 2>/dev/null || true' ERR
profile="$1"
package_file="$2"
resigned_dir="$3"

tizen cli-config profiles.path=/profiles/profiles.xml
tizen package --type wgt --sign "$profile" -o "$resigned_dir" -- "$package_file"

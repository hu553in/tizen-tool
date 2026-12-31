#!/bin/bash
trap 'cat /home/tizen/tizen-studio-data/cli/logs/cli.log 2>/dev/null || true' ERR
profile="$1"

tizen cli-config profiles.path=/profiles/profiles.xml
tizen build-web -- /package -out /package/build
tizen package --type wgt --sign "$profile" -- /package/build

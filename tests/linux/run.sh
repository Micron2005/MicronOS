#!/bin/bash
# Entry point inside a throwaway ubuntu:24.04 container (--rm).
set -e
export DEBIAN_FRONTEND=noninteractive
echo "-- installing python3, curl, systemd inside the container"
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends python3 curl ca-certificates systemd >/dev/null 2>&1
cp -a /src /opt/micronos                 # /src is mounted read-only; work on a copy
rm -rf /opt/micronos/.preview /opt/micronos/.git
useradd -m owner && useradd -m other
cp -a /opt/micronos/preview/sample/. /home/owner/
chown -R owner:owner /home/owner
cd /opt/micronos
echo "-- $(. /etc/os-release; echo "$PRETTY_NAME"), kernel $(uname -r), $(python3 --version)"
exec python3 -I /tests/linux/linux_checks.py

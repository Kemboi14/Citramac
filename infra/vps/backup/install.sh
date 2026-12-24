#!/usr/bin/env bash
# Install or update the scheduled backup and restore drill on a VPS. Run as
# root from the repo checkout:  bash /opt/citramac/app/infra/vps/backup/install.sh
#
# Copied out of the checkout on purpose, like the auto-deployer: a push to
# master can change the app, but not the root-run script that backs it up.
# Re-run after reviewing a change to these files.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
missing=()
for tool in age rclone; do command -v "$tool" >/dev/null || missing+=("$tool"); done
if ((${#missing[@]})); then
  echo "installing: ${missing[*]}"
  apt-get install -y "${missing[@]}"
fi
install -m 0755 "$here/citramac-backup" /usr/local/sbin/citramac-backup
for unit in citramac-backup.service citramac-backup.timer \
  citramac-backup-drill.service citramac-backup-drill.timer; do
  install -m 0644 "$here/$unit" "/etc/systemd/system/$unit"
done
install -d -m 0700 /var/lib/citramac-backup
if [[ ! -e /etc/citramac-backup.env ]]; then
  install -m 0600 "$here/citramac-backup.env.example" /etc/citramac-backup.env
  echo "wrote /etc/citramac-backup.env: set ENVIRONMENT_NAME and OFFSITE_REMOTE"
fi
[[ -s /etc/citramac-backup.recipients ]] ||
  echo "WARNING: no /etc/citramac-backup.recipients (age public key); off-server copies will be refused"
systemctl daemon-reload
systemctl enable --now citramac-backup.timer citramac-backup-drill.timer
systemctl list-timers 'citramac-backup*' --no-pager

#!/usr/bin/env bash
set -euo pipefail

USER_NAME="${1:-${USER:-$(id -un)}}"
SUDOERS_FILE="/etc/sudoers.d/hw-assistant"
RULE="${USER_NAME} ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory"

cat <<EOF
This script does NOT modify your system.
To enable optional RAM slot and maximum-capacity inspection via dmidecode,
review and install the scoped sudoers rule manually:

1. Create ${SUDOERS_FILE} with the following single line:

   ${RULE}

2. Set strict permissions:

   sudo chmod 0440 ${SUDOERS_FILE}

3. Validate the sudoers syntax before using it:

   sudo visudo -cf ${SUDOERS_FILE}

4. Verify non-interactive permission:

   sudo -n -l /usr/sbin/dmidecode -t memory
EOF

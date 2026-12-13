# Optional Scoped Sudoers Setup for `dmidecode`

The `get_dmi_memory` tool is **optional** and reads physical RAM slot details and motherboard maximum memory capacity using `dmidecode`. The assistant never runs as `root` and never modifies `/etc/sudoers` or `/etc/sudoers.d/`.

## Scoped Rule

Run `./scripts/install_sudoers.sh` to print the exact rule for your user (it does not install anything).

Create `/etc/sudoers.d/hw-assistant` with:

```sudoers
<username> ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory
```

This rule permits **only** the exact argument list `/usr/sbin/dmidecode -t memory` and nothing else.

## Permissions and Validation

```bash
sudo chmod 0440 /etc/sudoers.d/hw-assistant
sudo visudo -cf /etc/sudoers.d/hw-assistant
```

You can verify that the rule is active without executing `dmidecode` using:

```bash
sudo -n -l /usr/sbin/dmidecode -t memory
```

## Behaviour Without the Rule

If the rule is not installed (or on WSL2/containers where SMBIOS data is unavailable):

- `get_dmi_memory` returns `status="unavailable"` with `error.kind="permission_denied"` and hint `"scoped sudoers rule not installed"`.
- All unprivileged tools (`get_cpu_info`, `get_memory_summary`, `get_block_devices`, `get_gpu_info`, `get_system_dmi_info`, `get_environment_info`) continue to work normally.
- The assistant will state that RAM upgrade capacity cannot be determined without DMI data.

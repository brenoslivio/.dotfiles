# NixOS dotfiles

One [flake](flake.nix) for two machines, with dependencies pinned in [flake.lock](flake.lock).

| Host | Configuration |
| --- | --- |
| [ahimsa](hosts/ahimsa) | AMD laptop with Hyprland, Quickshell and Home Manager |
| [ahimsa-vps](hosts/ahimsa-vps) | Jellyfin, LaTeX editor and private Nix cache |

![Quickshell panel on ahimsa](assets/previews/quickshell-panel.png)

[Quick Settings](assets/previews/quick-settings.png) | [Launcher](assets/previews/rofi-launcher.png) | [Displays](assets/previews/displays.png) | [Assets](assets/README.md)

## Daily commands

Run these in Fish. `$DOTFILES_REPO` defaults to `~/.dotfiles`.

| Laptop | VPS | Action |
| --- | --- | --- |
| `up` | `up-vps` | Apply a CI-verified update |
| `dotfiles-status` | `up-vps-status` | Check active, pending and boot generations |
| `rollback` | `rollback-vps` | Restore the previous configuration |
| `dotfiles-mark-good` | `up-vps-confirm` | Protect a laptop generation or confirm a VPS update after reboot |

Friday PRs update the flake inputs. After merge and successful `main` CI, the VPS deploys automatically.
Run `up` from a clean `main` checkout for the laptop, or `home` for Home Manager alone.
After booting a generation, 24 hours of logged-in, awake use protects it for `rollback-good`. Check progress with `dotfiles-status`.
Daily cleanup keeps three generations plus protected ones. Preview with `dotfiles-clean`, or use `dotfiles-clean --apply` to also clear inactive app caches.

Use `flake-update` on a clean proposal branch. Run `dotfiles-check quick` before pushing or `dotfiles-check` for full builds and VM tests.
Restart Quickshell with **Super+Shift+W**.

## Installation

From the repository root, preview either installer without writing to disk.

```bash
nix run .#ahimsa -- --dry-run
nix run .#ahimsa-vps -- --dry-run
```

<details>
<summary>Reinstall the laptop or provision a fresh disk</summary>

Boot the NixOS UEFI installer. For a reinstall, unlock and mount the existing root
at `/mnt` and EFI partition at `/mnt/boot`, then run `sudo ./install-nixos.sh --host ahimsa --root /mnt`.

**Fresh installation erases the entire NVMe drive.** Back up first, verify the disk
and keep both LUKS passphrases. Set the user password before rebooting.

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
sudo nix --extra-experimental-features 'nix-command flakes' run .#ahimsa -- --install --disk /dev/nvme0n1
sudo nixos-enter --root /mnt -c 'passwd brenoslivio'
```

For different hardware, mount the target filesystems first and see `./install-nixos.sh --help` for `--new-device`.

</details>

<details>
<summary>Provision a new VPS or migrate to it</summary>

Boot the NixOS UEFI ISO, check [network settings](hosts/ahimsa-vps/default.nix)
and [disk layout](hosts/ahimsa-vps/hardware.nix). In the ISO root console, paste
[the admin public key](config/vps-admin-key.pub) when prompted.

```bash
install -d -m700 /root/.ssh
read -r -p 'Admin public key: ' key
printf '%s\n' "$key" >> /root/.ssh/authorized_keys
systemctl start sshd
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

On the laptop, replace the example IP, compare SSH fingerprints and verify the disk.

```bash
NEW=192.0.2.10
VPN="$HOME/.config/proton/finland.conf"
ssh-add ~/.ssh/id_ed25519
ssh -o HostKeyAlgorithms=ssh-ed25519 "root@$NEW" 'lsblk -o NAME,TYPE,SIZE,MODEL,MOUNTPOINTS'
```

**Installation erases `/dev/vda`.** For migration, append `--no-reboot` and restore
state under `/mnt` before first boot. Only one server may use the VPN profile at a time.

```bash
nix run .#ahimsa-vps -- --install "$NEW" --wipe /dev/vda --vpn-config "$VPN"
```

After boot, run `ssh "root@$NEW" 'dotfiles-vps-control health'`. Before resuming deployments,
update `config/vps-known-hosts`, the VPS address in the [updater](scripts/vps_update.py), [workflow](.github/workflows/deploy-vps.yml) and [tests](tests/test_vps_update.py),
and the A/AAAA records for `media`, `latex` and `cache`.

</details>

[GitHub setup](docs/maintenance.md#github) | [Backups](docs/maintenance.md#backups) | [Nix cache](docs/maintenance.md#private-nix-cache) | [Media](docs/maintenance.md#media) | [Desktop](docs/maintenance.md#desktop)

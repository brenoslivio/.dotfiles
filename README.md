# NixOS dotfiles

One [flake](flake.nix) for [ahimsa](hosts/ahimsa), an AMD laptop running Hyprland, Quickshell and Home Manager, and [ahimsa-vps](hosts/ahimsa-vps), a media server, Nextcloud host, LaTeX editor and private Nix cache.

![Quickshell panel on ahimsa](assets/previews/quickshell-panel.png)

[Quick Settings](assets/previews/quick-settings.png) · [Launcher](assets/previews/rofi-launcher.png) · [Displays](assets/previews/displays.png)

## Daily commands

Use Fish on the laptop. `$DOTFILES_REPO` defaults to `~/.dotfiles`.

| Laptop | VPS | Action |
| --- | --- | --- |
| `up` | `up-vps` | Review a CI-tested update |
| `dotfiles-status` | `up-vps-status` | Inspect pending, active and next-boot systems |
| `rollback` | `rollback-vps` | Restore a previous system |
| `dotfiles-mark-good` | `up-vps-confirm` | Protect a tested laptop system or confirm a VPS reboot |

Use `home` for Home Manager alone, `flake-update` on a clean proposal branch and `dotfiles-check quick` or `dotfiles-check` for local checks. Restart Quickshell with **Super+Shift+W**.

## Updates

Friday PRs update the pins. After successful [main CI](.github/workflows/ci.yml), the VPS deploys automatically. **The laptop waits for your approval**, including changes to the next boot.

Every five minutes during a graphical session, the panel checks GitHub. On an unmetered connection with at least 15 GiB free, a user service verifies the exact revision in an isolated Git repository and retrieves signed outputs from the configured caches. Quickshell announces prepared updates.

Run `up` from clean `main` to recheck CI, review package and service changes and choose **Apply now**, **Next boot** or **Later** (default). A cache miss can require a local build. Inspect `journalctl --user -u dotfiles-prepare -b` or retry with `dotfiles-update prepare`.

After 24 hours of logged-in, awake use of a booted generation, `rollback-good` can restore it. Daily cleanup retains three generations plus protected paths. Preview with `dotfiles-clean`. Adding `--apply` also clears inactive application caches.

## Secure Boot on ahimsa

**Before the first Lanzaboote update**, keep Secure Boot disabled, back up the EFI partition and firmware keys, and have a working UEFI recovery USB and both LUKS passphrases. Keep signing keys off Git, CI and the Nix store.

1. Restore an existing key bundle or, for first-time setup only, run `sudo nix shell --inputs-from . nixpkgs#sbctl -c sbctl create-keys` from the updated repository. Keep an encrypted offline backup of `/var/lib/sbctl`.
2. From clean, merged `main`, use `nix run .#updater -- up` for the first transition. Review and choose **Apply now**. Check `sudo sbctl verify` for signed systemd-boot and generation EFI files. Standalone kernel payloads can be unsigned. See [Lanzaboote setup](https://nix-community.github.io/lanzaboote/getting-started/prepare-your-system.html).
3. Reboot with enforcement still off. Check login, storage and networking. Run `dotfiles-mark-good` after testing. Confirm `dotfiles-status` and `sudo bootctl list` show a usable signed recovery generation before enabling enforcement.
4. Follow the [firmware enrollment guide](https://nix-community.github.io/lanzaboote/getting-started/enable-secure-boot.html). Confirm the IdeaPad supports custom keys and recovery. Enter Setup Mode manually, preserving the revocation database (dbx). **Never clear all keys.** Confirm Setup Mode with `sudo sbctl status`. Review required vendor keys before enrolling with `sudo sbctl enroll-keys --microsoft`. Stop on firmware or option ROM warnings.
5. Enable enforcement in firmware, reboot and verify `bootctl status` and `sudo sbctl status`. LUKS remains passphrase-based.

**Recovery** — Select a signed generation in the boot menu. For a pre-migration system, disable enforcement in firmware first and use recovery media if needed. Restore the original key bundle before reinstalling. Rollback restores software only.

## Installation

Run Bash examples from the repository root. Preview with `nix run .#ahimsa -- --dry-run` or `nix run .#ahimsa-vps -- --dry-run`. Test on disposable disks with `nix build --no-link -L .#checks.x86_64-linux.ahimsa-install` and `nix run .#ahimsa-vps -- --vm-test`.

<details>
<summary>Laptop installation and recovery</summary>

Boot the NixOS UEFI ISO. For reinstall, unlock and mount the existing root at `/mnt` and EFI at `/mnt/boot`. Restore keys under `/mnt/var/lib/sbctl` and run `sudo ./install-nixos.sh --host ahimsa --root /mnt`. See `--help` for other devices.

**Fresh installation erases the entire NVMe disk.** Back up first. Restore or create the signing bundle in the live environment at `/var/lib/sbctl` before proceeding. The installer copies it into the encrypted root.

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
sudo nix --extra-experimental-features 'nix-command flakes' run .#ahimsa -- --install --disk /dev/nvme0n1
sudo nixos-enter --root /mnt -c 'passwd brenoslivio'
```

Restore SSH keys, NetworkManager profiles and GitHub access with `gh auth login`. Recreate `~/.ssh/allowed_signers` with the Git email followed by the public key type and key, mode 600.

</details>

<details>
<summary>VPS provisioning and backups</summary>

Boot the UEFI ISO, verify [network](hosts/ahimsa-vps/default.nix) and [disks](hosts/ahimsa-vps/hardware.nix), install the [admin key](config/vps-admin-key.pub) in root's authorized keys and start sshd. Compare the console fingerprint (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) before connecting.

**Installation erases /dev/vda.** Replace the example IP. For migration add `--no-reboot`, then restore state under `/mnt`. Only one host may use the VPN profile at a time.

```bash
NEW=192.0.2.10
ssh-add ~/.ssh/id_ed25519
ssh -o HostKeyAlgorithms=ssh-ed25519 "root@$NEW" 'lsblk -o NAME,TYPE,SIZE,MODEL,MOUNTPOINTS'
nix run .#ahimsa-vps -- --install "$NEW" --wipe /dev/vda --vpn-config "$HOME/.config/proton/finland.conf"
ssh "root@$NEW" 'dotfiles-vps-control health'
```

Update `config/vps-known-hosts`, VPS addresses in the updater, deployment workflow and tests, plus media, cloud, latex and cache DNS before resuming deployments. Automatic backups in `/var/backups/media-stack/` cover state and lyrics. Manual `up-vps` also saves a verified laptop copy. Back up audio and video separately.

On a fresh [Nextcloud](https://cloud.breno.science) installation, run `nextcloud-occ user:add --group=admin breno` as root on the VPS and enter a new password at the prompt. Back up `/var/lib/nextcloud` and the PostgreSQL database `nextcloud` together. The media backups exclude both.

For [end-to-end encryption](https://github.com/nextcloud/end_to_end_encryption/blob/main/doc/user.md), connect the desktop client to `https://cloud.breno.science` with classic sync in `~/Nextcloud`. Set up encryption in the client, save the recovery phrase offline and keep browser decryption and debugging off. Use the same phrase on new devices. Resetting keys can make existing files inaccessible.

Create an empty subfolder, wait for sync, then right-click it in the client's folder list and choose **Encrypt**. Verify the lock and test a disposable file before copying anything private. The sync root remains unencrypted. Keep originals until recovery and independent backups are verified. Ahimsa preserves existing ignore rules and adds [development exclusions](modules/nextcloud.nix) at client startup.

</details>

## Maintenance

<details>
<summary>GitHub and binary cache</summary>

- Friday proposals run at 15:23 UTC. Use a private GitHub App with webhooks off, Contents read and Pull requests write. Set `FLAKE_UPDATE_APP_CLIENT_ID` and `FLAKE_UPDATE_APP_PRIVATE_KEY`. Remove closed proposal branches.
- Configure `VPS_SSH_KEY` and review [branch protection](scripts/configure-github.sh) after the first green run. Rerun the exact main push workflow if its 90-day evidence expires.
- Restrict the `nix-cache` environment to main. The [publisher](scripts/nix_cache.py) reuses encrypted eligible PR outputs for seven days. The [VPS cache](system/services/nix-cache.nix) allows 20 GiB and reserves 10 GiB free.
- Generate Nix signing, age and Ed25519 upload keys outside Git with `umask 077`. Store private values in `NIX_CACHE_SIGNING_KEY`, `NIX_CACHE_AGE_KEY` and `NIX_CACHE_UPLOAD_KEY`. Deploy matching public files under [config](config). Keep old age keys until pending artifacts expire.
- Give each reader a separate password. Use Caddy hashes in `/var/lib/nix-cache-auth/users` (root:caddy, 0640) and separate netrc files for CI (`NIX_CACHE_NETRC`) and each machine (`/etc/nix/private-cache.netrc`, root, 0600). Reload Caddy after changes.

In `/etc/nix/private-cache.conf` use the following settings. Restart `nix-daemon` after enabling or removing this file. Anonymous cache access should return HTTP 401.

```ini
extra-substituters = https://cache.breno.science
netrc-file = /etc/nix/private-cache.netrc
fallback = true
```

If a signing key is compromised, remove trust, clear the cache and rebuild from trusted inputs.

</details>

<details>
<summary>Media, desktop and assets</summary>

- Keep the Finland P2P WireGuard profile with NAT-PMP at `/var/lib/private/proton-vpn/finland.conf` (root, 0600). Inspect `media-vpn` and `media-vpn-forward` when transfers stall.
- Share albums as Jellyfin admin, including the full link fragment. Revoking a link cannot recall downloaded originals. [Playback](https://media.breno.science/recent.json) refreshes every 30 seconds. Honor `validUntil` and `nowPlaying.state`. [Stats](https://media.breno.science/stats) and [profile](https://media.breno.science/profile/playback.png) use São Paulo time.
- Only saved inter_web and USP eduroam profiles open KDE Connect and Steam ports. Check [trusted Wi-Fi](scripts/trusted_wifi.py) after UUID changes. Inspect `sudo nft list set inet nixos-fw ahimsa_lan`.
- Quickshell reads Ikiru or `$TASKS_FILE`. Preserve trailing `^id` markers and [panel data](config/quickshell). Inspect `journalctl --user -u quickshell-panel -b`.
- Home Manager installs [assets](assets) under `~/.local/share/dotfiles/assets`. Fish and Fastfetch use the Braille hand with an ASCII fallback. Check artwork rights and remove the personal lock-screen photo before publishing.

</details>

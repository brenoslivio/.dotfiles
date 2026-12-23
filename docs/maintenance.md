# Maintenance

[Daily commands and installation](../README.md) | [GitHub](#github) | [Backups](#backups) | [Cache](#private-nix-cache) | [Media](#media) | [Desktop](#desktop)

Run shell examples in Bash from the repository root.

Test either installer on a disposable VM disk before provisioning.

```bash
nix build --no-link -L .#checks.x86_64-linux.ahimsa-install
nix run .#ahimsa-vps -- --vm-test
```

## GitHub

- **Friday updates** run at 15:23 UTC. Install a private GitHub App on this repo with webhooks disabled, read access to Contents and read/write access to Pull requests. Set the Actions variable `FLAKE_UPDATE_APP_CLIENT_ID` and secret `FLAKE_UPDATE_APP_PRIVATE_KEY` (PEM). Delete the proposal branch after merging or closing its PR.
- **Deployments** use the dedicated `VPS_SSH_KEY` secret and the host key in `config/vps-known-hosts`. After the first successful CI run, review [configure-github.sh](../scripts/configure-github.sh) before running it as an administrator to protect `main`.
- **Updates** require a successful push run for the exact `main` commit. If the 90-day evidence expires, rerun that push workflow. For an older system without the updater, start from a clean checkout and run the following.

```bash
git switch main
git pull --ff-only
nix shell --no-update-lock-file --inputs-from . nixpkgs#gh -c gh auth login
nix run --no-update-lock-file "git+file://$PWD?rev=$(git rev-parse HEAD)#updater" -- up
```

## Backups

Automatic deployments keep the media state and lyrics archive on the VPS in
`/var/backups/media-stack/`. GitHub receives no copy. Manual `up-vps` updates
also save a verified copy on the laptop. These archives exclude audio and video.
NixOS rollback restores software only.

## Private Nix cache

`cache.breno.science` serves signed builds over authenticated HTTPS. It keeps
up to 20 GiB and reserves 10 GiB of free space. Main can reuse encrypted
artifacts from successful owner and Friday PRs for seven days if the merged
tree matches. Forks rebuild on main.

To disable the cache on one host, move `/etc/nix/private-cache.conf` aside and
restart `nix-daemon`. Anonymous requests should return HTTP 401.

### Initial setup or key rotation

Restrict the GitHub environment `nix-cache` to the `main` branch before setting
secrets. Run these commands in one shell with age, Caddy, Python and the GitHub
CLI. Keep private files outside Git. Retain the old age identity until pending
artifacts expire.

```bash
umask 077
keys=$(mktemp -d)
nix key generate-secret --key-name cache.breno.science-1 > "$keys/signing"
nix key convert-secret-to-public < "$keys/signing" > config/nix-cache.pub
age-keygen -o "$keys/age"
age-keygen -y "$keys/age" > config/nix-cache.age
ssh-keygen -q -t ed25519 -N '' -C nix-cache-publish -f "$keys/upload"
cp "$keys/upload.pub" config/nix-cache-upload.pub
gh secret set --env nix-cache NIX_CACHE_SIGNING_KEY < "$keys/signing"
gh secret set --env nix-cache NIX_CACHE_UPLOAD_KEY < "$keys/upload"
gh secret set --env nix-cache NIX_CACHE_AGE_KEY < "$keys/age"
```

Deploy the matching public keys. Give each reader a separate password and
install only its own credentials. Update the SSH target if the VPS moved.

```bash
for user in ahimsa vps ci; do
  password=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
  printf 'machine cache.breno.science login %s password %s\n' "$user" "$password" > "$keys/$user.netrc"
  printf '%s %s\n' "$user" "$(printf '%s' "$password" | caddy hash-password)" >> "$keys/users"
done
unset password
gh secret set --env nix-cache NIX_CACHE_NETRC < "$keys/ci.netrc"
ssh root@62.83.194.53 'install -d -o root -g caddy -m750 /var/lib/nix-cache-auth && install -m640 -g caddy /dev/stdin /var/lib/nix-cache-auth/users && systemctl reload caddy' < "$keys/users"
sudo install -m600 "$keys/ahimsa.netrc" /etc/nix/private-cache.netrc
ssh root@62.83.194.53 'install -m600 /dev/stdin /etc/nix/private-cache.netrc' < "$keys/vps.netrc"

printf '%s\n' 'extra-substituters = https://cache.breno.science' 'netrc-file = /etc/nix/private-cache.netrc' 'fallback = true' > "$keys/client.conf"
sudo install -m644 "$keys/client.conf" /etc/nix/private-cache.conf
sudo systemctl restart nix-daemon
ssh root@62.83.194.53 'install -m644 /dev/stdin /etc/nix/private-cache.conf && systemctl restart nix-daemon' < "$keys/client.conf"
sudo curl -fsS --netrc-file /etc/nix/private-cache.netrc https://cache.breno.science/nix-cache-info
```

Remove temporary private files after verification. If a signing key is
compromised, remove its trust, clear the cache and rebuild from trusted inputs.

## Media

- **VPN** — Keep the Finland P2P WireGuard profile with NAT-PMP enabled at `/var/lib/private/proton-vpn/finland.conf` (root, mode 600). Check `systemctl status media-vpn` and `journalctl -u media-vpn-forward` if downloads stall.
- **Album links** — In Jellyfin Web, choose **Share album** as admin, set expiry and permissions, then copy the entire link including `#`. Revoke under **Media → Album links**. Anyone with the link and optional password can access the original audio until expiry. Revocation cannot recall saved copies.
- **Playback feeds** — [Recent playback](https://media.breno.science/recent.json) refreshes every 30 seconds. Honor `validUntil` and `nowPlaying.state`. [Stats](https://media.breno.science/stats) and the [profile card](https://media.breno.science/profile/playback.png) use São Paulo time. Check `journalctl -u public-playback-recent -u public-playback-stats -u public-playback-card` for stale data.

## Desktop

After reinstalling, restore SSH keys and NetworkManager profiles, run
`gh auth login` and recreate the Git allowed-signers file.

```bash
awk -v principal="$(git config user.email)" '{ print principal, $1, $2 }' ~/.ssh/id_ed25519.pub > ~/.ssh/allowed_signers
chmod 600 ~/.ssh/allowed_signers
```

Only the saved `inter_web` and USP `eduroam` profiles open KDE Connect and Steam
ports. Review [the allowlist](../scripts/trusted_wifi.py) if a profile UUID changes.
Check `nmcli -f NAME,UUID,DEVICE connection show --active` and
`sudo nft list set inet nixos-fw ahimsa_lan`.

Quickshell reads tasks from the Ikiru note or `$TASKS_FILE`. Preserve trailing
`^id` markers when editing Markdown. Plans, history and places live under
`config/quickshell/`. Inspect the panel with `journalctl --user -u quickshell-panel -b`.

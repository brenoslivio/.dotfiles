#!/usr/bin/env bash
set -Eeuo pipefail
repo=${DOTFILES_REPO:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)}
mode=${1:-full}
case "$mode" in full|quick|shared|ahimsa|ahimsa-vps|vps-vm) ;; *) echo 'Usage: dotfiles-check [full|quick|shared|ahimsa|ahimsa-vps|vps-vm]' >&2; exit 2 ;; esac
if [[ $mode != quick && $mode != shared && -z ${CI:-} && $(< /proc/sys/kernel/hostname) == ahimsa ]]; then
  dotfiles-clean --check
fi
# CI passes an immutable Git URL; local checks intentionally include working changes.
flake=${DOTFILES_FLAKE:-path:$repo}
flags=(--no-update-lock-file --no-write-lock-file)
build() {
  local label=$1
  shift
  if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then
    python3 "$repo/scripts/build_report.py" "$label" "${flags[@]}" --no-link "$@"
  else
    nix build "${flags[@]}" --no-link "$@"
  fi
}
desktop_checks=("$flake#checks.x86_64-linux.generated-config" "$flake#checks.x86_64-linux.notifications")
if [[ $mode == full || $mode == quick || $mode == shared ]]; then
  nix flake check "${flags[@]}" --no-build "$flake"
  build shared "$flake#checks.x86_64-linux.updater"
fi
if [[ $mode == quick ]]; then
  build desktop-checks "${desktop_checks[@]}"
  echo 'Quick checks passed; full system, Home Manager, and VM builds were not run.'
fi
if [[ $mode == full || $mode == ahimsa ]]; then
  build ahimsa \
    "$flake#nixosConfigurations.ahimsa.config.system.build.toplevel" \
    "$flake#homeConfigurations.brenoslivio.activationPackage" \
    "${desktop_checks[@]}"
  build desktop-vm -L "$flake#checks.x86_64-linux.ahimsa-vm"
  build install-vm -L "$flake#checks.x86_64-linux.ahimsa-install"
  build secure-boot -L "$flake#checks.x86_64-linux.secure-boot"
fi
if [[ $mode == full || $mode == ahimsa-vps ]]; then
  build ahimsa-vps \
    "$flake#nixosConfigurations.ahimsa-vps.config.system.build.toplevel" \
    "$flake#checks.x86_64-linux.vps-config"
  build media-vpn-vm -L "$flake#checks.x86_64-linux.media-vpn-vm"
fi
if [[ $mode == vps-vm ]]; then
  build vps-vm -L "$flake#checks.x86_64-linux.vps-vm"
fi

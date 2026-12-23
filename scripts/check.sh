#!/usr/bin/env bash
set -Eeuo pipefail
repo=${DOTFILES_REPO:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)}
mode=${1:-full}
case "$mode" in full|quick|ahimsa|ahimsa-vps|vps-vm) ;; *) echo 'Usage: dotfiles-check [full|quick|ahimsa|ahimsa-vps|vps-vm]' >&2; exit 2 ;; esac
if [[ $mode != quick && -z ${CI:-} && $(< /proc/sys/kernel/hostname) == ahimsa ]]; then
  dotfiles-clean --check
fi
# CI passes an immutable Git URL; local checks intentionally include working changes.
flake=${DOTFILES_FLAKE:-path:$repo}
flags=(--no-update-lock-file --no-write-lock-file)
# Keep the local command unchanged. Hosted builds report the actual copy/build
# events so a cache outage is visible even when the normal fallback succeeds.
build_host() {
  if [[ -z ${GITHUB_STEP_SUMMARY:-} ]]; then
    nix build "$@"
    return
  fi
  local log start=$SECONDS
  log=$(mktemp)
  nix build "$@" 2>&1 | tee "$log"
  printf 'Host %s took %ss. Private cache hits %s, upstream copies %s, local builds %s.\n' \
    "$mode" "$((SECONDS-start))" \
    "$(grep -c "copying path .*from 'https://cache.breno.science" "$log" || true)" \
    "$(grep -c "copying path .*from 'https://cache.nixos.org" "$log" || true)" \
    "$(grep -c "^building '" "$log" || true)" >> "$GITHUB_STEP_SUMMARY"
  rm -f "$log"
}
if [[ $mode == full || $mode == quick ]]; then
  nix flake check "${flags[@]}" --no-build "$flake"
  nix build "${flags[@]}" --no-link \
    "$flake#checks.x86_64-linux.generated-config" \
    "$flake#checks.x86_64-linux.notifications" \
    "$flake#checks.x86_64-linux.updater"
fi
if [[ $mode == quick ]]; then
  echo 'Quick checks passed; full system, Home Manager, and VM builds were not run.'
  exit 0
fi
if [[ $mode == full || $mode == ahimsa ]]; then
  build_host "${flags[@]}" --no-link \
    "$flake#nixosConfigurations.ahimsa.config.system.build.toplevel" \
    "$flake#homeConfigurations.brenoslivio.activationPackage"
  nix build "${flags[@]}" --no-link -L "$flake#checks.x86_64-linux.ahimsa-vm"
  nix build "${flags[@]}" --no-link -L "$flake#checks.x86_64-linux.ahimsa-install"
fi
if [[ $mode == full || $mode == ahimsa-vps ]]; then
  build_host "${flags[@]}" --no-link \
    "$flake#nixosConfigurations.ahimsa-vps.config.system.build.toplevel" \
    "$flake#checks.x86_64-linux.vps-config"
  nix build "${flags[@]}" --no-link -L "$flake#checks.x86_64-linux.media-vpn-vm"
fi
if [[ $mode == vps-vm ]]; then
  nix build "${flags[@]}" --no-link -L "$flake#checks.x86_64-linux.vps-vm"
fi

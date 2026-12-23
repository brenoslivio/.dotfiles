#!/usr/bin/env bash
# Hosted runners only. Keep credentials out of URLs, logs and the Nix store.
set -euo pipefail
[[ ${GITHUB_EVENT_NAME:-} == push || ${GITHUB_EVENT_NAME:-} == workflow_run ]] || exit 0
[[ ${GITHUB_REF:-} == refs/heads/main && -n ${NIX_CACHE_NETRC:-} ]] || exit 0
umask 077
printf '%s\n' "$NIX_CACHE_NETRC" > "$RUNNER_TEMP/cache.netrc"
curl -fsS --max-time 6 --netrc-file "$RUNNER_TEMP/cache.netrc" \
  https://cache.breno.science/nix-cache-info >/dev/null || exit 0
sudo install -m600 "$RUNNER_TEMP/cache.netrc" /etc/nix/private-cache.netrc
{
  echo 'extra-substituters = https://cache.breno.science'
  echo "extra-trusted-public-keys = $(cat config/nix-cache.pub)"
  echo 'netrc-file = /etc/nix/private-cache.netrc'
  echo 'fallback = true'
} | sudo tee -a /etc/nix/nix.conf >/dev/null
sudo systemctl restart nix-daemon.service

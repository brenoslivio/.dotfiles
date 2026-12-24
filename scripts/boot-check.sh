#!/usr/bin/env bash
# Also used from the live ISO, before writing to a fresh disk.
set -euo pipefail
fail() { echo "Secure Boot: $*" >&2; exit 1; }

system=${1:?provide the system store path or --keys-only}
root=${2:-}
db="$root/var/lib/sbctl/keys/db/db"
[[ -s "$db.key" && -s "$db.pem" ]] ||
  fail "Missing signing keys under $root/var/lib/sbctl. See README.md before installing."
[[ $(stat -Lc '%u:%a' "$db.key") =~ ^0:[46]00$ ]] ||
  fail "The db private key must be root-owned and readable only by root."
public=$(openssl pkey -in "$db.key" -passin pass: -pubout)
[[ -n "$public" && "$public" == "$(openssl x509 -in "$db.pem" -noout -pubkey)" ]] ||
  fail "Signing key and certificate do not match."
if [[ "$system" == --keys-only ]]; then exit 0; fi

esp="$root/boot"
findmnt --mountpoint "$esp" --types vfat --options rw --noheadings >/dev/null ||
  fail "Mount the writable EFI partition at $esp."
# Allow space for the candidate kernel, initrd and boot manager before old files are removed.
needed=$(( $(stat -Lc %s "$system/kernel") + $(stat -Lc %s "$system/initrd") + 16*1024*1024 ))
available=$(df --output=avail -B1 "$esp" | tail -1)
(( available >= needed )) || fail "Insufficient EFI space. Need at least $needed bytes free."

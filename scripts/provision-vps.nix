{ pkgs, nixos-anywhere, source, disks }:
assert builtins.attrNames disks == [ "main" ];
pkgs.writeShellApplication {
  name = "ahimsa-vps";
  runtimeInputs = [ nixos-anywhere pkgs.nix pkgs.openssh pkgs.coreutils pkgs.gitMinimal ];
  text = ''
    # Use the exact flake snapshot that built this command for every phase.
    source=${source}
    config="path:$source#nixosConfigurations.ahimsa-vps.config"
    disk=${pkgs.lib.escapeShellArg disks.main.device}

    usage() {
      cat <<'EOF'
    Usage: nix run .#ahimsa-vps -- --dry-run | --vm-test
           nix run .#ahimsa-vps -- --install IPV4 --wipe DEVICE --vpn-config FILE [--no-reboot]

    Only --install contacts a target. It erases the selected disk on a fresh
    VPS booted from the NixOS installer. Never use it for updates.
    EOF
    }

    fail() { echo "$*" >&2; exit 2; }
    case ''${1:-} in
      -h|--help) usage; exit 0 ;;
      --vm-test|--dry-run)
        [[ $# == 1 ]] || fail "Local checks take no target or other arguments."
        if [[ $1 == --vm-test ]]; then
          exec nixos-anywhere --flake "$config" --vm-test
        fi
        ;;
      --install)
        [[ ($# == 6 || ($# == 7 && $7 == --no-reboot)) && $3 == --wipe && $5 == --vpn-config ]] ||
          { usage >&2; exit 2; }
        [[ $2 =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ && $2 != 127.* && $2 != 0.* ]] ||
          fail "Specify the new VPS IPv4 address."
        IFS=. read -ra octets <<< "$2"
        for octet in "''${octets[@]}"; do
          [[ $octet != 0?* && $octet -le 255 ]] || fail "Invalid IPv4 address."
        done
        target=root@$2
        read -r production _ < "$source/config/vps-known-hosts"
        [[ $2 != "$production" ]] || fail "Refusing the production VPS."
        [[ -f $6 && -s $6 && -r $6 ]] || fail "Missing or unreadable VPN profile."
        vpn=$(realpath -- "$6")
        if repo=$(git rev-parse --show-toplevel 2>/dev/null) && [[ $vpn == "$repo/"* ]]; then
          fail "Keep the VPN profile outside the repository."
        fi
        ;;
      *) usage >&2; exit 2 ;;
    esac

    [[ $disk =~ ^/dev/(sd|vd)[a-z]$ ]] || fail "Expected a whole SCSI or VirtIO disk."
    echo "Plan for ahimsa-vps — erase $disk, install NixOS with Disko, enable root SSH for"
    ssh-keygen -lf "$source/config/vps-admin-key.pub"
    if [[ $1 == --dry-run ]]; then
      echo "Dry run only. No SSH connection or disk changes."
      exec nix build --no-update-lock-file --dry-run --no-link \
        "$config.system.build.diskoScript" "$config.system.build.toplevel"
    fi

    [[ $4 == "$disk" ]] || fail "Wipe confirmation must match the Disko device ($disk)."
    # Require the same agent key for bootstrap and first login. Only the live ISO
    # is eligible, and even there the entire disk must be unused.
    if ! ssh -o StrictHostKeyChecking=yes -o BatchMode=yes -o IdentitiesOnly=yes \
      -i "$source/config/vps-admin-key.pub" "$target" bash -s -- "$disk" <<'CHECK'
    set -eu
    source /etc/os-release
    [[ $ID == nixos && $VARIANT_ID == installer && -d /sys/firmware/efi ]]
    [[ $(lsblk -dnro TYPE "$1") == disk ]]
    mounts=$(lsblk -nro MOUNTPOINTS "$1")
    [[ -z $mounts ]]
    CHECK
    then
      fail "Check the SSH key, UEFI installer and unused disk on $target."
    fi

    files=$(mktemp -d)
    trap 'rm -rf -- "$files"' EXIT
    install -d -m700 "$files/var/lib/private"
    install -Dm600 -- "$vpn" "$files/var/lib/private/proton-vpn/finland.conf"
    phases=disko,install,reboot
    if [[ ''${7:-} == --no-reboot ]]; then phases=disko,install; fi
    nixos-anywhere --flake "$config" --target-host "$target" --phases "$phases" --build-on local \
      --copy-host-keys --extra-files "$files"
  '';
}

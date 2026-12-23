{ pkgs, source, disk }:
pkgs.writeShellApplication {
  name = "ahimsa";
  runtimeInputs = [ pkgs.nix pkgs.util-linux pkgs.coreutils pkgs.gnugrep ];
  text = ''
    fail() { echo "$*" >&2; exit 2; }
    disk=${pkgs.lib.escapeShellArg disk.device}
    target="path:${source}#nixosConfigurations.ahimsa.config.system.build"
    case "$*" in
      --dry-run)
        echo "Dry run: fresh install on $disk (EFI, LUKS root and LUKS swap). No writes."
        exec nix build --dry-run --no-link --no-update-lock-file "$target.diskoScript" "$target.toplevel"
        ;;
      "--install --disk $disk") ;;
      *) fail "Use --dry-run or --install --disk $disk from a NixOS live ISO." ;;
    esac
    [[ $EUID == 0 && -t 0 && -d /sys/firmware/efi && -e /iso ]] ||
      fail "Boot the UEFI NixOS installer and run as root."
    [[ $(lsblk -dnro TYPE "$disk") == disk && $(blockdev --getss "$disk") == 512 &&
       $(blockdev --getsz "$disk") == 500118192 ]] || fail "Unexpected laptop disk geometry"
    lsblk -o PATH,SIZE,MODEL,SERIAL,MOUNTPOINTS "$disk"
    check_idle() {
      [[ -z "$(lsblk -nr -o MOUNTPOINTS "$disk" | tr -d '[:space:]')" ]] ||
        fail "Mounted filesystem or active swap on $disk"
      if lsblk -nro TYPE "$disk" | grep -vEx 'disk|part'; then fail "Disk is in use"; fi
      [[ -z "$(findmnt -rn -o TARGET | grep -E '^/mnt(/|$)' || true)" ]] || fail "/mnt in use"
    }
    check_idle
    command -v nixos-install >/dev/null || fail "Missing nixos-install"
    installer=$(nix build --no-link --print-out-paths --no-update-lock-file "$target.diskoScript")
    read -r -p "All data will be erased. Type ERASE $disk to proceed: " answer
    [[ $answer == "ERASE $disk" ]] || fail "Cancelled"
    check_idle
    "$installer" --yes-wipe-all-disks
    exec nixos-install --root /mnt --flake "path:${source}#ahimsa"
  '';
}

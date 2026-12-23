{ inputs, lib, modulesPath, ... }:
let
  # Match ahimsa's usable encrypted swap to the nearest MiB. A fresh key
  # per boot lets the server restart without an interactive unlock.
  swap = {
    device = "/swapfile";
    size = 19618;
    randomEncryption = {
      enable = true;
      keySize = 512;
    };
    # Initial creation writes the full file and can exceed the device timeout.
    options = [ "nofail" "x-systemd.device-timeout=10min" ];
  };
in {
  imports = [
    inputs.disko.nixosModules.disko
    (modulesPath + "/profiles/qemu-guest.nix")
  ];

  boot.initrd.availableKernelModules = [ "ahci" "virtio_pci" "virtio_blk" "virtio_scsi" "sd_mod" ];
  boot.loader.efi.canTouchEfiVariables = false;

  swapDevices = [ swap ];
  disko.tests.extraConfig.swapDevices = lib.mkForce [ (swap // { size = 128; }) ];

  disko.devices.disk.main = {
    type = "disk";
    device = "/dev/vda";
    content = {
      type = "gpt";
      partitions = {
        ESP = {
          size = "1G";
          type = "EF00";
          content = {
            type = "filesystem";
            format = "vfat";
            mountpoint = "/boot";
            mountOptions = [ "umask=0077" ];
          };
        };
        root = {
          size = "100%";
          content = {
            type = "filesystem";
            format = "ext4";
            mountpoint = "/";
          };
        };
      };
    };
  };
}

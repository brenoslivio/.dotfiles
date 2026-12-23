{ config, inputs, lib, modulesPath, ... }:
{
  imports = [
    inputs.disko.nixosModules.disko
    (modulesPath + "/installer/scan/not-detected.nix")
  ];

  boot.initrd.availableKernelModules = [ "nvme" "xhci_pci" "ahci" "usbhid" "usb_storage" "sd_mod" ];
  boot.initrd.kernelModules = [ ];
  boot.kernelModules = [ "kvm-amd" ];
  boot.extraModulePackages = [ ];

  networking.useDHCP = lib.mkDefault true;
  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";
  hardware.cpu.amd.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;

  # Existing GPT identifiers let Disko describe the installed laptop in place.
  # The live system only uses the generated mounts and initrd mappings.
  disko.devices.disk.main = {
    type = "disk";
    device = "/dev/nvme0n1";
    content = {
      type = "gpt";
      partitions = {
        EFI = {
          priority = 1;
          type = "EF00";
          uuid = "1ea0592f-602c-4b2f-bbaf-5759766f4284";
          start = "4096s";
          size = "512M";
          label = "EFI";
          content = {
            type = "filesystem";
            format = "vfat";
            mountpoint = "/boot";
            mountOptions = [ "fmask=0077" "dmask=0077" ];
          };
        };
        root = {
          priority = 2;
          uuid = "c6d7de20-5766-4144-9218-ecba4694dbcf";
          label = "root";
          start = "1052672s";
          end = "459892530s";
          content = {
            type = "luks";
            name = "luks-2049dc63-a811-426e-9365-757ea16aa5b2";
            content = {
              type = "filesystem";
              format = "ext4";
              mountpoint = "/";
            };
          };
        };
        swap = {
          priority = 3;
          uuid = "7a64a640-1760-4230-8b54-24db025fdaf4";
          start = "459892531s";
          size = "100%";
          content = {
            type = "luks";
            name = "luks-4de7db73-acb9-40bd-8c1c-4b09c7d7f3be";
            content.type = "swap";
          };
        };
      };
    };
  };
}

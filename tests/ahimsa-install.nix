{ inputs, system }:
# Disko's disposable installation drive is 4 GiB. Keep the real GPT identifiers
# and crypt mappings, shrinking only the partitions for the test.
let
  vm = inputs.nixpkgs.lib.nixosSystem {
    inherit system;
    specialArgs = { inherit inputs; };
    modules = [
      ../hosts/ahimsa/hardware.nix
      ({ lib, ... }: {
        networking.hostName = "ahimsa";
        system.stateVersion = "24.11";
        boot.loader.systemd-boot.enable = true;
        disko.devices.disk.main.content.partitions = let
          testKey = {
            settings.keyFile = "/tmp/secret.key";
            extraFormatArgs = [ "--pbkdf" "pbkdf2" ];
          };
        in {
          root.end = lib.mkForce "6291455s";
          swap.start = lib.mkForce "6291456s";
          root.content = testKey;
          swap.content = testKey;
        };
        disko.tests.extraConfig.boot.initrd.secrets."/tmp/secret.key" =
          inputs.nixpkgs.legacyPackages.${system}.writeText "vm-key" "secretsecret";
        disko.tests.extraChecks = ''
          machine.succeed("findmnt -M / -t ext4 && findmnt -M /boot -t vfat")
          machine.succeed("test -b /dev/mapper/luks-2049dc63-a811-426e-9365-757ea16aa5b2")
          machine.wait_until_succeeds("swapon --show=NAME --noheadings | grep /dev/")
        '';
      })
    ];
  };
in vm.config.system.build.installTest

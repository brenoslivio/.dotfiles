{ inputs, system }:
let
  pkgs = inputs.nixpkgs.legacyPackages.${system};
  inherit (pkgs) lib;
in pkgs.testers.runNixOSTest {
  # Reuse upstream's OVMF image, disposable test keys and enforced UKI boot.
  imports = [ (inputs.lanzaboote + "/nix/tests/lanzaboote/basic.nix") ];
  globalTimeout = 600;
  nodes.machine = {
    imports = [
      (import ../hosts/ahimsa/secure-boot.nix { inherit inputs pkgs lib; })
    ];
    image.repart.partitions.esp.repartConfig.SizeMinBytes = lib.mkForce "512M";
  };

  testScript = lib.mkAfter ''
    with subtest("Protect signed updates and recovery"):
        check = "dotfiles-check-boot /run/current-system"
        machine.fail(check)
        machine.succeed("mkdir -p /var/lib/sbctl/keys/db")
        machine.succeed("install -m600 /var/lib/lanzaboote-test-fixture/keys/db/db.* /var/lib/sbctl/keys/db/")
        machine.succeed(check)
        machine.succeed("chmod 644 /var/lib/sbctl/keys/db/db.key")
        machine.fail(check)
  '';
}

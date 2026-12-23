{ ... }:
let
  flags = ''
    --enable-features=UseOzonePlatform
    --ozone-platform=wayland
  '';
in {
  home.file = {
    ".config/code-flags.conf".text = flags;
    ".config/obsidian-flags.conf".text = flags;
  };
}

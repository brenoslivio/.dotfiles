{ ... }:

{
  programs.fastfetch = {
    enable = true;
    package = null; # Already installed with the terminal apps in modules/default.nix.
    settings = {
      display.color = {
        title = "#DE0BE6";
        keys = "#DC47CD";
        separator = "#D891ED";
        output = "#F6EDF8";
      };
      logo = {
        type = "file";
        source = "${../../assets/icons/nixos-hand-braille-detailed.txt}";
        color = {
          "1" = "#CE99F8";
          "2" = "#DC47CD";
        };
        padding.right = 3;
      };
      modules = [
        "title" "separator" "os" "host" "kernel" "uptime" "packages" "shell"
        "de" "wm" "localip" "break" "colors"
      ];
    };
  };
}

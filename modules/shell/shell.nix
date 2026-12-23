{ config, lib, pkgs, ... }:

let
  updater = import ../../scripts/updater-package.nix { inherit pkgs; };
  wordmark = lib.splitString "\n" (lib.removeSuffix "\n" (builtins.readFile ./intro.txt));
  inherit (config.programs.fastfetch.settings) logo;
  greeting = source: rows: pkgs.writeText "fish-greeting-${toString rows}.jsonc" (builtins.toJSON {
    logo = logo // { inherit source; };
    modules = lib.replicate (builtins.div (rows - builtins.length wordmark) 2) "break" ++ map (line: {
      type = "custom";
      format = line;
      outputColor = "#CE99F8";
    }) wordmark;
  });
in
{
  home.packages = [ updater ];
  programs.fish = {
    enable = true;
    interactiveShellInit = ''
      set fish_greeting
      if isatty stdout; and test "$COLUMNS" -ge 12; and test "$LINES" -ge 11
        set -l options
        set -l room $COLUMNS
        if test "$COLUMNS" -ge 50
          # Reserve the 35-column wordmark and three columns of padding.
          set room (math "$COLUMNS - 38")
        else
          set -a options --structure break --logo-padding-right 0
        end

        # Leave a spare column to avoid wrapping, and two rows for the prompt.
        set -l greeting
        set -l asciiHand
        if test "$room" -ge 16; and test "$LINES" -ge 14
          set greeting ${greeting logo.source 12}
          set asciiHand ${../../assets/icons/nixos-hand.txt}
        else if test "$room" -ge 14; and test "$LINES" -ge 13
          set greeting ${greeting "${../../assets/icons/nixos-hand-braille-standard.txt}" 11}
          set asciiHand ${../../assets/icons/nixos-hand-standard.txt}
        else
          set greeting ${greeting "${../../assets/icons/nixos-hand-braille-compact.txt}" 9}
          set asciiHand ${../../assets/icons/nixos-hand-compact.txt}
        end
        set -l encoding (string match -r -m1 '.+' $LC_ALL $LC_CTYPE $LANG)
        if contains -- "$TERM" dumb linux; or not string match -qri 'utf-?8' "$encoding"
          set -a options --file $asciiHand
        end
        if test "$TERM" = dumb; or test "$TERM" = linux; or set -q NO_COLOR
          set -a options --pipe true
        end
        ${pkgs.fastfetch}/bin/fastfetch --config $greeting $options
      end
    '';
    functions = {
      __dotfiles_repo = {
        description = "Resolve and validate the dotfiles repository";
        body = ''
          set -l repo "$HOME/.dotfiles"
          if set -q DOTFILES_REPO
            set repo "$DOTFILES_REPO"
          end

          if not test -f "$repo/flake.nix"
            echo "Dotfiles flake not found at $repo" >&2
            return 1
          end

          echo "$repo"
        '';
      };

      up = {
        description = "Review and activate the latest CI-tested system";
        body = ''
          ${updater}/bin/dotfiles-update up; or return 1
          ${pkgs.starship}/bin/starship init fish | source
        '';
      };
      home = {
        description = "Activate the CI-tested standalone Home Manager environment";
        body = "${updater}/bin/dotfiles-update home";
      };
      up-vps = {
        description = "Review and deploy the CI-tested VPS over SSH";
        body = "${updater}/bin/dotfiles-update up-vps";
      };
      up-vps-status = {
        description = "Inspect the VPS pending, active, and boot-default systems";
        body = "${updater}/bin/dotfiles-update status-vps";
      };
      up-vps-confirm = {
        description = "Verify and confirm a VPS update after reboot";
        body = "${updater}/bin/dotfiles-update confirm-vps";
      };
      rollback-vps = {
        description = "Recover the VPS using its previous protected system";
        body = "${updater}/bin/dotfiles-update rollback-vps";
      };
      flake-update = {
        description = "Update inputs on a clean proposal branch";
        body = ''
          set -l repo (__dotfiles_repo); or return 1
          ${pkgs.bash}/bin/bash "$repo/scripts/propose-update.sh"
        '';
      };
      rollback = {
        description = "Restore the previous NixOS generation offline";
        body = "${updater}/bin/dotfiles-update rollback";
      };
      rollback-good = {
        description = "Restore the protected known-good system offline";
        body = "${updater}/bin/dotfiles-update rollback-good";
      };
      dotfiles-status = {
        description = "Show pending, active, and next-boot systems";
        body = "${updater}/bin/dotfiles-update status";
      };
      dotfiles-mark-good = {
        description = "Protect the active system after hardware verification";
        body = "${updater}/bin/dotfiles-update mark-good";
      };
      dotfiles-check = {
        description = "Run shared local and CI checks (optional: quick)";
        body = ''
          set -l repo (__dotfiles_repo); or return 1
          ${pkgs.bash}/bin/bash "$repo/scripts/check.sh" $argv
        '';
      };
    };
  };

  programs.starship.enable = true;

  programs.bash = {
    enable = true;
    initExtra = ''
      if [[ $(${pkgs.procps}/bin/ps --no-header --pid=$PPID --format=comm) != "fish" && -z ''${BASH_EXECUTION_STRING} ]]
      then
        shopt -q login_shell && LOGIN_OPTION='--login' || LOGIN_OPTION=""
        exec ${pkgs.fish}/bin/fish $LOGIN_OPTION
      fi
    '';
  };
}

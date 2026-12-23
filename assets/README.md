# Visual assets

These files are installed by Home Manager under
`~/.local/share/dotfiles/assets` so the desktop does not depend on files from
`~/Pictures`.

## Inventory

- `icons/nixos.svg`: Compact NixOS Hand used by the desktop panel.
- `icons/nixos-hand.svg`: Full-resolution NixOS Hand.
- Fastfetch and Fish use the pre-rendered Chafa Braille hand in `icons/nixos-hand-braille-detailed.txt`. Fish selects the standard or compact version for smaller terminals. Fastfetch uses `$1` for lavender and `$2` for magenta. Both colors apply to the foreground only.
- Fish falls back to the matching ASCII hand on Linux consoles, dumb terminals and non-UTF-8 locales. To use this fallback manually, run `fastfetch --file ~/.local/share/dotfiles/assets/icons/nixos-hand.txt`.
- `wallpapers/purple-neon-lights.jpg`: Hyprlock background.
- `wallpapers/magical-mystical-landscape.jpg`: Hyprpaper wallpaper.
- `photos/lockscreen-profile.jpg`: personal lock-screen profile image.

JPEG EXIF, XMP, IPTC, comment, and location metadata were removed before the
files were added here. Redistribution terms for third-party artwork should be
verified before making this repository public. The profile photograph is
personal and should only be published intentionally.

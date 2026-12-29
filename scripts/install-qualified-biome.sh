#!/usr/bin/env bash
# Select and verify the public Biome release asset without GitHub API calls.
set -euo pipefail

if [[ $# != 3 && $# != 4 ]]; then
  echo "Usage: $0 select <version> <architecture> | install <version> <architecture> <directory>" >&2
  exit 2
fi

operation=$1
version=$2
architecture=$3
case "$version:$architecture" in
2.6.9:X64)
  asset=biome-linux-x64
  digest=5409e32eb17b47e0d1d9bbf213b749eba1f9c35d8b18fbd2ee55971157918a57
  ;;
2.6.9:ARM64)
  asset=biome-linux-arm64
  digest=df2dc6a7c8c0d094512e96e03318154d7412d7b405bc34dcf09a4508357cfdee
  ;;
*)
  echo "Unsupported qualified Biome selection: Linux/$architecture version $version" >&2
  exit 2
  ;;
esac

if [[ "$operation" == select && $# == 3 ]]; then
  printf 'cache_key=xcsh-biome-cli-v1-Linux-%s-%s-%s\n' "$architecture" "$version" "$digest"
  exit 0
fi
if [[ "$operation" != install || $# != 4 || -z $4 ]]; then
  exit 2
fi

directory=$4
binary="$directory/biome"
[[ ! -L "$directory" ]]
install -d -m 0700 "$directory"
verify() {
  local actual
  [[ -f "$1" && ! -L "$1" ]] || return 1
  actual=$(sha256sum <"$1") || return 1
  [[ "${actual%% *}" == "$digest" ]]
}
if verify "$binary"; then
  echo "Verified cached Biome $version ($asset)."
else
  if [[ -e "$binary" || -L "$binary" ]]; then
    echo "Ignoring cached Biome with an invalid checksum." >&2
  fi
  partial=$(mktemp "$directory/.biome.XXXXXXXX")
  trap 'rm -f -- "$partial"' EXIT
  url="https://github.com/biomejs/biome/releases/download/%40biomejs%2Fbiome%40$version/$asset"
  curl --fail --silent --show-error --location --retry 2 --connect-timeout 20 --max-time 120 "$url" --output "$partial"
  if ! verify "$partial"; then
    echo "Biome release checksum mismatch for $asset." >&2
    exit 1
  fi
  mv -fT -- "$partial" "$binary"
  echo "Verified downloaded Biome $version ($asset)."
fi
chmod 0755 "$binary"

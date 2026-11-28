#!/usr/bin/env bash
set -euo pipefail

if ! command -v pkg >/dev/null 2>&1 || [[ -z ${PREFIX:-} ]]; then
    printf 'Open Termux on your phone, then run this installer there with bash.\n' >&2
    exit 1
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
project_dir=$(cd -- "$script_dir/.." && pwd -P)
termux_home=$(cd -- "$HOME" && pwd -P)

if [[ ! -f "$project_dir/app.py" || ! -f "$project_dir/requirements.txt" || ! -f "$project_dir/index.html" || ! -d "$project_dir/static" || ! -f "$script_dir/start.sh" ]]; then
    printf 'Extract the entire ClipPocket archive before running its installer.\n' >&2
    exit 1
fi

if [[ $project_dir != "$termux_home" && $project_dir != "$termux_home/"* ]]; then
    install_dir="$termux_home/clippocket"
    if ! mkdir -- "$install_dir"; then
        printf 'Use the existing install at %s or extract the archive into a new folder under Termux home.\n' "$install_dir" >&2
        exit 1
    fi
    cp -- "$project_dir/app.py" "$project_dir/index.html" "$project_dir/requirements.txt" "$install_dir/"
    cp -R -- "$project_dir/static" "$script_dir" "$install_dir/"
    project_dir=$install_dir
fi

packages=(python python-pip ffmpeg)
if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 22 ? 1 : 0)' >/dev/null 2>&1; then
    packages+=(nodejs-lts)
fi
pkg update -y
pkg install -y "${packages[@]}"

venv="$project_dir/.venv"
# Termux provides pip as its own package and builds Python without ensurepip.
python -m venv --without-pip "$venv"

android_requirements=$(mktemp)
trap 'rm -f -- "$android_requirements"' EXIT
# Keep the core yt-dlp and its local JavaScript bundle. The standard extras
# include optional native packages that can require Android build toolchains.
sed 's/^yt-dlp\[default\]==/yt-dlp==/' "$project_dir/requirements.txt" > "$android_requirements"
printf '\nyt-dlp-ejs==0.8.0\n' >> "$android_requirements"
python -m pip --python "$venv/bin/python" install --disable-pip-version-check --no-cache-dir -r "$android_requirements"
python -m pip --python "$venv/bin/python" check
rm -f -- "$android_requirements"
trap - EXIT

exec bash "$project_dir/android/start.sh"

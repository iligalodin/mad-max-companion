#!/usr/bin/env python3
"""Build the x64 DirectInput proxy; installing it requires a game restart."""
import argparse
import shutil
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zig', default=shutil.which('zig') or str(Path.home() / '.local/opt/zig-x86_64-linux-0.15.1/zig'))
    parser.add_argument('--out', default='dinput8.dll')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    sources = ['gps_input.c', 'vendor/minhook/src/buffer.c', 'vendor/minhook/src/hook.c',
               'vendor/minhook/src/trampoline.c', 'vendor/minhook/src/hde/hde64.c']
    subprocess.run([args.zig, 'cc', '-target', 'x86_64-windows-gnu', '-shared', '-O2', '-Wall', '-Wextra',
                    '-Werror', '-I' + str(root / 'vendor/minhook/include'),
                    *(str(root / source) for source in sources), '-ladvapi32', '-o', str(Path(args.out).resolve())],
                   check=True)


if __name__ == '__main__':
    main()

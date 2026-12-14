# pkgbuilds

My personal Arch Linux PKGBUILDs (aarch64 only). This repository also works as
a [paru](https://github.com/Morganamilo/paru) PKGBUILD repository.

## Packages

- `ilspy`: .NET assembly browser and decompiler (Avalonia GUI and `ilspycmd`), built from source.
- `wemeet-16k-page`: Tencent Meeting, patched to run on 16K-page aarch64 kernels.
- `xwayland-satellite-pr452`: Xwayland outside your Wayland with PR #452 (mixed DPI) and PR #548 (cursor fix).

## Usage

Add the repository to `~/.config/paru/paru.conf`:

```ini
[pkgbuilds]
Url = https://github.com/ParaN3xus/pkgbuilds.git
```

Then refresh it and install packages:

```sh
paru -Sya --pkgbuilds
paru -S ilspy
```

## License

MIT, see [LICENSE](LICENSE).

## Acknowledgements

CI, version bump and AUR deployment workflows adapted from
[jmelahman/PKGBUILDs-template](https://github.com/jmelahman/PKGBUILDs-template) (MIT).

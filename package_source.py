"""Bundle the application, docs and tests without local dependencies or settings."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
PATTERNS = (
    "*.py",
    "install*.sh",
    "lumapin.svg",
    "README.md",
    "README.zh-CN.md",
    "docs/guide.md",
    "docs/install.md",
    "docs/images/*.png",
    "shell/extension.js",
    "shell/metadata.json",
)


def package():
    target = ROOT.parent / "LumaPin-source.zip"
    with TemporaryDirectory(dir=target.parent) as folder:
        archive = Path(folder) / target.name
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            for pattern in PATTERNS:
                files = sorted(ROOT.glob(pattern))
                if not files:
                    raise FileNotFoundError(pattern)
                for path in files:
                    bundle.write(path, path.relative_to(ROOT))
        with ZipFile(archive) as bundle:
            corrupt = bundle.testzip()
            if corrupt:
                raise ValueError(corrupt)
        archive.replace(target)
    return target


if __name__ == "__main__":
    print(package())

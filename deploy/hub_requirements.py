"""Select the Python 3.13 Linux hub dependencies from the application lock."""

import tomllib
from pathlib import Path

HUB = {"psycopg", "psycopg-binary", "pillow", "mutagen"}


def requirements(path):
    with path.open("rb") as stream:
        packages = tomllib.load(stream)["package"]
    selected = [pkg for pkg in packages if pkg["name"] in HUB]
    if sorted(pkg["name"] for pkg in selected) != sorted(HUB):
        raise ValueError("Review missing or ambiguous hub lock entries")
    for package in selected:
        hashes = ["--hash=" + wheel["hash"] for wheel in package["wheels"]]
        if not hashes:
            raise ValueError("Expected hub wheels")
        yield " ".join([package["name"] + "==" + package["version"], *hashes])


if __name__ == "__main__":
    print(*requirements(Path("uv.lock")), sep="\n")

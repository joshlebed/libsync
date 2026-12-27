"""Create private slskd configuration once, outside the checkout, as the store owner."""

import getpass
import json
import os
import secrets
import sys
from pathlib import Path


def setup(store, username, password):
    if not username or not password or not store.is_dir():
        raise SystemExit("A private hub store and dedicated Soulseek account are required.")
    os.umask(0o077)
    root = store / "soulseek"
    root.mkdir(mode=0o700)
    (root / "app").mkdir(mode=0o700)
    (root / "app" / "downloads").mkdir(mode=0o700)
    key = secrets.token_hex(32)
    # JSON scalars are valid YAML, including credentials with spaces and punctuation.
    config = f"""soulseek:
  username: {json.dumps(username)}
  password: {json.dumps(password)}
web:
  authentication:
    username: libsync
    password: "{secrets.token_hex(32)}"
    api_keys:
      library:
        key: "{key}"
        role: ReadWrite
shares:
  directories: []
transfers:
  download:
    destination:
      subdirectory: '{{}}'
"""
    (root / "settings.yml").write_text(config, encoding="utf-8")
    (root / "api-key").write_text(key, encoding="ascii")


if __name__ == "__main__":
    if sys.stdin.isatty():
        setup(Path(sys.argv[1]), input("Dedicated account: "), getpass.getpass())
    else:
        setup(Path(sys.argv[1]), *json.load(sys.stdin))

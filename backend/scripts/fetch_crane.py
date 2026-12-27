"""Downloads crane for both architectures, so servers without internet can get it from this app.

Used while building the image: `python scripts/fetch_crane.py`. Writes to $CRANE_BUNDLE_DIR (/opt/crane).
A download that fails is only reported: without the copy, just the offline install is unavailable.
A wrong checksum stops the build.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.services.crane_service import BUNDLE_DIR, SHA256, URL, archive_name


def main() -> None:
    BUNDLE_DIR.mkdir(parents=True, exist_ok=True)
    for arch, expected in SHA256.items():
        target = BUNDLE_DIR / archive_name(arch)
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            continue
        try:
            with urllib.request.urlopen(URL + target.name, timeout=60) as response:
                data = response.read()
        except OSError as exc:
            print(f"warning: {target.name} was not downloaded: {exc}", file=sys.stderr)
            continue
        if hashlib.sha256(data).hexdigest() != expected:
            sys.exit(f"{target.name}: the checksum does not match")
        target.write_bytes(data)
        print(f"{target} ({len(data) // 1024} KB)")


if __name__ == "__main__":
    main()

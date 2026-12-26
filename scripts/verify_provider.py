"""默认离线，在线只发送固定合成内容。"""

import argparse
import json

from labmate.config import Settings
from labmate.providers.diagnostics import diagnose

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-synthetic-live", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            diagnose(
                Settings.load() if args.confirm_synthetic_live else None,
                confirmed=args.confirm_synthetic_live,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )

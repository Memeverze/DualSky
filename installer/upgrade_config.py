"""Installer-only config migration: preserve all settings, back up before changing decoder path."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import time


def activate(config_path: Path) -> str:
    config_path = config_path.resolve()
    cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict):
        raise ValueError("Configuration must be an object")
    old = cfg.get("decoder_exe")
    if not isinstance(old, str) or old.replace("\\", "/").lower() != "decoder/dump1090.exe":
        return "Existing custom or already-upgraded decoder selection preserved."
    new = config_path.parent / "decoder" / "dump1090-dualsky.exe"
    if not new.is_file():
        raise FileNotFoundError(new)
    fd, backup_name = tempfile.mkstemp(prefix=f"config.before-decoder-{time.strftime('%Y%m%d-%H%M%S')}-",
                                       suffix=".json", dir=config_path.parent)
    os.close(fd)
    backup = Path(backup_name)
    shutil.copy2(config_path, backup)
    cfg["decoder_exe"] = "decoder/dump1090-dualsky.exe"
    fd, temp_name = tempfile.mkstemp(prefix=".config-installer-", suffix=".tmp", dir=config_path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, config_path)
    finally:
        temp.unlink(missing_ok=True)
    return f"Activated experimental decoder; previous config backed up to {backup.name}"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("config", type=Path)
    args = p.parse_args()
    print(activate(args.config))


if __name__ == "__main__":
    main()

import logging

from _suite import _cfg, _write, check, tmp

# isort: split
import backup as bp

# ---- an app declares the folders of its runtime data to be copied whole ----
kw_root = tmp / "keep-whole"
kw_cfg = _cfg(kw_root, source_root=kw_root / "fleet")
media = kw_cfg.runtime_data_src / "archivist" / "archive" / "media"
for name in ("ab/clip.mp4", "ab/session.log", "build/scan.bin", "cd/upload.db", "cd/upload.db-wal"):
    _write(media / name, "not a live database")
_write(media.parent / "raw" / "page.json", "{}")
_write(media.parent / "writer.lock")
_write(kw_cfg.runtime_data_src / "archivist" / "app.log")
_write(kw_cfg.runtime_data_src / "other" / "archive" / "media" / "clip.mp4")
declared = _write(kw_cfg.source_root / "archivist" / ".fleet.toml",
                  '[backup]\nkeep_whole = ["archive/media", "media/"]\n')


def _select() -> bp.Selection:
    with bp.runtime_data_staging() as staging:
        return bp.select_runtime_data(kw_cfg, staging)


kw_sel = _select()
check({rel for _, rel, _ in kw_sel.files} == {
    "archivist/archive/media/ab/clip.mp4", "archivist/archive/media/ab/session.log",
    "archivist/archive/media/build/scan.bin", "archivist/archive/media/cd/upload.db",
    "archivist/archive/media/cd/upload.db-wal", "archivist/archive/raw/page.json",
}, f"keep_whole: a declared folder is copied whole and nothing beside it changes, got {kw_sel.files}")
check(not kw_sel.errors, f"keep_whole: a kept file with a database ending is not opened as one, got {kw_sel.errors}")

# ---- the run names each folder of that app with what landed in it ----
lines: list = []
handler = logging.Handler()
handler.emit = lambda record: lines.append(record.getMessage())
bp.logger.addHandler(handler)
level = bp.logger.level
bp.logger.setLevel(logging.INFO)
try:
    kw_run = bp.run_leg(bp.RUNTIME_DATA_LEG, {bp.RUNTIME_DATA_GROUP: kw_sel}, kw_cfg.runtime_data_src,
                        kw_cfg.runtime_data_dest, kw_cfg, "2026-08-11", False)
    bp.report(kw_run)
finally:
    bp.logger.removeHandler(handler)
    bp.logger.setLevel(level)
listed = {item["path"]: item["files"] for item in kw_run["groups"][bp.RUNTIME_DATA_GROUP]["listed"]}
check(listed == {"archivist/archive": 6, "archivist/archive/media": 5, "archivist/media": 0},
      f"keep_whole: the manifest lists the app's folders, an absent one as empty, got {listed}")
check(any("archivist/archive/media: 5 files" in line for line in lines),
      f"keep_whole: the run report names the kept folder, got {lines}")

# ---- a declaration that cannot be read is a failure, never "nothing declared" ----
for broken in ("[backup\n", '[backup]\nkeep_whole = "media"\n', '[backup]\nkeep_whole = ["../other"]\n'):
    declared.write_text(broken, encoding="utf-8")
    check(any("archivist" in error for error in _select().errors),
          f"keep_whole: a broken declaration fails the group: {broken!r}")

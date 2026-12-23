"""Offline-safe backup and restore to a NEW directory. Never replaces existing data."""

import argparse
import json
import shutil
import sqlite3
from pathlib import Path
from uuid import UUID

from webapp.backend.assets import IMAGE_EXTENSIONS
from webapp.backend.database import MIGRATIONS
from webapp.backend.legacy import file_hash, sources


def readonly(path: Path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("数据库文件不存在或为符号链接")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    conn.execute("PRAGMA query_only=ON")
    return conn


def asset_paths(db: Path) -> list[tuple[str, str, str, str]]:
    conn = readonly(db)
    try:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("数据库完整性检查失败")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("数据库外键检查失败")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if not 2 <= version <= len(MIGRATIONS):
            raise ValueError("不支持的数据库版本")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(assets)")}
        media_column = "media_type" if "media_type" in columns else "'image/png'"
        rows = conn.execute(f"SELECT owner_id, id, sha256, {media_column} FROM assets ORDER BY owner_id,id").fetchall()
        for owner, asset, sha, media_type in rows:
            if (str(UUID(owner)) != owner or str(UUID(asset)) != asset or len(sha) != 64
                    or media_type not in IMAGE_EXTENSIONS):
                raise ValueError("资产索引无效")
        return rows
    finally:
        conn.close()


def checked_file(root: Path, relative: Path) -> Path:
    path = root / relative
    if any(p.is_symlink() for p in (path, *path.parents) if p != root.parent):
        raise ValueError("备份路径包含符号链接")
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("文件缺失或路径无效")
    return path


def new_destination(destination: Path, *protected: Path) -> Path:
    if destination.exists() or destination.is_symlink():
        raise ValueError("目标目录已存在，请选择一个新目录")
    destination = destination.resolve()
    for p in (*protected, *sources()):
        p = p.resolve()
        if destination.is_relative_to(p) or p.is_relative_to(destination):
            raise ValueError("目标目录与源数据目录重叠")
    return destination


def copy_verified(source: Path, destination: Path, sha: str):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    if file_hash(destination) != sha:
        raise ValueError("图片校验失败")


def backup(data_dir: Path, destination: Path) -> dict:
    data_dir = data_dir.resolve()
    destination = new_destination(destination, data_dir)
    source_db = checked_file(data_dir, Path("accounts.sqlite3"))
    destination.mkdir(parents=True, exist_ok=False)
    target_db = destination / "accounts.sqlite3"
    with target_db.open("xb"):
        pass
    src, dst = readonly(source_db), sqlite3.connect(target_db)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
        src.close()
    rows = asset_paths(target_db)
    for owner, asset, sha, media_type in rows:
        relative = Path("assets") / owner / (asset + IMAGE_EXTENSIONS[media_type])
        copy_verified(checked_file(data_dir, relative), destination / relative, sha)
    manifest = {"format": 1, "database_sha256": file_hash(target_db),
                "assets": [{"owner": o, "id": a, "sha256": s} for o, a, s, _ in rows]}
    with (destination / "manifest.json").open("x", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return {"assets": len(rows), "database_sha256": manifest["database_sha256"]}


def verify(source: Path) -> list[tuple[str, str, str, str]]:
    source = source.resolve()
    manifest = json.loads(checked_file(source, Path("manifest.json")).read_text(encoding="utf-8"))
    if manifest.get("format") != 1:
        raise ValueError("不支持的备份格式")
    db = checked_file(source, Path("accounts.sqlite3"))
    for suffix in ("-wal", "-journal"):
        sidecar = db.with_name(db.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError("备份数据库存在未合并的日志文件")
    if file_hash(db) != manifest.get("database_sha256"):
        raise ValueError("数据库校验失败")
    rows = asset_paths(db)
    expected = [{"owner": o, "id": a, "sha256": s} for o, a, s, _ in rows]
    if expected != manifest.get("assets"):
        raise ValueError("资产数量或索引不匹配")
    for owner, asset, sha, media_type in rows:
        if file_hash(checked_file(source, Path("assets") / owner / (asset + IMAGE_EXTENSIONS[media_type]))) != sha:
            raise ValueError("图片校验失败")
    return rows


def restore(source: Path, destination: Path) -> dict:
    source = source.resolve()
    destination = new_destination(destination, source)
    rows = verify(source)
    manifest = json.loads(checked_file(source, Path("manifest.json")).read_text(encoding="utf-8"))
    destination.mkdir(parents=True, exist_ok=False)
    db = checked_file(source, Path("accounts.sqlite3"))
    copy_verified(db, destination / "accounts.sqlite3", manifest["database_sha256"])
    for owner, asset, sha, media_type in rows:
        relative = Path("assets") / owner / (asset + IMAGE_EXTENSIONS[media_type])
        copy_verified(checked_file(source, relative), destination / relative, sha)
    asset_paths(destination / "accounts.sqlite3")
    # Restored sessions must not remain valid in the recovered deployment.
    with sqlite3.connect(destination / "accounts.sqlite3") as conn:
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM login_attempts")
    conn.close()
    return {"assets": len(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--data-dir", type=Path, required=True)
    b.add_argument("--destination", type=Path, required=True)
    v = sub.add_parser("verify")
    v.add_argument("--source", type=Path, required=True)
    r = sub.add_parser("restore")
    r.add_argument("--source", type=Path, required=True)
    r.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = (backup(args.data_dir, args.destination) if args.command == "backup" else
                  restore(args.source, args.destination) if args.command == "restore" else
                  {"assets": len(verify(args.source))})
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
        parser.exit(1, f"操作失败，未覆盖现有目录。请检查输入和未完成的目标目录。{exc}\n")


if __name__ == "__main__":
    main()

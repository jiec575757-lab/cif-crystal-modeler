#!/usr/bin/env python3
"""将上传包副本中的 CIF 路径迁移到当前目录，不修改工作站原数据库。"""
from pathlib import Path
import argparse
import sqlite3


def prepare(database_dir):
    root = Path(database_dir).expanduser().resolve()
    database = root / 'structures.sqlite'
    if not database.is_file():
        raise FileNotFoundError(database)
    with sqlite3.connect(database) as connection:
        rows = connection.execute('SELECT material_id,raw_cif,standard_cif FROM structures').fetchall()
        updates = []
        for identifier, raw, standard in rows:
            paths = []
            for folder, value in [('cif_raw', raw), ('cif_standard', standard)]:
                path = root / folder / Path(value).name
                if not path.is_file() or path.is_symlink():
                    raise FileNotFoundError(f'{identifier}: {path}')
                paths.append(str(path))
            if (raw, standard) != tuple(paths):
                updates.append((*paths, identifier))
        if updates:
            backup = root / 'structures.before_path_migration.sqlite'
            if not backup.exists():
                with sqlite3.connect(backup) as destination:
                    connection.backup(destination)
            connection.executemany(
                'UPDATE structures SET raw_cif=?,standard_cif=? WHERE material_id=?', updates)
        if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise RuntimeError('SQLite quick_check failed')
    print(f'结构库记录：{len(rows)}；迁移路径记录：{len(updates)}；全部 CIF 文件存在。')
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database-dir', type=Path,
                        default=Path(__file__).resolve().parents[1] / 'app/database')
    args = parser.parse_args()
    prepare(args.database_dir)


if __name__ == '__main__':
    main()

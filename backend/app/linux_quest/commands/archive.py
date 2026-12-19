"""tar (가상 아카이브). 실제 압축 대신 항목 목록을 노드에 저장한다."""
from __future__ import annotations

from datetime import timedelta

from ..environment import BASE_TIME
from ..vfs import FsError, Node, can, mode_string, parent_of
from . import command

TAR_PLACEHOLDER = "\x00PLAYMATE-VIRTUAL-TAR\x00"


def _parse(args: list[str]):
    flags: set[str] = set()
    archive = None
    directory = None
    operands: list[str] = []
    items = list(args)
    if items and not items[0].startswith("-") and set(items[0]) <= set("cxtvzfC"):
        bundle = items.pop(0)
        items = ["-" + bundle] + items
    i = 0
    while i < len(items):
        arg = items[i]
        if arg in ("--create", "--extract", "--list", "--verbose", "--gzip", "--file", "--directory"):
            arg = {"--create": "-c", "--extract": "-x", "--list": "-t", "--verbose": "-v", "--gzip": "-z",
                   "--file": "-f", "--directory": "-C"}[arg]
        if arg.startswith("-") and len(arg) > 1:
            for j, ch in enumerate(arg[1:]):
                if ch not in "cxtvzfC":
                    raise ValueError(f"tar: invalid option -- '{ch}'\nTry 'tar --help' for more information.")
                if ch in "fC":
                    rest = arg[j + 2:]
                    if rest:
                        value = rest
                    else:
                        i += 1
                        if i >= len(items):
                            raise ValueError(f"tar: option requires an argument -- '{ch}'")
                        value = items[i]
                    if ch == "f":
                        archive = value
                    else:
                        directory = value
                    break
                flags.add(ch)
            i += 1
            continue
        operands.append(arg)
        i += 1
    return flags, archive, directory, operands


def _ensure_dirs(fs, path: str, shown: str):
    built = ""
    for part in [p for p in path.split("/") if p]:
        built += "/" + part
        node = fs.lookup(built)
        if node is None:
            fs.create(built, "dir", cmd="tar", shown=shown)
        elif not node.is_dir:
            raise FsError(f"tar: {shown}: Cannot open: Not a directory", "not_a_directory")


@command("tar", "파일을 (가상) 아카이브로 묶거나 풀고 내용을 확인합니다.", "tar -czvf 아카이브.tar.gz 대상... | -xzvf 아카이브 [-C 경로] | -tzvf 아카이브",
         options=[("-c", "아카이브 생성"), ("-x", "아카이브 풀기"), ("-t", "아카이브 내용 목록"), ("-v", "처리 파일 표시"),
                  ("-z", "gzip 압축(가상)"), ("-f 파일", "아카이브 파일 이름(필수)"), ("-C 경로", "풀 위치 지정")],
         examples=["tar -czvf backup.tar.gz project", "tar -tzvf backup.tar.gz", "tar -xzvf backup.tar.gz -C restore"],
         category="압축")
def cmd_tar(ctx):
    try:
        flags, archive_raw, directory, operands = _parse(ctx.args)
    except ValueError as exc:
        return ctx.error(str(exc), "invalid_option", 2)
    modes = flags & {"c", "x", "t"}
    if len(modes) != 1:
        return ctx.error("tar: You must specify one of the '-Acdtrux', '--delete' or '--test-label' options\n"
                         "Try 'tar --help' for more information.", "missing_operand", 2)
    if not archive_raw:
        return ctx.error("tar: Refusing to read archive contents from terminal (missing -f option?)\n"
                         "tar: Error is not recoverable: exiting now", "missing_operand", 2)
    fs = ctx.env.fs
    archive_path = ctx.path(archive_raw)
    verbose = "v" in flags
    if "c" in modes:
        if not operands:
            return ctx.error("tar: Cowardly refusing to create an empty archive\n"
                             "Try 'tar --help' for more information.", "missing_operand", 2)
        entries: list[dict] = []
        status = 0
        warned = False
        for raw in operands:
            path = ctx.path(raw)
            try:
                node = fs.resolve_checked(path, "tar", display=raw)
            except FsError:
                ctx.error(f"tar: {raw}: Cannot stat: No such file or directory", "no_such_file")
                status = 2
                continue
            name = raw.rstrip("/") if raw not in ("/", ".") else raw
            if name.startswith("/"):
                if not warned:
                    ctx.error("tar: Removing leading `/' from member names", "info")
                    ctx.kinds.pop()
                    warned = True
                name = name.lstrip("/")
            base_len = len(path.rstrip("/"))
            for item_path, item in fs.walk(path):
                if item_path == archive_path:
                    continue
                rel = name + item_path[base_len:] if item_path != path else name
                if not can(item, "r"):
                    ctx.error(f"tar: {rel}: Cannot open: Permission denied", "permission_denied")
                    status = 2
                    continue
                entry = {"name": rel + ("/" if item.is_dir else ""), "dir": item.is_dir, "mode": item.mode,
                         "content": "" if item.is_dir else item.content, "mtime": item.mtime,
                         "virtual_size": item.virtual_size, "binary": item.binary, "archive": item.archive}
                entries.append(entry)
                if verbose:
                    ctx.line(entry["name"])
                if len(entries) > 1500:
                    return ctx.error("tar: 가상 아카이브 항목 수 제한을 초과했습니다.", "limit", 2)
        if status and not entries:
            ctx.error("tar: Exiting with failure status due to previous errors", "info")
            return 2
        try:
            node = fs.write_file(archive_path, TAR_PLACEHOLDER, append=False, cmd="tar", shown=archive_raw)
        except FsError as exc:
            return ctx.fs_error(exc, 2)
        raw_size = sum(len(e["content"].encode("utf-8")) + 512 for e in entries) + 1024
        node.archive = entries
        node.virtual_size = max(45, int(raw_size * (0.28 if "z" in flags else 1)))
        node.mode = 0o644
        if status:
            ctx.error("tar: Exiting with failure status due to previous errors", "info")
        return status
    # 목록·풀기
    try:
        node = fs.resolve_checked(archive_path, "tar", display=archive_raw)
    except FsError:
        return ctx.error(f"tar: {archive_raw}: Cannot open: No such file or directory\n"
                         "tar: Error is not recoverable: exiting now", "no_such_file", 2)
    if node.archive is None:
        return ctx.error("tar: This does not look like a tar archive\n"
                         "tar: Exiting with failure status due to previous errors", "invalid_argument", 2)
    if "t" in modes:
        for entry in node.archive:
            if verbose:
                moment = BASE_TIME + timedelta(seconds=entry["mtime"])
                size = 0 if entry["dir"] else (entry["virtual_size"] or len(entry["content"].encode("utf-8")))
                fake = Node("x", "dir" if entry["dir"] else "file", entry["mode"])
                ctx.line(f"{mode_string(fake)} player/player {size:>8} {moment:%Y-%m-%d %H:%M} {entry['name']}")
            else:
                ctx.line(entry["name"])
        return 0
    base = ctx.path(directory) if directory else ctx.env.cwd
    if directory and not fs.is_dir(base):
        return ctx.error(f"tar: {directory}: Cannot open: No such file or directory\n"
                         "tar: Error is not recoverable: exiting now", "no_such_file", 2)
    wanted = [o.rstrip("/") for o in operands]
    status = 0
    for entry in node.archive:
        name = entry["name"].rstrip("/")
        if wanted and not any(name == w or name.startswith(w + "/") for w in wanted):
            continue
        target = base.rstrip("/") + "/" + name if base != "/" else "/" + name
        try:
            _ensure_dirs(fs, parent_of(target), name)
            if entry["dir"]:
                if fs.lookup(target) is None:
                    fs.create(target, "dir", cmd="tar", shown=name, mode=entry["mode"])
            else:
                written = fs.write_file(target, entry["content"], append=False, cmd="tar", shown=name)
                written.mode = entry["mode"]
                written.virtual_size = entry["virtual_size"]
                written.binary = entry["binary"]
                written.archive = entry["archive"]
                written.mtime = entry["mtime"]
        except FsError as exc:
            ctx.error(f"tar: {name}: Cannot open: {str(exc).split(': ')[-1]}", exc.kind)
            status = 2
            continue
        if verbose:
            ctx.line(entry["name"])
    if wanted:
        missing = [w for w in wanted if not any(e["name"].rstrip("/") == w or e["name"].startswith(w + "/")
                                                for e in node.archive)]
        for item in missing:
            ctx.error(f"tar: {item}: Not found in archive", "no_such_file")
            status = 2
    return status

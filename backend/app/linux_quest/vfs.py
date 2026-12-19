"""세션별 가상 파일 시스템.

실제 디스크·운영체제 경로와 연결되지 않는 순수 메모리 트리이다. 모든 경로는 문자열로
정규화하며 ``..``로 루트 밖을 벗어날 수 없다(루트의 ``..``는 루트).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

USER = "player"
HOME = "/home/player"

MAX_NODES = 3000
MAX_FILE_BYTES = 64 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_NAME = 255
MAX_DEPTH = 32


class FsError(Exception):
    """명령에서 사용자에게 보여줄 오류. kind는 해설 분류에 쓴다."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


@dataclass(slots=True)
class Node:
    name: str
    kind: str  # "dir" | "file"
    mode: int
    owner: str = USER
    group: str = USER
    mtime: int = 0
    content: str = ""
    children: dict[str, "Node"] | None = None
    virtual_size: int | None = None  # 디스크 미션용 대용량 가상 크기
    archive: list[dict] | None = None  # tar 가상 아카이브 항목
    binary: dict | None = None  # gcc 가상 빌드 결과

    @property
    def is_dir(self) -> bool:
        return self.kind == "dir"

    @property
    def size(self) -> int:
        if self.is_dir:
            return 4096
        if self.virtual_size is not None:
            return self.virtual_size
        return len(self.content.encode("utf-8"))


def mode_string(node: Node) -> str:
    bits = "rwxrwxrwx"
    perm = "".join(bits[i] if node.mode & (1 << (8 - i)) else "-" for i in range(9))
    return ("d" if node.is_dir else "-") + perm


def split_path(path: str) -> list[str]:
    return [part for part in path.split("/") if part]


def normalize(path: str, cwd: str, home: str = HOME) -> str:
    """절대 경로로 정규화한다. ~, ., ..을 처리하고 루트 밖으로 나가지 않는다."""
    if path == "~" or path.startswith("~/"):
        path = home + path[1:]
    base = [] if path.startswith("/") else split_path(cwd)
    for part in split_path(path):
        if part == ".":
            continue
        if part == "..":
            if base:
                base.pop()
            continue
        base.append(part)
    return "/" + "/".join(base)


def parent_of(path: str) -> str:
    parts = split_path(path)
    return "/" + "/".join(parts[:-1])


def basename(path: str) -> str:
    parts = split_path(path)
    return parts[-1] if parts else "/"


class VirtualFS:
    def __init__(self, clock_fn=None):
        self.root = Node("/", "dir", 0o755, owner="root", group="root", children={})
        self._clock = clock_fn or (lambda: 0)
        self.node_count = 1

    # ------------------------------------------------------------------ helpers
    def now(self) -> int:
        return self._clock()

    def clone(self) -> "VirtualFS":
        return copy.deepcopy(self)

    def total_bytes(self) -> int:
        total = 0
        for _, node in self.walk("/"):
            if not node.is_dir and node.virtual_size is None:
                total += len(node.content.encode("utf-8"))
        return total

    def lookup(self, path: str) -> Node | None:
        node = self.root
        for part in split_path(path):
            if not node.is_dir or node.children is None:
                return None
            node = node.children.get(part)
            if node is None:
                return None
        return node

    def resolve_checked(self, path: str, cmd: str, *, display: str | None = None) -> Node:
        """경로를 따라가며 디렉터리 실행 권한·존재 여부를 확인한다."""
        shown = display if display is not None else path
        node = self.root
        for part in split_path(path):
            if not node.is_dir:
                raise FsError(f"{cmd}: {shown}: Not a directory", "not_a_directory")
            if not can(node, "x"):
                raise FsError(f"{cmd}: {shown}: Permission denied", "permission_denied")
            child = node.children.get(part)
            if child is None:
                raise FsError(f"{cmd}: {shown}: No such file or directory", "no_such_file")
            node = child
        return node

    def exists(self, path: str) -> bool:
        return self.lookup(path) is not None

    def is_dir(self, path: str) -> bool:
        node = self.lookup(path)
        return node is not None and node.is_dir

    def walk(self, path: str):
        """(경로, 노드)를 깊이 우선·이름순으로 반환한다."""
        start = self.lookup(path)
        if start is None:
            return
        stack = [(path, start)]
        while stack:
            current, node = stack.pop()
            yield current, node
            if node.is_dir and node.children:
                for name in sorted(node.children, reverse=True):
                    child_path = (current.rstrip("/") + "/" + name) if current != "/" else "/" + name
                    stack.append((child_path, node.children[name]))

    # ----------------------------------------------------------------- mutation
    def _check_name(self, name: str, cmd: str, shown: str):
        if not name or name in (".", ".."):
            raise FsError(f"{cmd}: cannot create '{shown}': Invalid argument", "invalid_argument")
        if len(name.encode("utf-8")) > MAX_NAME:
            raise FsError(f"{cmd}: cannot create '{shown}': File name too long", "invalid_argument")
        if any(ch in name for ch in "\x00\n\r"):
            raise FsError(f"{cmd}: cannot create '{shown}': Invalid argument", "invalid_argument")

    def _check_capacity(self, extra_nodes: int = 1):
        if self.node_count + extra_nodes > MAX_NODES:
            raise FsError(f"가상 파일 시스템의 최대 파일 개수({MAX_NODES})를 초과했습니다.", "limit")

    def create(self, path: str, kind: str, *, cmd: str, shown: str, mode: int | None = None,
               content: str = "", owner: str = USER) -> Node:
        parent_path = parent_of(path)
        name = basename(path)
        if len(split_path(path)) > MAX_DEPTH:
            raise FsError(f"{cmd}: cannot create '{shown}': 경로가 너무 깊습니다(최대 {MAX_DEPTH}단계).", "limit")
        parent = self.resolve_checked(parent_path, cmd, display=shown)
        if not parent.is_dir:
            raise FsError(f"{cmd}: cannot create '{shown}': Not a directory", "not_a_directory")
        if not can(parent, "w") or not can(parent, "x"):
            verb = "directory" if kind == "dir" else "file"
            raise FsError(f"{cmd}: cannot create {verb} '{shown}': Permission denied", "permission_denied")
        self._check_name(name, cmd, shown)
        if name in parent.children:
            raise FsError(f"{cmd}: cannot create directory '{shown}': File exists", "file_exists")
        self._check_capacity()
        if kind == "file":
            self._check_size(content, None)
        node = Node(
            name, kind,
            mode if mode is not None else (0o755 if kind == "dir" else 0o644),
            owner=owner, group=owner, mtime=self.now(), content=content,
            children={} if kind == "dir" else None,
        )
        parent.children[name] = node
        parent.mtime = self.now()
        self.node_count += 1
        return node

    def _check_size(self, content: str, old: Node | None):
        size = len(content.encode("utf-8"))
        if size > MAX_FILE_BYTES:
            raise FsError(f"파일 크기 제한({MAX_FILE_BYTES // 1024}KB)을 초과했습니다.", "limit")
        old_size = len(old.content.encode("utf-8")) if old is not None and old.virtual_size is None else 0
        if self.total_bytes() - old_size + size > MAX_TOTAL_BYTES:
            raise FsError("가상 디스크 저장 한도를 초과했습니다.", "limit")

    def write_file(self, path: str, content: str, *, append: bool, cmd: str, shown: str) -> Node:
        node = self.lookup(path)
        if node is None:
            return self.create(path, "file", cmd=cmd, shown=shown, content=content)
        if node.is_dir:
            raise FsError(f"{cmd}: {shown}: Is a directory", "is_a_directory")
        if not can(node, "w"):
            raise FsError(f"{cmd}: {shown}: Permission denied", "permission_denied")
        new_content = node.content + content if append else content
        self._check_size(new_content, node)
        node.content = new_content
        if node.virtual_size is not None:
            # 대용량 가상 파일: 덮어쓰면 실제 크기로, 추가하면 가상 크기에 더한다.
            node.virtual_size = node.virtual_size + len(content.encode("utf-8")) if append else None
        node.archive = None
        node.binary = None
        node.mtime = self.now()
        return node

    def remove(self, path: str, *, cmd: str, shown: str) -> Node:
        parent = self.resolve_checked(parent_of(path), cmd, display=shown)
        name = basename(path)
        if not can(parent, "w") or not can(parent, "x"):
            raise FsError(f"{cmd}: cannot remove '{shown}': Permission denied", "permission_denied")
        node = parent.children.pop(name)
        parent.mtime = self.now()
        self.node_count -= sum(1 for _ in self._iter_nodes(node))
        return node

    def validate_attach(self, path: str, node: Node):
        existing = self.lookup(path)
        incoming = list(self._iter_nodes(node))
        outgoing = list(self._iter_nodes(existing)) if existing else []
        if self.node_count + len(incoming) - len(outgoing) > MAX_NODES:
            raise FsError("가상 파일 개수 제한을 초과했습니다.", "limit")
        def stored(items):
            return sum(len(n.content.encode("utf-8")) for n in items if not n.is_dir and n.virtual_size is None)
        if self.total_bytes() - stored(outgoing) + stored(incoming) > MAX_TOTAL_BYTES:
            raise FsError("가상 디스크 저장 한도를 초과했습니다.", "limit")
        stack = [(node, len(split_path(path)))]
        while stack:
            item, depth = stack.pop()
            if depth > MAX_DEPTH:
                raise FsError("경로 깊이 제한을 초과했습니다.", "limit")
            if not item.is_dir and len(item.content.encode("utf-8")) > MAX_FILE_BYTES:
                raise FsError("파일 크기 제한을 초과했습니다.", "limit")
            if item.children:
                stack.extend((child, depth + 1) for child in item.children.values())

    def attach(self, path: str, node: Node, *, cmd: str, shown: str):
        self.validate_attach(path, node)
        parent = self.resolve_checked(parent_of(path), cmd, display=shown)
        if not parent.is_dir:
            raise FsError(f"{cmd}: cannot create '{shown}': Not a directory", "not_a_directory")
        if not can(parent, "w") or not can(parent, "x"):
            raise FsError(f"{cmd}: cannot create '{shown}': Permission denied", "permission_denied")
        name = basename(path)
        self._check_name(name, cmd, shown)
        added = sum(1 for _ in self._iter_nodes(node))
        existing = parent.children.get(name)
        removed = sum(1 for _ in self._iter_nodes(existing)) if existing else 0
        if self.node_count + added - removed > MAX_NODES:
            raise FsError(f"가상 파일 시스템의 최대 파일 개수({MAX_NODES})를 초과했습니다.", "limit")
        node.name = name
        parent.children[name] = node
        parent.mtime = self.now()
        self.node_count += added - removed

    @staticmethod
    def _iter_nodes(node: Node):
        stack = [node]
        while stack:
            current = stack.pop()
            yield current
            if current.is_dir and current.children:
                stack.extend(current.children.values())

    # ------------------------------------------------------------ seed helpers
    def seed_dir(self, path: str, *, mode: int = 0o755, owner: str = USER) -> Node:
        node = self.root
        built = ""
        for part in split_path(path):
            built += "/" + part
            child = node.children.get(part)
            if child is None:
                child = Node(part, "dir", mode, owner=owner, group=owner, mtime=self.now(), children={})
                node.children[part] = child
                self.node_count += 1
            node = child
        node.mode = mode
        node.owner = owner
        node.group = owner
        return node

    def seed_file(self, path: str, content: str = "", *, mode: int = 0o644, owner: str = USER,
                  virtual_size: int | None = None, mtime: int | None = None) -> Node:
        parent = self.lookup(parent_of(path))
        if parent is None:
            parent_owner = owner if parent_of(path).startswith(HOME) else "root"
            parent = self.seed_dir(parent_of(path), owner=parent_owner if owner == USER else owner)
        name = basename(path)
        node = Node(name, "file", mode, owner=owner, group=owner,
                    mtime=self.now() if mtime is None else mtime, content=content,
                    virtual_size=virtual_size)
        if name not in parent.children:
            self.node_count += 1
        parent.children[name] = node
        return node


def can(node: Node, perm: str, user: str = USER) -> bool:
    """가상 사용자 player의 권한 확인. root 소유는 other 비트, 본인 소유는 owner 비트를 본다."""
    shift = {"r": 2, "w": 1, "x": 0}[perm]
    if node.owner == user:
        return bool(node.mode & (1 << (6 + shift)))
    return bool(node.mode & (1 << shift))

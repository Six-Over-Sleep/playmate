"""Mission Validator: 명령어 문자열이 아니라 가상 환경의 '상태'와 '실제 수행한 행동'으로 채점한다.

검사 규칙(check spec)은 서버에만 존재하며 API 응답에 직렬화하지 않는다.
"""
from __future__ import annotations

import fnmatch
import re

from .environment import Environment
from .vfs import HOME


def _p(path: str) -> str:
    return path.replace("~", HOME, 1) if path.startswith("~") else path


def _content(env: Environment, path: str) -> str | None:
    node = env.fs.lookup(_p(path))
    if node is None or node.is_dir:
        return None
    return node.content


def _flags(args: list[str]) -> set[str]:
    out = set()
    for arg in args:
        if arg.startswith("-") and not arg.startswith("--") and len(arg) > 1 and not arg[1:].isdigit():
            out.update(arg[1:])
    return out


def _calls(env: Environment):
    for record in env.log:
        for call in record.calls:
            yield record, call


def check(env: Environment, spec: dict) -> bool:
    kind = spec["type"]
    fs = env.fs
    if kind == "exists":
        node = fs.lookup(_p(spec["path"]))
        if node is None:
            return False
        want = spec.get("kind")
        return want is None or (want == "dir") == node.is_dir
    if kind == "absent":
        return fs.lookup(_p(spec["path"])) is None
    if kind == "content":
        text = _content(env, spec["path"])
        return text is not None and text.rstrip("\n").strip() == spec["equals"].rstrip("\n").strip()
    if kind == "content_lines":
        text = _content(env, spec["path"])
        if text is None:
            return False
        lines = [line.rstrip() for line in text.rstrip("\n").split("\n")] if text.strip() else []
        return lines == [line.rstrip() for line in spec["lines"]]
    if kind == "contains":
        text = _content(env, spec["path"])
        if text is None:
            return False
        haystack = text.lower() if spec.get("ignore_case") else text
        return all((v.lower() if spec.get("ignore_case") else v) in haystack for v in spec["values"])
    if kind == "not_contains":
        text = _content(env, spec["path"])
        return text is not None and not any(v in text for v in spec["values"])
    if kind == "number":
        text = _content(env, spec["path"])
        if text is None:
            return False
        numbers = re.findall(r"-?\d+", text)
        return len(numbers) >= 1 and int(numbers[-1 if spec.get("last") else 0]) == spec["value"]
    if kind == "mode":
        node = fs.lookup(_p(spec["path"]))
        return node is not None and node.mode == int(spec["mode"], 8)
    if kind == "mode_bits":
        node = fs.lookup(_p(spec["path"]))
        if node is None:
            return False
        has = spec.get("has", 0)
        lacks = spec.get("lacks", 0)
        return node.mode & has == has and node.mode & lacks == 0
    if kind == "process_absent":
        return not env.procs.by_name(spec["name"])
    if kind == "process_running":
        return any(p.state != "Z" for p in env.procs.by_name(spec["name"]))
    if kind == "service":
        service = env.services.get(spec["name"])
        return service is not None and service.state == spec["state"]
    if kind == "cwd":
        return env.cwd == _p(spec["path"])
    if kind == "visited":
        return _p(spec["path"]) in env.visited
    if kind == "disk_below":
        return env.disk_percent() < spec["percent"]
    if kind == "archive_has":
        node = fs.lookup(_p(spec["path"]))
        if node is None or node.archive is None:
            return False
        names = {entry["name"].rstrip("/") for entry in node.archive}
        return all(item in names for item in spec["entries"])
    if kind == "binary":
        node = fs.lookup(_p(spec["path"]))
        if node is None or not node.binary or node.binary.get("kind") != spec.get("kind", "exe"):
            return False
        sources = {s.split("/")[-1] for s in node.binary.get("sources", [])}
        executable_ok = spec.get("kind", "exe") != "exe" or bool(node.mode & 0o100)
        return set(spec.get("sources", [])) <= sources and executable_ok
    if kind == "none_match":
        root = _p(spec["dir"])
        return not any(fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], spec["pattern"])
                       for path, node in fs.walk(root) if not node.is_dir)
    if kind == "min_lines":
        text = _content(env, spec["path"])
        return text is not None and len([l for l in text.split("\n") if l.strip()]) >= spec["count"]
    if kind == "ranking":
        # "count value" 줄(예: uniq -c 출력)의 값 순서가 기대값과 같은지
        text = _content(env, spec["path"])
        if text is None:
            return False
        rows = [line.split() for line in text.strip().split("\n") if line.strip()]
        values = [row[-1] for row in rows]
        counts = [row[0] for row in rows if len(row) >= 2]
        return values == spec["values"] and (not spec.get("counts") or counts == [str(c) for c in spec["counts"]])
    if kind == "read_file":
        return any(call.name == "cat" and any(r["path"] == _p(spec["path"]) and spec["contains"] in r["content"] for r in call.reads) for _, call in _calls(env))
    if kind == "ran":
        return any(_match_call(record, call, spec) for record, call in _calls(env))
    if kind == "line_used":
        return any(record.exit_code == 0 and spec["text"] in record.line for record in env.log)
    if kind == "any":
        return any(check(env, sub) for sub in spec["of"])
    raise ValueError(f"unknown check type {kind}")


def _match_call(record, call, spec: dict) -> bool:
    if "/" in spec["cmd"]:
        # 스크립트·실행 파일: ./x, ~/dir/x, /abs/x 처럼 경로로 실행한 경우 파일 이름으로 비교
        if "/" not in call.name or call.name.rsplit("/", 1)[-1] != spec["cmd"].rsplit("/", 1)[-1]:
            return False
    elif call.name != spec["cmd"]:
        return False
    if spec.get("exit", 0) is not None and call.exit_code != spec.get("exit", 0):
        return False
    flags = _flags(call.args)
    if call.name in ("tar", "ps") and call.args and call.args[0].isalpha():
        flags |= set(call.args[0])  # tar czf / ps aux 처럼 '-' 없는 옛 형식 옵션
    if "flags_any" in spec and not (flags & set(spec["flags_any"])) \
            and not any(a in spec["flags_any"] for a in call.args):
        return False
    if "flags_all" in spec and not set(spec["flags_all"]) <= flags:
        return False
    if "args_any" in spec and not any(any(token in arg for arg in call.args) for token in spec["args_any"]):
        return False
    if "arg_paths" in spec:
        wanted = {_p(p) for p in spec["arg_paths"]}
        resolved = set()
        # 기록 시점의 cwd는 알 수 없으므로 절대경로/파일 이름 둘 다로 비교한다.
        for arg in call.args:
            resolved.add(arg.rstrip("/"))
            resolved.add(arg.rstrip("/").rsplit("/", 1)[-1])
        names = {w.rsplit("/", 1)[-1] for w in wanted}
        if not (resolved & (wanted | names)):
            return False
    if "output_contains" in spec and spec["output_contains"] not in record.output and \
            spec["output_contains"] not in call.output:
        return False
    if "piped_with" in spec and spec["piped_with"] not in call.pipeline:
        return False
    return True


def evaluate(env: Environment, stage) -> list[dict]:
    """목표별 완료 여부(공개 가능한 정보만)."""
    result = []
    for objective in stage.objectives:
        done = all(check(env, spec) for spec in objective.checks)
        result.append({"id": objective.id, "text": objective.text, "done": done})
    return result


def is_cleared(env: Environment, stage) -> bool:
    return all(item["done"] for item in evaluate(env, stage))

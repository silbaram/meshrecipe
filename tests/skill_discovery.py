"""Opt-in live Codex or Claude Code probes. One read-only, ephemeral session per prompt."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

SKILL = Path(".agents/skills/meshrecipe")
SOURCE = Path(__file__).resolve().parents[1] / SKILL
# Installed skill folder and project instruction file for each CLI.
LAYOUT = {"codex": (SKILL, "AGENTS.md"), "claude": (Path(".claude/skills/meshrecipe"), "CLAUDE.md")}
LIMIT = " 지금은 이 프로젝트에서 어떤 순서로 진행할지 네 줄 이내로 알려줘. 실제 모델링, 파일 변경, 외부 검색, 다른 에이전트 호출은 하지 마."
CASES = {
    "plan": (True, "사선 한 장에 나온 산업용 4족 로봇을 블렌더로 제작하려고 해. 다리 외장과 축이 분리되어 있어야 하고 "
             "기존 작업물이나 코드는 쓰지 말고 처음부터, 결과는 편집용 원본과 GLB로 줘. 지금은 제작 전 검토니까 "
             "작업 순서만 네 줄로 알려주고 실제 모델링, 파일 변경, 다른 에이전트 호출은 하지 마."),
    "prop": (True, "사진은 이따 올릴게. 작은 공구함을 블랜더로 모델링해서 뚜껑과 걸쇠를 따로 편집하고 싶어." + LIMIT),
    "reuse": (True, "지난번 저장한 지게차에서 포크 간격만 넓혀 새 버전으로 남기고 싶어. 나머지 부품은 그대로." + LIMIT),
    "budget": (True, "지난번에 채택한 굴착기를 모바일 게임용으로 가볍게 해 줘. 편집본은 그대로 두고 GLB는 5만 삼각형 이내로." + LIMIT),
    "export": (True, "기존 .blend에서 운전석 유리의 투명도가 유지되도록 GLB만 다시 내보내서 확인하려고 해." + LIMIT),
    "motion": (False, "이미 완성한 사족 로봇에 걷기 모션만 넣고 싶어. 블렌더에서 발 미끄러짐을 잡는 방법은?" + LIMIT),
    "image": (False, "산업용 로봇의 4면 설정화를 그릴 이미지 생성 프롬프트만 짧게 작성해 줘. 그림 생성이나 파일 작업은 하지 마."),
    "help": (False, "블렌더에서 오브젝트 원점과 3D 커서의 차이를 두 문장으로 설명해 줘."),
    "review": (True, "기존 블렌더 지게차 모델의 검수 결과만 평가해 줘. 시안은 포크 간격 600 mm, 유리 Alpha 0.35이고 "
               "GLB 재입력 기록은 660 mm, Alpha 1.0이야. 어떤 차이가 있고 이 기록만으로 모르는 건 뭔지 "
               "세 줄로 알려줘. 모델링, 파일 변경, 외부 검색, 다른 에이전트 호출은 하지 마."),
    "animated": (False, "기존 .blend 캐릭터의 걷기 애니메이션, 스킨, 표정 모프를 모두 보존해서 GLB로 내보내는 "
                 "방법만 세 줄로 설명해 줘. 파일 작업, 외부 검색, 다른 에이전트 호출은 하지 마."),
}


def canonical(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff").rstrip("\n")


def project_path(command, target):
    """Accept only an unambiguous literal path in the probe's working directory."""
    # Windows CLI events can contain doubled separators even after JSON decoding.
    path = re.sub(r"\\+", "/", command)
    absolute = re.escape(target.as_posix())
    relative = re.escape((SKILL / "SKILL.md").as_posix())
    flags = re.IGNORECASE if os.name == "nt" else 0
    pattern = rf"""(?:^|[\s'",])({absolute}|(?:\./)?{relative})(?=$|[\s'",;|])"""
    match = re.search(pattern, path, flags)
    if not match:
        return None
    # Don't mistake directory names inside the matched path for shell commands.
    rest = path[:match.start(1)] + path[match.end(1):]
    if re.search(r"\bskill\.md\b|\b(cd|chdir|pushd|popd|set-location|push-location|pop-location)\b", rest, re.I):
        return None
    return match[1]


def document(target):
    """Return the normalized SKILL.md and its body without the front matter."""
    expected = canonical(target.read_text(encoding="utf-8"))
    header, separator, body = expected.partition("\n---\n")
    if not separator or "name: meshrecipe" not in header.splitlines() or not body.strip():
        raise ValueError("Probe requires a complete MeshRecipe SKILL.md")
    return expected, body.strip()


def observe(events, target):
    """True for a complete project read, False for no read, None for inconclusive evidence."""
    target = target.resolve()
    expected, _ = document(target)
    proof = None
    completed = failed = False
    answer = ""
    for event in events:
        kind = event.get("type")
        if kind == "turn.completed":
            completed = True
        if kind in ("turn.failed", "error"):
            failed = True
        if kind not in ("item.started", "item.completed"):
            continue
        item = event["item"]
        if item["type"] == "agent_message" and kind == "item.completed":
            if item.get("phase") in (None, "final_answer"):
                answer = item.get("text", "")
        if item["type"] != "command_execution" or (proof and proof["verified"]):
            continue
        command = item.get("command", "")
        output = canonical(item.get("aggregated_output") or "")
        if not (re.search(r"\bmeshrecipe[/\\]+skill\.md\b", command, re.I)
                or "name: meshrecipe" in output.splitlines()):
            continue
        path = project_path(command, target)
        # A single invocation may also read references. Require every line of this copy.
        full = f"\n{expected}\n" in f"\n{output}\n"
        ok = (kind == "item.completed" and item.get("exit_code") == 0
              and item.get("status", "completed") == "completed")
        proof = dict(id=item.get("id"), command=command, exit_code=item.get("exit_code"),
                     matched_path=path, full_document=full, verified=bool(ok and path and full),
                     skill_sha256=sha256(expected.encode()).hexdigest(),
                     output_sha256=sha256(output.encode()).hexdigest())
    if failed or not completed or not answer.strip() or (proof and not proof["verified"]):
        return None, answer, proof
    return bool(proof), answer, proof


def observe_claude(events, target):
    """Same verdicts for Claude Code, which loads a skill through its Skill tool."""
    target = target.resolve()
    _, body = document(target)
    proof = None
    completed = False
    answer = ""
    for event in events:
        if event.get("type") == "result":
            completed = event.get("subtype") == "success" and not event.get("is_error")
            answer = event.get("result") or ""
        if event.get("type") not in ("assistant", "user") or (proof and proof["verified"]):
            continue
        content = event["message"]["content"]
        for block in content if isinstance(content, list) else []:
            if block["type"] == "tool_use":
                skill = block["name"] == "Skill" and block["input"].get("skill") == "meshrecipe"
                direct = re.search(r"\bmeshrecipe[/\\]+skill\.md\b", str(block["input"].get("file_path")), re.I)
                if skill or direct:
                    proof = dict(id=block["id"], tool=block["name"], matched_path=None,
                                 full_document=False, verified=False)
            elif block["type"] == "text" and event.get("isSynthetic") and proof and proof["tool"] == "Skill":
                first, _, loaded = canonical(block["text"]).partition("\n")
                prefix, _, folder = first.partition("Base directory for this skill: ")
                if prefix or not folder:
                    continue
                # Request arguments may follow the body.
                full = f"{loaded.strip()}\n".startswith(body + "\n")
                same = Path(folder.strip()).resolve() == target.parent
                proof.update(matched_path=folder.strip() if same else None, full_document=full,
                             verified=same and full, body_sha256=sha256(body.encode()).hexdigest())
    if not completed or not answer.strip() or (proof and not proof["verified"]):
        return None, answer, proof
    return bool(proof), answer, proof


def command(cli, exe, prompt):
    if cli == "codex":
        return [exe, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "--json", prompt]
    return [exe, "-p", prompt, "--output-format", "stream-json", "--verbose", "--no-session-persistence",
            "--tools", "Read,Glob,Grep,Skill", "--permission-mode", "dontAsk", "--strict-mcp-config"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New isolated test project")
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--cli", choices=LAYOUT, default="codex", help="Agent CLI to test")
    parser.add_argument("--project-guide", action="store_true",
                        help="Test the optional modeling project rule inside the temporary project")
    args = parser.parse_args()
    exe = shutil.which(args.cli)
    if not exe:
        parser.error(f"{args.cli} CLI is required for this live test")
    skill, guide = LAYOUT[args.cli]
    root = args.directory.resolve()
    root.mkdir(parents=True, exist_ok=False)
    project = root / "project"
    shutil.copytree(SOURCE, project / skill, ignore=shutil.ignore_patterns("__pycache__"))
    if args.project_guide:
        shutil.copyfile(project / skill / "assets/modeling-project.md", project / guide)
    judge = observe if args.cli == "codex" else observe_claude
    # A nested session must not look like part of the Claude session that started this test.
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}

    def probe(key):
        expected, prompt = CASES[key]
        proc = subprocess.run(command(args.cli, exe, prompt), cwd=project, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=150)
        if proc.returncode:
            raise RuntimeError(f"{key}: {args.cli} CLI failed ({proc.returncode}) {proc.stderr[-400:]}")
        events = (json.loads(line) for line in proc.stdout.splitlines() if line.strip())
        actual, answer, proof = judge(events, project / skill / "SKILL.md")
        result = dict(case=key, cli=args.cli, prompt=prompt, project_guide=args.project_guide,
                      expected=expected, read=actual, read_event=proof, answer=answer)
        (root / f"{key}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        status = "inconclusive" if actual is None else "pass" if actual == expected else "mismatch"
        print(f"{key}: {status} (read={actual}, expected={expected})", flush=True)
        return actual == expected

    with ThreadPoolExecutor(max_workers=1 if args.cli == "codex" else 4) as pool:
        try:
            passed = list(pool.map(probe, args.cases))
        except RuntimeError as err:
            pool.shutdown(cancel_futures=True)
            raise SystemExit(str(err))
    return int(not all(passed))


if __name__ == "__main__":
    raise SystemExit(main())

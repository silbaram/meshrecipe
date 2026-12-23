"""Side-by-side comparison images, so a reviewer does not have to build them again."""
from pathlib import Path

from records import REFERENCE_VIEWS, VIEWS, write

HEIGHT, WIDTH = 860, 2400
NOTE = "왼쪽부터 {panels}. 시안 크기에 맞춰 자르고 어두운 렌더를 밝게 보정했다. 색과 외곽 수치는 원본 렌더로 확인한다."
DIFF = "외곽 차이(빨강 = 시안에만 있음, 파랑 = 모델에만 있음)"


def _render(out, boards, exe, invoke):
    plan, log = out.with_name(out.name + "-plan.json"), out.with_name(out.name + ".log")
    out.mkdir()
    write(plan, dict(boards=boards, height=HEIGHT, width=WIDTH))
    try:
        invoke(exe, Path(__file__).resolve().with_name("board_blender.py"), [plan], out.parent, log)
    finally:
        plan.unlink()
    log.unlink(missing_ok=True)
    if missing := [b["out"] for b in boards if not Path(b["out"]).is_file()]:
        raise ValueError(f"비교 이미지가 만들어지지 않았습니다  {missing}")


def found(folder):
    """The folder and file names, without repeating a long path for every image."""
    names = [f"{view}.png" for view in VIEWS if (folder / f"{view}.png").is_file()]
    return dict(folder=str(folder), files=names) if names else None


def views(job, spec, candidates, out, exe, invoke):
    """One image per view. candidates maps a label to a reviewed folder, with the frame owner first."""
    references = {Path(name).stem: job / name for name in spec["references"]}
    boards = []
    for view in VIEWS:
        board = dict(out=str(out / f"{view}.png"),
                     renders=[str(folder / "review" / f"{view}.png") for folder in candidates.values()])
        if view in REFERENCE_VIEWS:
            mask = job / "masks" / f"{view}.png"
            if spec.get("masks") and mask.is_file():
                board["mask"] = str(mask)
                if view in references:
                    board["reference"] = str(references[view])
        boards.append(board)
    _render(out, boards, exe, invoke)
    return dict(note=NOTE.format(panels=", ".join(["시안", *candidates, DIFF] if spec.get("masks") else candidates)),
                **found(out))


def closeups(folders, count, out, exe, invoke):
    """folders maps a label to a folder with 01.png, 02.png and so on."""
    boards = [dict(out=str(out / f"{i:02d}.png"), crop=False,
                   renders=[str(folder / f"{i:02d}.png") for folder in folders.values()])
              for i in range(1, count + 1)]
    _render(out, boards, exe, invoke)
    return dict(note="왼쪽부터 " + ", ".join(folders), folder=str(out), files=[Path(b["out"]).name for b in boards])

# 소스 저장소에서 테스트 실행하기

[문서 모음](index.md) · [English](en/testing.md)

저장소를 내려받은 뒤 루트 폴더에서 명령을 실행하세요. 설치한 스킬에는 실행기가 들어 있고, 저장소 전체를 내려받으면 테스트 파일도 함께 제공됩니다. 결과 폴더가 필요한 테스트에는 매번 새 경로를 지정하세요. 원본 프로젝트는 결과 폴더 밖에 보관하세요.

## 단위 테스트

```sh
python -B -m unittest discover -s tests
```

환경만 확인하려면 `python -B .agents/skills/meshrecipe/scripts/job.py doctor`를 실행하세요. [빠른 시작](../사용법.md#설치-확인)에 따라 경로와 역할 8개를 확인합니다.

## Blender 검증

`PATH`에서 `blender`를 찾을 수 있게 설정하거나 명령의 `blender`를 실행 파일의 절대 경로로 바꾸세요. `python`으로 시작하는 스크립트는 필요한 검사를 직접 실행합니다. `blender`로 시작하는 명령은 매번 새 Blender 프로세스에서 실행됩니다. `--` 뒤에는 아직 존재하지 않는 폴더 이름을 지정하세요.

```sh
python -B tests/blender_budget.py
python -B tests/blender_texture.py
python -B tests/blender_profiles.py
python -B tests/blender_game_lod.py
python -B tests/blender_game_maps.py
python -B tests/blender_game_fbx.py
python -B tests/blender_anchors.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_views.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_scene.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_materials.py -- runs-test-materials
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_reuse.py -- runs-test-reuse
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_geometry.py -- runs-test-geometry
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_surface.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_review_aids.py
python -B tests/blender_parts.py
```

**로컬 모델 저장소**에서 검색, 조립, 재현, 단위 보존을 확인하려면 먼저 그 저장소의 Python 코드를 검토하세요. 아래 두 경로를 실제 절대 경로로 바꾸고 두 번째 경로에는 아직 존재하지 않는 검증 폴더를 지정하세요.

```sh
python -B tests/blender_catalog.py "/absolute/path/to/model-repository" "/absolute/path/to/new-test-folder" --reviewed
```

[데스크톱 시험](../.agents/skills/meshrecipe/assets/desktop/README.md)에는 별도 도구가 필요합니다. Blender 검증만으로는 각 게임 엔진에서의 동작을 확인할 수 없습니다.

## 자동 선택 시험

```sh
python -B tests/skill_discovery.py new-discovery-run
python -B tests/skill_discovery.py new-guided-run --project-guide
python -B tests/skill_discovery.py new-claude-run --cli claude
```

각 명령은 새 프로젝트에 스킬을 복사하고 한국어 요청 10개를 각각 별도의 읽기 전용 Codex CLI 세션에서 시험합니다. `--cli claude`를 지정하면 Claude Code에서 최대 4건씩 동시에 시험합니다. 두 번째 명령의 `--project-guide`는 해당 시험 프로젝트에만 [선택 규칙](../.agents/skills/meshrecipe/assets/modeling-project.md)을 추가합니다. 이 시험은 선택 사항이며 로그인과 모델 사용량이 필요합니다. 단위 테스트에는 포함되지 않습니다. 영어 요청에 대한 자동 선택은 측정하지 않습니다.

| 결과 JSON의 `read` | 의미 |
| --- | --- |
| `true` | 완료된 응답에서 동일한 명령이 시험 프로젝트의 `SKILL.md` 경로를 사용해 성공했고 본문 전체를 출력한 기록이 확인됩니다. |
| `false` | 파일을 읽은 흔적이 없습니다. |
| `null` | 다른 사본을 읽었거나 출력이 불완전하거나 명령이 실패해 판단하기 어렵습니다. 미열람과 구분해 집계하세요. |

Claude Code에서는 `Skill` 도구가 시험 프로젝트의 스킬 폴더에서 본문 전체를 불러온 기록을 확인합니다.

`read_event`에는 해당 명령과 종료 코드, 경로와 본문의 일치 여부, 문서와 명령 출력의 SHA-256이 남습니다. 해시를 계산할 때 UTF-8 BOM과 줄바꿈 차이를 정규화합니다. 여러 파일을 함께 읽으면 출력 해시가 달라질 수 있습니다. 자동 선택은 실행마다 달라질 수 있고 열람 기록만으로 답변이 적절했는지 알 수 없으므로 `answer`도 확인하세요.

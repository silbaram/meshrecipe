# MeshRecipe

[빠른 시작](사용법.md) · [문서 모음](docs/index.md) · [검증 결과](docs/roadmap.md) · [English](README.md)

![MeshRecipe v1.1은 시안을 Blender에서 편집 가능한 모델로 만듭니다. 위 모델은 이 스킬로 제작한 사족 점검 로봇 IBEX-04입니다.](docs/images/ibex-04.jpg)

MeshRecipe는 Codex와 Claude Code에서 쓰는 하드서피스 모델링 스킬입니다. 제품 사진이나 스케치, 4면 시안을 첨부하면 에이전트가 Blender용 Python 코드를 작성해 초안을 만들고 시안과 대조하며 보강합니다. 편집 가능한 `.blend` 파일과 제작에 사용한 Python 스크립트, Blender에서 다시 불러와 검증한 정적 GLB를 받을 수 있습니다.

> **$meshrecipe** 첨부한 시안을 보고 이 장비 케이스를 만들어 줘. 뚜껑과 걸쇠, 손잡이는 각각 편집할 수 있게 나누고 손잡이 홈은 10 mm 깊이로 파 줘. 초안과 보강본을 같은 구도로 보여 준 다음 GLB를 다시 불러와 홈 깊이를 확인해 줘.

## 무엇을 확인할 수 있나요?

| 질문 | 확인 방법 |
| --- | --- |
| 비율이 시안에 더 가까워졌나요? | 카메라를 고정하고 시안과 초안, 보강본을 비교합니다. 마스크를 제공하면 외곽 일치도를, 기준점을 지정하면 부품의 위치 오차를 측정합니다. |
| 손잡이 홈이 실제로 파여 있나요? | GLB를 다시 불러와 [홈 깊이와 부품 간격, 표면 법선의 변화](.agents/skills/meshrecipe/references/hard_surface.md)를 측정합니다. |
| 보강하면서 다른 부품도 움직였나요? | 수정 전에 이름으로 지정한 메시를 잠그고 수정 후 기준 모델과 대조합니다. |
| 내보내면서 모델이 달라졌나요? | GLB를 다시 불러와 메시 이름과 경계, 삼각형 수, 형상, [재질 배정과 투명도](.agents/skills/meshrecipe/references/materials.md)를 대조합니다. |

### IBEX-04 근접 검수

위 점검 로봇은 보강 전후의 외곽 일치도가 거의 같습니다. 손잡이와 전면 렌즈를 가까이서 측정하면 어느 부분이 달라졌는지 알 수 있습니다.

| 검사 항목 | 초안 | 최종본 |
| --- | ---: | ---: |
| 4면 평균 외곽 일치도(IoU) | 84.86% | 84.74% |
| 손잡이 홈 깊이 | 4.8 mm | 10.0 mm |
| 렌즈의 인접한 표본 간 최대 법선각 | 11.07° | 2.47° |
| 근접 검사 통과 | 5/7 | 7/7 |

최종본은 손잡이 홈이 깊어지고 렌즈 곡면이 매끄러워졌습니다. 평균 외곽 일치도는 0.12%p 낮아졌습니다. 이 수치는 [IBEX-04 한 건의 검증 결과](docs/roadmap.md#ibex-04-근접-형상-검증-결과)입니다. 시안에 치수가 없어 로봇 높이를 900 mm로 가정했습니다.

## 설치

Codex 또는 Claude Code, Git, 설치용 Node.js 22.20 이상, Python 3.11 이상, Blender가 필요합니다. Windows에서 Blender 5.2.2 LTS와 `skills` 1.10.1로 검증했습니다. Blender는 백그라운드에서 실행됩니다. Blender MCP 연결과 비공개 예제 모델 라이브러리 이용은 선택 사항입니다.

두 가지 설치 방법 중 하나를 고르세요. **현재 프로젝트**에서만 쓰려면 해당 폴더에서 아래 명령을 실행하세요.

```sh
# Codex
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex
# Claude Code
npx skills add silbaram/meshrecipe --skill meshrecipe -a claude-code
```

**사용자 계정의 모든 프로젝트**에서 쓰려면 `-g`를 붙이세요.

```sh
# Codex
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex -g
# Claude Code
npx skills add silbaram/meshrecipe --skill meshrecipe -a claude-code -g
```

둘 다 쓰려면 한 명령에 `-a codex -a claude-code`를 지정하세요. 두 도구가 스킬 폴더 하나를 함께 씁니다.

Codex나 Claude Code에서 프로젝트를 열고 `job.py doctor`를 실행해 달라고 요청하세요. Blender 경로와 출력 폴더, 역할 8개가 표시되는지 확인하세요. 직접 확인하는 방법과 `BLENDER_EXE` 설정은 [빠른 시작](사용법.md)을 참고하세요.

시안을 첨부하고 위 예시처럼 요청해 보세요. Claude Code에서는 `$meshrecipe` 대신 `/meshrecipe`를 입력하세요. 파일을 변경하지 않고 계획이나 검토만 요청할 수도 있습니다. 모델을 제작할 때는 설계의 복잡도에 따라 단계별 추론 강도를 정합니다.

| 경로 | 대표 사례 | 분석 | 초안 | 보강 | 독립 검수 |
| --- | --- | --- | --- | --- | --- |
| 간단 `simple` | 케이스, 상자, 반복 부품 | Medium | Light (`low`) | Medium | Medium |
| 정밀 `precision` | 구조가 복잡한 로봇, 맞물리는 판 | High | High | xHigh | High |

## 결과 열기

새 작업은 기본적으로 `~/.meshrecipe/runs`에 저장됩니다. 해당 작업 폴더에서 `final/compare.html`을 열고 숫자 키 **1–6**으로 시점을 바꿔 보세요. 초안만 복구한 경우에는 비교 화면이 생략됩니다.

| `final/`의 파일 | 용도 |
| --- | --- |
| `model.blend` | Blender에서 채택한 모델을 이어서 편집합니다. |
| `model.glb` | 화면에 보이는 메시를 정적 GLB로 내보낸 결과를 확인합니다. |
| `report.md`와 `audit.json` | 채택 이유와 경고, 측정한 차이를 확인합니다. |
| `anchors.json` | 요청 시 선택한 Blender Empty의 glTF 좌표를 받아 [게임 효과를 배치합니다](.agents/skills/meshrecipe/references/attachments.md). |

작업 폴더에는 `base.py`와 보강에 사용한 `refine.py`도 남습니다. [저장한 모델을 재사용](.agents/skills/meshrecipe/references/library.md)하거나 [검증한 부품을 조립](.agents/skills/meshrecipe/references/parts.md)할 수 있습니다. 처음부터 새로 만들어 달라고 요청해도 됩니다. 로컬 목록은 Python에 포함된 SQLite로 관리합니다. 모델이나 재질의 외부 공유는 별도로 요청해야 진행합니다.

## 게임에 적용하기

> **$meshrecipe** 이 케이스를 일반 게임 소품으로 최적화해 줘. 원본은 유지하고 첨부한 PBR 맵도 용도에 맞게 줄여 줘. 최적화한 사본의 삼각형 수와 파일 크기를 알려 줘.

게임 화면에서 소품이 어떻게 보이는지에 따라 [삼각형과 텍스처 상한](.agents/skills/meshrecipe/references/budget.md)을 고르세요. 직접 지정한 삼각형 상한이 우선합니다. 채택한 원본은 그대로 두고, 검사를 통과한 경량본을 별도로 저장합니다.

| 프리셋 | 용도 | 전체 삼각형 수 | 주 재질 기본색 상한 |
| --- | --- | ---: | ---: |
| `hero` | 극근접으로 비추는 소품 | 원본 형상 유지 | 4K |
| `detail` | 자주 조작하는 소품 | 10,000개 이하 | 2K |
| `standard` | 일반 게임 소품 | 10,000개 이하 | 1K |
| `light` | 작게 보이는 반복 소품 | 5,000개 이하 | 1K |

- **재질 적용** · [UV를 펼쳐 로컬 PBR 맵을 적용](.agents/skills/meshrecipe/references/texture.md)하거나 [저장한 재질 버전](.agents/skills/meshrecipe/references/material-library.md)을 재사용합니다. [웹 이미지 도구용 프롬프트](.agents/skills/meshrecipe/references/material-plan.md)도 준비할 수 있습니다.
- **배치 확인** · [그룹과 피벗을 측정](.agents/skills/meshrecipe/references/groups.md)하고 [여러 GLB의 자세와 접촉 부위](.agents/skills/meshrecipe/references/scene.md)를 비교하거나 [실제 게임 화면을 나란히 대조](.agents/skills/meshrecipe/references/views.md)합니다.
- **엔진 파일 준비** · [LOD와 충돌체, 엔진별 패키지](.agents/skills/meshrecipe/references/game.md)를 만듭니다. Godot 검증에는 로컬 Godot 실행 파일이 필요합니다. Unity와 Unreal의 자동 시험에는 [별도 데스크톱 템플릿](.agents/skills/meshrecipe/assets/desktop/README.md)도 필요합니다.

**지원 범위** · MeshRecipe는 정적 하드서피스 모델을 다룹니다. 기본 GLB 내보내기에서는 단색 재질의 고정값을 검사합니다. 이미지 맵은 텍스처 작업에서 적용하세요. 리깅, 스키닝, 모션 생성, 모프 타깃, 기본 GLB 내보내기에서의 정점 색상 보존은 지원 범위에서 제외됩니다. 정지 자세 검사만으로는 움직이는 동안 충돌이 없는지 확인할 수 없습니다.

## 라이선스

핵심 도구, 문서와 독립 게임 엔진 어댑터에는 [Apache-2.0](LICENSE)을 적용합니다. Blender 연동 스크립트와 시작 템플릿, 별도로 표시한 테스트와 코드 예제에는 [GPL-3.0-or-later](.agents/skills/meshrecipe/LICENSES/GPL-3.0-or-later.txt)를 적용합니다. 구성 요소별로 적용 조건이 다릅니다.

MeshRecipe를 사용했다는 이유만으로 제작한 3D 모델에 두 코드 라이선스가 자동 적용되지는 않습니다. 공유 전에는 복사한 스크립트, 재사용 부품, 외부 자료의 조건을 확인하세요. [라이선스와 재배포 안내](.agents/skills/meshrecipe/LICENSING.md#한국어)를 참고하세요.

[전체 문서](docs/index.md) · [스킬 작동 방식](.agents/skills/meshrecipe/SKILL.md) · [테스트 실행](docs/testing.md) · [v1.2 변경 사항](docs/roadmap.md#7-meshrecipe-v12)

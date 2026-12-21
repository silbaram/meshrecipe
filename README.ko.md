# MeshRecipe

[English](README.md) · [영문 문서 모음](docs/en/index.md) · [한국어 사용법](사용법.md)

제품 시안이나 4면 설정화를 바탕으로 Blender에서 편집 가능한 하드서피스 모델을 제작하는 Codex 스킬입니다. 코드를 생성하고 초안과 보강본을 같은 구도로 비교한 뒤 GLB를 다시 불러와 검사합니다.

[개발 완료 계획과 엔진별 검증 현황](docs/roadmap.md)

| 경로 | 주로 쓰는 경우 | 제작 → 보강 | 독립 검수 |
| --- | --- | --- | --- |
| 간단 | 공구함, 상자, 반복 부품 | Light (low) → Medium | Medium |
| 정밀 | 구조가 복잡한 로봇, 맞물리는 판 | High → xHigh | High |

## 부품 라이브러리

`$meshrecipe 산업용 바퀴 중 폭 330mm, 볼트 10개에 맞는 후보를 찾아 줘. 트레드와 개구부를 시안과 비교해서 재사용 범위를 정해 줘.`

채택 모델, 검증한 부품, 연결한 저장소를 함께 검색합니다. 부품 추천은 분류와 허용 치수를 확인하고 설계별 대표를 먼저 3개까지 보여 줍니다. 분류를 직접 지정하거나 같은 설계의 다른 규격도 볼 수 있습니다. 필요할 때만 추가 후보를 확인하고, 근거가 부족하면 추천을 보류합니다. Python에 포함된 SQLite에 색인을 만들며 별도 DB 서버는 필요 없습니다. 미리보기와 코드는 필요한 버전만 가져옵니다. 외부 코드는 검토와 Blender 검증을 거쳐야 조립에 사용할 수 있습니다. 외부 공유는 자동으로 진행하지 않습니다.

[개발 계획과 검증 결과](docs/parts-plan.md) · [저장소 연결과 부품 관리](.agents/skills/meshrecipe/references/parts.md) · [바퀴와 걸쇠 조립 예제](.agents/skills/meshrecipe/assets/parts-example.json)

## 설치

Node.js 22.20 이상, Python 3.11 이상, Blender가 필요합니다. Windows에서 Blender 5.2.2 LTS와 skills 1.10.1로 테스트했습니다. Blender를 백그라운드로 실행하며 MCP 연결은 선택 사항입니다.

스킬을 사용할 프로젝트 폴더에서 아래 명령을 실행합니다. 설치 후 `$meshrecipe`로 호출할 수 있습니다. 직접 준비한 시안으로 모델을 만들 때는 별도 모델 저장소에 접근할 필요가 없습니다.

```sh
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex
```

모든 프로젝트에서 사용하려면 대신 아래 명령으로 사용자 범위에 설치합니다.

```sh
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex -g
```

저장소를 이미 내려받았다면 `silbaram/meshrecipe` 대신 내려받은 폴더의 절대 경로를 넣을 수 있습니다. 설치 원본과 다른 작업 폴더에서 실행하세요. 역할 정의 8개가 패키지에 포함되며 별도의 Codex 설정 파일을 설치하지 않습니다.

## 첫 작업

Codex에서 설치한 프로젝트를 열고 모델과 원하는 결과를 말합니다. `$meshrecipe` 없이도 요청에 따라 스킬이 선택됩니다.

> 이 사진의 공구함을 블렌더로 모델링해 줘. 뚜껑과 걸쇠는 따로 편집할 수 있게 나누고 GLB도 확인해 줘.

> 사진은 이따 올릴게. 사족 로봇의 다리 외장과 축을 따로 만들려면 이 프로젝트에서 어떻게 진행할지 계획만 알려 줘.

계획만 요청하면 작업 순서를 제안합니다. 기존 결과 검토만 요청하면 제공한 자료를 직접 확인하고 근거와 한계를 보고합니다. 두 경우 모두 파일을 변경하거나 등록하지 않습니다. 일반적인 Blender 사용법, 그림 생성이나 모션만 요청하는 경우는 대상에서 제외합니다.

짧은 요청에서 자동 선택이 누락되면 `$meshrecipe`로 직접 지정할 수 있습니다. 모델링 전용 프로젝트에는 [선택 규칙 한 문단](.agents/skills/meshrecipe/assets/modeling-project.md)을 프로젝트 루트의 `AGENTS.md`에 추가할 수 있습니다. 기존 지시는 유지하세요. 이 규칙은 선택 사항이며 스킬 설치만으로 프로젝트 지침이 바뀌지 않습니다.

사용 중인 환경에서 별도 위임을 지원하지 않으면 단계별로 직접 작업하고 `local`로 기록합니다.

### 설치 확인

PowerShell에서 프로젝트 설치와 전역 설치 중 해당하는 경로를 사용하세요.

```powershell
$env:PYTHONUTF8 = '1'
$skillRoot = Join-Path $PWD '.agents/skills/meshrecipe'
if (!(Test-Path "$skillRoot/SKILL.md")) {
    $skillRoot = Join-Path $HOME '.agents/skills/meshrecipe'
}
python -B "$skillRoot/scripts/job.py" doctor
```

Blender 실행 파일, 여덟 역할, 데이터 경로가 출력됩니다. 실행 파일을 찾지 못하면 환경 변수 `BLENDER_EXE`에 실행 파일의 절대 경로를 지정하세요. 작업 폴더의 상위에 설치했다면 해당 스킬의 실제 경로를 사용하세요.

### 작업과 라이브러리

- 새 설치의 기본 작업 폴더는 `~/.meshrecipe/runs`이고 모델은 `~/.meshrecipe/library`에 등록됩니다. `MESHRECIPE_HOME`으로 두 폴더의 상위 경로를 바꿀 수 있습니다.
- 기존 프로젝트의 루트에서 실행하면 `library/index.html`과 버전 명세가 있는 기존 라이브러리를 계속 사용합니다. 환경 변수와 명시한 작업 경로가 우선합니다. 이전 버전의 데이터 폴더와 환경 변수도 인식합니다.
- 제작 후 `final/`에서 편집본, GLB, 비교 화면과 검수 기록을 확인합니다. 모델과 제작 코드는 사용자 환경에 저장되며 외부에 자동 업로드되지 않습니다.
- 보강 담당은 [초안 일괄 조회](.agents/skills/meshrecipe/references/run.md#제작)로 검증된 자료를 함께 받고, 부족한 정보만 부품별로 조회합니다. 재보강은 독립 검수에서 수정할 부분을 확인한 경우에 진행합니다.
- 정밀 모델의 홈 깊이와 조립 간격, 곡면이 꺾이는 정도는 [근접 검수](.agents/skills/meshrecipe/references/hard_surface.md#근접-검수)로 비교할 수 있습니다. 같은 위치에서 후보별 GLB를 다시 측정합니다.
- BATHYS-07과 PORT-12의 제작 코드 및 미리보기는 별도의 비공개 저장소 [MeshRecipe Models](https://github.com/silbaram/meshrecipe-models)에서 관리합니다. 접근 권한이 있어야 하며 스킬 설치 시 예제 모델은 자동으로 등록되지 않습니다.

[사용법과 작업 순서](사용법.md) · [모델 재사용](.agents/skills/meshrecipe/references/library.md) · [실행과 복구](.agents/skills/meshrecipe/references/run.md)

## 경량화와 GLB 재질

> $meshrecipe 이 상자를 일반 게임 소품으로 최적화하고, 첨부한 PBR 맵도 용도에 맞게 줄여 줘.

일반 소품은 삼각형 1만 개와 기본색 1K, 가까이서 조작하는 소품은 1만 개와 2K, 작게 보이는 반복 소품은 5천 개와 1K를 상한으로 씁니다. 극근접 주역은 원래 형상을 유지하고 기본색을 최대 4K로 제한합니다. 재질별 표면적과 맵 종류에 맞춰 작은 이미지는 그대로 둡니다. [이미 텍스처가 들어 있는 GLB](.agents/skills/meshrecipe/references/texture.md)는 기하 데이터를 유지하고 내장 이미지만 최적화합니다.

> $meshrecipe 이 지게차를 모바일 게임용으로 만들어 줘. 별도 GLB는 삼각형 10만 개 이하로 맞춰 줘.

용도가 정해지면 제작 단계에서 분할 밀도를 조절합니다. 채택 후 잠금·접합 부품을 보호한 채 경량화를 시도합니다. 전체 삼각형 상한이 있으면 용도별 목표보다 우선합니다. 원본은 `final/`에 유지하고, 검사를 통과한 경량본만 `optimized/` 아래에 저장합니다. [용도별 목표와 결과 해석](.agents/skills/meshrecipe/references/budget.md)

> $meshrecipe 이 탐사차를 모바일용으로 최적화하고 바퀴와 센서는 분리해 둬.

모바일 감축 후보가 검사를 통과하지 못하면 원본에서 60% → 55% → 50% 순으로 시도합니다. 숫자로 지정한 상한은 유지합니다. 게임용 GLB는 가동부를 분리하고 고정 부품을 재질별로 묶은 사본도 제공합니다. [고정 메시 병합과 검증](.agents/skills/meshrecipe/references/budget.md#고정-메시-병합)

> $meshrecipe 이 GLB에 자동 LOD를 만들고 Godot에서 100대를 배치해 인스턴싱 전후를 비교해 줘.

[게임용 패키지](.agents/skills/meshrecipe/references/game.md)는 LOD별 텍스처 상한, 피벗, 충돌체와 엔진별 출력을 지원합니다. `--verify-godot`을 지정하면 화면·전환 검사와 해당 모델의 물리 검사를 통과한 뒤 발행합니다. `--copies`로 배치 수를 지정할 수 있습니다. Unity·Unreal은 FBX와 설정을 출력하며, 별도 MR-Dev 템플릿이 있으면 자동 설정과 반복 측정을 위한 독립 프로젝트를 만들 수 있습니다. 새 어댑터의 실제 에디터 검증 범위는 [진행 기록](docs/roadmap.md)을 참고하세요.

> $meshrecipe 이 굴착기 편집본에서 운전석 유리 투명도를 유지한 채 GLB만 다시 내보내고 비교해 줘.

기존 `.blend`에서 보이는 메시를 정적 GLB로 새 폴더에 내보냅니다. 리그·스킨·애니메이션·모프·이미지 텍스처·정점 색상을 보존해야 하는 변환은 지원하지 않습니다. 원본과 GLB 내부 값, Blender 재입력 결과의 단색 재질·투명도·면 배정을 대조합니다. 이전 검수 기록에 재질 정보가 없으면 미검증으로 표시합니다. [지원 범위와 재출력](.agents/skills/meshrecipe/references/materials.md)

## 모델 제작 후 재질 선택

> $meshrecipe 이 상자의 본체와 걸쇠에 쓸 텍스처를 Nano Banana 웹에서 만들게. 재질별 프롬프트를 준비해 줘.

모델을 저장한 뒤 재질 방식이 미정이면 대화에서 한 번 묻습니다. Blender 자체 재질, 무료 외부 PBR, ChatGPT 웹, Google Nano Banana 웹, 기타 이미지 생성 AI, 보유한 텍스처, 생략 중 고를 수 있습니다. 형상만 요청하면 질문을 건너뜁니다.

웹 방식을 고르면 실제 재질별로 색상과 대상 부품, 복사할 문구와 파일명을 담은 오프라인 HTML을 만듭니다. 사용자가 돌려준 기본색 이미지는 별도 모델에 적용하고 GLB를 다시 읽어 검사합니다. 외부 서비스에 파일을 보내거나 API를 호출하지 않습니다. [프롬프트 작성과 이미지 적용](.agents/skills/meshrecipe/references/material-plan.md)

## 재질 라이브러리와 GitHub

> $meshrecipe silbaram/meshrecipe-models와 이 PC에 있는 재질 버전을 비교해 줘. 아직 업로드하지 마.

등록한 재질을 검색하고 원본이나 모델에 썼던 조합을 복원할 수 있습니다. 다른 PC에서는 원하는 버전 또는 조합만 받습니다. GitHub에 올릴 때는 원본 이미지와 생성 문구의 포함 여부, 재배포 조건, 추가 용량을 먼저 확인합니다. [재질 등록·복원과 동기화](.agents/skills/meshrecipe/references/material-library.md)

## UV 전개와 PBR 맵

> $meshrecipe 이 상자 원본에 UV를 펼치고, 첨부한 금속 재질 맵을 보호대에만 적용해 줘. GLB를 다시 불러와 같은 조명으로 비교해 줘.

`job.py texture`로 단색 모델에서 새 정적 사본을 만듭니다. 부품별 UV를 준비하고 로컬 PNG·JPEG를 이름이 일치하는 재질에 연결합니다. 원본과 기존 단색 검증은 유지합니다. [맵 지정과 검사 범위](.agents/skills/meshrecipe/references/texture.md)

## v1.1 게임 연결과 검수

[UNDERTIDE에서 나온 11개 요청과 검증 결과](docs/roadmap.md#6-meshrecipe-v11)를 정리했습니다. 필요한 항목만 선택하면 됩니다.

| 필요한 작업 | 명령과 입력 형식 |
| --- | --- |
| 물결과 조명에 쓸 위치 전달, 모델 간 발광 차이 확인 | [`run --anchor`, `compare-materials`](.agents/skills/meshrecipe/references/attachments.md) |
| 정적 GLB의 그룹 초안, 경계와 피벗 차이, LOD별 삼각형 수 | [`inspect --glb`, `game --groups`](.agents/skills/meshrecipe/references/groups.md) |
| 같은 구도로 부품 확대, 실제 게임 화면의 전후 비교 | [`surface`, `compare.py --game-views`](.agents/skills/meshrecipe/references/views.md) |
| 배치한 모델 사이의 간격과 교차, 축별 회전 자세 비교 | [`scene --spec`](.agents/skills/meshrecipe/references/scene.md) |

## 개발 검증

저장소 루트에서 `python -B -m unittest discover -s tests`를 실행합니다. Blender 검증은 아직 존재하지 않는 임시 출력 폴더를 지정합니다.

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
```

### 자동 선택 시험

`python -B tests/blender_parts.py`로 부품 검사를 실행합니다. 로컬 모델 저장소의 코드를 검토한 뒤 `python -B tests/blender_catalog.py <모델 저장소 절대 경로> <새 검증 폴더> --reviewed`로 검색·조립·재현·단위 보존을 확인할 수 있습니다.

`python -B tests/skill_discovery.py <새 폴더>`는 별도 프로젝트에 스킬만 복사하고 한국어 요청 10개를 각각 새 Codex CLI 읽기 전용 세션에서 시험합니다. `--project-guide`를 추가하면 시험 폴더에만 위 규칙을 적용합니다. 로그인과 모델 사용량이 필요한 선택적 시험이며 단위 테스트에는 포함되지 않습니다.

완료된 응답에서 시험 프로젝트의 `SKILL.md` 경로와 본문 전체가 같은 성공 명령에 확인될 때만 결과 JSON의 `read`가 `true`입니다. 열람 흔적이 없으면 `false`, 다른 사본·부분 출력·명령 실패 등으로 확인이 어려우면 `null`입니다. `null`은 미열람으로 채점하지 않습니다.

`read_event`에는 해당 명령과 종료 코드, 경로·본문 일치 여부, 문서와 명령 출력의 SHA-256이 남습니다. 해시는 UTF-8 BOM과 줄바꿈 차이를 정규화합니다. 여러 파일을 함께 읽으면 출력 해시는 달라질 수 있습니다. 자동 선택은 실행마다 달라질 수 있고 열람만으로 답변의 적절성을 알 수 없으므로 `answer`도 확인하세요.

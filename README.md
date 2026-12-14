# MeshRecipe

제품 시안이나 4면 설정화를 바탕으로 Blender에서 편집 가능한 하드서피스 모델을 제작하는 Codex 스킬입니다. 코드를 생성하고 초안과 보강본을 같은 구도로 비교한 뒤 GLB를 다시 불러와 검사합니다.

| 경로 | 주로 쓰는 경우 | 제작 → 보강 | 독립 검수 |
| --- | --- | --- | --- |
| 간단 | 공구함, 상자, 반복 부품 | Light (low) → Medium | Medium |
| 정밀 | 구조가 복잡한 로봇, 맞물리는 판 | High → xHigh | High |

## 설치

Node.js 22.20 이상, Python 3.11 이상, Blender가 필요합니다. Windows에서 Blender 5.2.2 LTS와 skills 1.10.1로 테스트했습니다. Blender를 백그라운드로 실행하며 MCP 연결은 선택 사항입니다.

비공개 저장소 `silbaram/meshrecipe`에 읽기 권한이 있는 GitHub 계정으로 Git 인증을 마친 뒤 작업 프로젝트에서 실행합니다. 설치 후 `$meshrecipe`로 호출할 수 있습니다.

```sh
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex
```

모든 프로젝트에서 사용하려면 대신 아래 명령으로 사용자 범위에 설치합니다.

```sh
npx skills add silbaram/meshrecipe --skill meshrecipe -a codex -g
```

저장소를 이미 내려받았다면 `silbaram/meshrecipe` 대신 내려받은 폴더의 절대 경로를 넣을 수 있습니다. 설치 원본과 다른 작업 폴더에서 실행하세요. 역할 정의 8개가 패키지에 포함되며 별도의 Codex 설정 파일을 설치하지 않습니다.

## 첫 작업

Codex에서 작업 폴더를 열고 이미지를 첨부한 뒤 아래처럼 요청합니다.

> 이 시안으로 휴대용 공구함을 만들어 줘. 뚜껑과 걸쇠는 편집할 수 있게 나누고 GLB도 확인해 줘.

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
- BATHYS-07과 PORT-12의 제작 코드 및 미리보기는 [MeshRecipe Models](https://github.com/silbaram/meshrecipe-models)에서 제공합니다. 스킬 설치만으로 예제 모델이 등록되지는 않습니다.

[사용법과 작업 순서](사용법.md) · [모델 재사용](.agents/skills/meshrecipe/references/library.md) · [실행과 복구](.agents/skills/meshrecipe/references/run.md)

## 경량화와 GLB 재질

> $meshrecipe 이 지게차를 모바일 게임용으로 만들어 줘. 별도 GLB는 삼각형 10만 개 이하로 맞춰 줘.

용도가 정해지면 제작 단계에서 분할 밀도를 조절합니다. 채택 후 잠금·접합 부품을 보호한 채 경량화를 시도합니다. 전체 삼각형 상한이 있으면 용도별 목표보다 우선합니다. 원본은 `final/`에 유지하고, 검사를 통과한 경량본만 `optimized/` 아래에 저장합니다. [용도별 목표와 결과 해석](.agents/skills/meshrecipe/references/budget.md)

> $meshrecipe 이 굴착기 편집본에서 운전석 유리 투명도를 유지한 채 GLB만 다시 내보내고 비교해 줘.

기존 .blend에서 새 폴더로 재출력할 수 있습니다. 원본과 GLB 내부 값, Blender 재입력 결과의 단색 재질·투명도·면 배정을 대조합니다. 이전 검수 기록에 재질 정보가 없으면 미검증으로 표시합니다. [지원 범위와 재출력](.agents/skills/meshrecipe/references/materials.md)

## 개발 검증

저장소 루트에서 `python -B -m unittest discover -s tests`를 실행합니다. Blender 검증은 아직 존재하지 않는 임시 출력 폴더를 지정합니다.

```sh
python -B tests/blender_budget.py
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_materials.py -- runs-test-materials
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_reuse.py -- runs-test-reuse
blender -b --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_geometry.py -- runs-test-geometry
```

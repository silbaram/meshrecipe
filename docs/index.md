# MeshRecipe 문서 모음

[개요](../README.ko.md) · [빠른 시작](../사용법.md) · [English](en/index.md)

MeshRecipe는 Blender에서 편집 가능한 하드서피스 모델을 만들고 검증하는 Codex·Claude Code용 스킬입니다. 시안으로 새 모델을 만들거나 기존 모델을 가져와 필요한 단계부터 시작할 수 있습니다.

## 처음 시작할 때

| 하고 싶은 일 | 읽을 문서 |
| --- | --- |
| 스킬을 설치하고 첫 모델 만들기 | [빠른 시작](../사용법.md) |
| 단계별 역할과 추론 강도 이해하기 | [스킬 작동 방식](../.agents/skills/meshrecipe/SKILL.md) |
| 실제 결과와 검증 범위 확인하기 | [검증 결과와 v1.2 변경 사항](roadmap.md) |
| 특정 프로젝트에서 스킬 자동 선택 돕기 | [선택 사항인 프로젝트 규칙](../.agents/skills/meshrecipe/assets/modeling-project.md) |

## 모델 제작과 검수

1. [시안을 분석](../.agents/skills/meshrecipe/references/analyze.md)하고 치수가 없거나 시점별로 모양이 다를 때 적용할 기준을 정합니다.
2. [작업을 시작](../.agents/skills/meshrecipe/references/run.md)하고 후보를 비교하거나 기존 모델의 일부를 수정합니다.
3. [Blender 스크립트를 작성](../.agents/skills/meshrecipe/references/modeling.md)하고 보강 과정에서 지정한 부품을 보존합니다.
4. [근접 검수](../.agents/skills/meshrecipe/references/hard_surface.md)로 얕은 홈, 부품 간격, 고르지 않은 곡면을 확인합니다.
5. [삼각형과 텍스처 상한을 정하고](../.agents/skills/meshrecipe/references/budget.md) 별도로 만든 경량본을 검사합니다.

## 기존 작업 재사용

- [모델 라이브러리](../.agents/skills/meshrecipe/references/library.md)에서 모델과 버전을 관리하고 저장한 설계를 바탕으로 새 모델을 만듭니다.
- [부품 목록](../.agents/skills/meshrecipe/references/parts.md)에서 검색과 검증, GitHub 저장소 연결, 조립, 의존 버전 고정 방법을 확인합니다.
- [재사용 실험](parts-plan.md)에서 같은 작업을 새로 제작하거나 코드 또는 매개변수를 수정했을 때의 결과를 비교합니다.

## 재질 작업

| 작업 | 안내 |
| --- | --- |
| 내보낸 모델의 단색, 금속성, 거칠기, 알파 확인 | [단색 재질](../.agents/skills/meshrecipe/references/materials.md) |
| 재질을 구할 방법 선택과 외부 이미지 도구용 프롬프트 작성 | [재질 계획](../.agents/skills/meshrecipe/references/material-plan.md) |
| 공유 프로젝트 폴더에서 AGY와 파일 교환 | [텍스처 수신 폴더](../textures/README.md) |
| UV 전개와 보유한 맵 적용 | [UV와 PBR 텍스처](../.agents/skills/meshrecipe/references/texture.md) |
| 재질 버전 등록, 추천, 재사용, 동기화 | [재질 라이브러리](../.agents/skills/meshrecipe/references/material-library.md) |
| 재질과 함께 전달할 메타데이터 읽기와 작성 | [재질 형식 v1](materials/README.md) |

## 게임과 장면에서 확인하기

- [그룹과 치수](../.agents/skills/meshrecipe/references/groups.md)에서 메시 목록, 경계, 피벗, 삼각형 수를 확인합니다.
- [부착점과 재질 값](../.agents/skills/meshrecipe/references/attachments.md)에서 효과에 쓸 좌표를 구하고 발광 재질을 비교합니다.
- [정적 장면 검사](../.agents/skills/meshrecipe/references/scene.md)로 배치, 간격, 교차, 회전 각도별 자세를 확인합니다.
- [화면 비교](../.agents/skills/meshrecipe/references/views.md)로 부품 확대 이미지와 실제 게임에서 찍은 화면을 대조합니다.
- [게임용 패키지](../.agents/skills/meshrecipe/references/game.md)에서 LOD, 인스턴싱, 충돌체, 엔진별 출력 방법을 확인합니다.
- [데스크톱 검증](../.agents/skills/meshrecipe/assets/desktop/README.md)에서 Godot, Unity, Unreal Engine의 별도 Windows 시험 환경을 준비합니다.

## 검증 재현

저장소를 내려받은 뒤 루트 폴더에서 [테스트를 실행](testing.md)합니다. PowerShell 예시에서 쓰는 스킬 경로는 [설치 확인](../사용법.md#설치-확인)에서, 작업 경로는 [실행 준비](../.agents/skills/meshrecipe/references/run.md#준비)에서 설정합니다.

[스킬 지침](../.agents/skills/meshrecipe/SKILL.md)과 일부 출력 항목은 한국어로 작성되어 있습니다. 첫 요청에 `$meshrecipe`(Claude Code는 `/meshrecipe`)를 명시하고 원하는 답변 언어를 지정할 수 있습니다.

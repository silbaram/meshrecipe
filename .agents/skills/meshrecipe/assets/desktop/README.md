# MeshRecipe 데스크톱 검증

## RTX 3070에서 실행

1. 압축을 새로 풀고 `Test-3070.cmd`가 보이는 폴더를 연다. 예를 들어 `D:\MR4` 같은 짧은 경로가 편하다. 이전 검증 프로젝트와 분리한다.
2. Unity 6000.7.0f1과 활성화된 라이선스, Unreal 5.5.4와 Visual Studio 2022의 C++ 게임 개발 도구 및 Windows SDK가 필요하다. 기본 위치와 D 드라이브의 이전 설치 경로를 찾는다. 다른 위치라면 `MR_UNITY`에 Unity.exe 전체 경로, `MR_UE`에 UE_5.5 폴더를 지정한다. `Runtime`에 Godot 실행 파일이 없으면 `MR_GODOT`에 Godot 4.7.2 실행 파일 경로를 지정한다. 검증 스크립트는 UE 내장 Python 또는 PATH의 Python 3.10 이상을 쓴다.
3. 에디터를 닫고 `Test-3070.cmd`를 실행한다. 최초 실행에는 Unity 패키지 다운로드, 프로젝트 컴파일과 셰이더 준비가 포함된다. 시험 창을 최소화하지 않는다. 파일 확인 후 Godot, Unity, Unreal 순서로 진행한다.
4. `Runs/verification.log`에서 진행 상태를 본다. 마지막에 `All three engine tests passed`가 나오면 완료다. 실패해도 원인을 확인할 수 있게 `Runs` 폴더 전체를 보관한다. 원본 프로젝트 파일은 다시 보낼 필요가 없다.

가장 최근 `Runs/Summaries/<실행 시각>/session.json`에서 상태를 확인한다. `passed`는 성공, `failed`는 실패, `running`은 실행 중이거나 중간에 끊긴 경우다. 실패하면 `engine`, `step`, `attempt`, `error`를 먼저 보고 해당 회차의 로그를 확인한다. 예를 들어 Unity 첫 회의 로그는 `Unity-1.log`다.

## 검사 범위

- 각 엔진은 1920×1080에서 1·10·50·100대와 기본, LOD, 인스턴싱, 병행의 16개 조건을 세 번 실행한다. 각 실행의 프레임 시간을 저장하고 p95와 평균 FPS를 다시 계산한다. 요약에는 세 번의 중앙값과 p95 범위를 기록한다. 같은 엔진에서 동일한 장면끼리 비교한다.
- Unity의 `Assets/Resources/MeshRecipeGenerated/Recommended.prefab`에 배치 설정을 적용하며 `Validation.prefab`으로 네 단계와 부품을 검사한다. 배치용 재질의 인스턴싱 허용 여부와 실제 배치 성능은 따로 확인한다.
- Unreal은 새 에셋 경로를 만들고 재시작 후 재질 슬롯, 인스턴싱과 네 단계 LOD를 확인한다. `Runs/Import/Unreal/material-usage.json`의 `fbx_diagnostics`에 남은 경고를 확인한다. 성능은 결합 메시로 측정하며 부품별 검사는 별도 메시로 실행한다. 배경, 정지, 회전, 복귀 순으로 저장한 사진 네 장과 충돌 질의를 확인한다. 추천 배치 1회는 `auto-result.json`으로 구분한다.
- 전체 프레임 측정과 별개로 1대·100대의 동일 LOD 이미지 네 쌍을 비교한다. 메모리 값이 -1이면 해당 표본은 미측정이다. 완성 게임의 물리 동역학과 배포 빌드 성능은 별도 검증이 필요하다.
- `--images`는 회차마다 Godot 16장, Unity 28장, Unreal 43장의 파일과 해상도, PNG 손상 여부를 확인한다. 전체 실행에서 Godot 품질 화면 12장과 Unreal 자동 배치 화면 1장도 확인한다. Unreal은 배경과 동작 화면의 실제 픽셀을 비교해 물체가 사라지거나 움직일 부품이 정지하거나 제자리로 돌아오지 못한 경우를 검출한다.

## 개별 실행과 재시도

파일 검사는 새로 푼 직후에 실행한다. 프로젝트가 생성된 뒤에는 해당 엔진만 다시 빌드하고 측정할 수 있다.

```powershell
.\Check.cmd --files
.\Check.cmd --run --engine Unity --gpu 3070 --repeat 3 --images
.\Check.cmd --run --engine Unreal --gpu 3070 --repeat 3 --images
.\Check.cmd --run --engine Godot --gpu 8060S --repeat 3 --images
```

`Check.cmd --images --gpu 3070`은 엔진을 실행하지 않고 가장 최근에 함께 측정한 기록과 파일 지문을 확인한다. 재검사 결과는 `Runs/Reviews`에 따로 남긴다. 엔진 하나만 다시 측정했다면 재검사할 때도 `--engine Unity`처럼 지정한다. 최근 실행이 실패했거나 중단된 경우, 실행 기록이 없는 이전 버전, 서로 다른 시각에 측정한 엔진은 한 번의 성공으로 합치지 않는다. 재검사할 때 `--repeat`를 생략하면 기록된 횟수를 사용한다.

실패한 빌드는 해당 엔진 로그를 확인한 뒤 재시도한다. 편집한 프리팹은 자동 생성 폴더 밖으로 복제해 보관한다.

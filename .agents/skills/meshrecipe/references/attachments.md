# 게임 부착점과 모델 간 재질 검수

## 배치와 효과의 기준점

기준이 되는 Blender Empty를 편집본에 두고 정확한 이름만 선택한다. 예시의 `$s`는 스킬의 scripts 폴더다.

```powershell
python -B "$s/job.py" run --job ./boat --stage base --executed-as local --anchor Boat.Waterline --anchor Boat.Stern
```

- 기존 제작 명령에 `--anchor`를 필요한 만큼 붙인다. `review.py`를 Blender에서 직접 실행할 때도 같은 옵션을 쓴다. 보강과 재보강은 이전 목록을 이어받으며 새로 지정하면 해당 목록으로 교체한다. 중복, 누락, Empty가 아닌 대상은 오류다.
- `positions`에는 부모·제약을 평가한 월드 원점을 Blender 단위에서 미터로 바꿔 `[x,z,-y]` 순서로 기록한다. `coordinate_system`은 glTF, `up_axis`는 Y, `unit`은 m이다. 모델을 회전·이동·확대한 뒤의 게임 좌표는 게임에서 같은 배치 변환을 한 번 적용한다. 선미의 상대 위치는 `positions["Boat.Stern"] - positions["Boat.Waterline"]`이다.
- `--anchor`는 부착 위치만 전달한다. 방향·계층 회전은 [그룹과 피벗](groups.md), 화면상의 기준점 비교는 [원화 검수](run.md)를 사용한다.

### 게임에 넣을 기준점 버전 확인

기준점을 선택하면 각 버전의 `review/`에 `model.glb`, `anchors.json`, `anchor-pair.json`이 함께 저장된다. 채택본의 `final/`과 등록한 라이브러리에도 세 파일을 보존한다. GLB에는 Empty가 포함되지 않아 선미 기준점만 0.50 m 옮겨도 GLB 해시는 같을 수 있다. 좌표가 바뀌면 묶음의 `version`이 달라진다.

```powershell
python -B "$s/job.py" verify-anchors --manifest ./boat/final/anchor-pair.json
```

명령은 매니페스트 옆의 두 파일을 읽어 각각의 SHA-256 해시, 버전, 좌표 형식과 단위를 검사한다. 통과하면 `passed`와 `version`이 포함된 JSON을 출력하고 불일치하면 오류로 중단한다.

세 파일을 모두 예전 것으로 교체하면 파일끼리의 대조는 통과할 수 있다. 채택할 때의 `version`을 게임 배포 설정에 별도로 저장하고 이 값을 `$expectedVersion`으로 지정한다. 게임에서 파일명을 바꾼 경우 다음처럼 경로를 직접 준다.

```powershell
python -B "$s/job.py" verify-anchors --manifest ./game/boat/anchor-pair.json --glb ./game/boat/hull.glb --anchors ./game/boat/wake.json --version "$expectedVersion"
```

매니페스트가 없는 이전 작업 기록도 읽을 수 있다. 이전 모델이나 경량화본용 묶음은 해당 편집본에 필요한 `--anchor`를 지정하고 새 출력 폴더로 [다시 검수](materials.md)해 만든다. 실제 배치 위치는 게임에서 따로 확인한다.

## 여러 모델의 재질 비교

```powershell
python -B "$s/job.py" compare-materials --input ./coast/audit.json ./harbor/audit.json --name Wick --out ./lamp-review
python -B "$s/job.py" compare-materials --input ./voyage.glb ./vesper.glb --name GlowAmber
python -B "$s/job.py" compare-materials --input ./voyage.glb ./vesper.glb --all-used --out ./palette
```

서로 다른 두 파일 이상을 지정한다. 재입력과 단색 재질 검사를 통과한 `audit.json` 또는 재질 이름이 있는 정적 GLB의 값을 읽는다. `--out`을 지정하면 새 폴더에 `index.html`과 `materials.json`을 쓴다. 생략하면 JSON을 출력한다.

기본으로 두 입력 이상에서 이름이 정확히 같은 재질을 표시한다. 특정 재질을 고르려면 `--name`을 반복한다. 메시에 쓰인 재질을 모두 보려면 `--all-used`를 단독으로 쓴다. 이때 서로 다른 재질 이름 수는 `summary.used_materials`, 한 파일에만 쓰인 이름 수는 `summary.single_input_materials`에 기록한다.

GLB는 기본 장면의 루트와 그 자식에 연결된 메시만 대조한다. 장면이 여러 개이고 기본 장면이 없으면 중단한다. 사용 부품, 선형 기본색 RGBA, 발광색과 강도를 곱한 값, 거칠기와 금속성을 표시한다. GLB에서 거칠기나 금속성 계수를 생략하면 glTF 기본값 1을 쓴다. 거칠기만 달라지면 JSON에 `"differences": ["roughness"]`가 남고 HTML에는 거칠기 차이만 표시된다.

RGBA가 같아도 가시성이 달라질 수 있어 알파 모드, `MASK`의 임곗값과 투과율도 대조한다. GLB에서 `MASK`의 임곗값을 생략하면 0.5로 읽는다. 예전 검사 기록에 임곗값이나 발광 필드 유무가 빠진 경우 해당 항목만 비교에서 제외한다. 기록이 있는 경우 발광 필드 생략과 명시적 0을 구분한다. 텍스처 픽셀과 게임 셰이더의 실제 표현은 별도로 확인한다.

## 저장 상태

Blender 실행, 산출물 검사와 GLB 재입력이 통과하고 로그에서 Blender 썸네일 캐시의 PNG 쓰기 오류만 확인되면 별도 저장 안내를 기록한다. 다른 오류도 기록돼 있으면 이 안내를 생략한다. 해당 단계의 `build.log`와 `review.log`는 그대로 남는다.

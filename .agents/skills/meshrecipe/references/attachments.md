# 게임 부착점과 모델 간 재질 검수

## 배치와 효과의 기준점

기준이 되는 Blender Empty를 편집본에 두고 정확한 이름만 선택한다. 예시의 `$s`는 스킬의 scripts 폴더다.

```powershell
python -B "$s/job.py" run --job ./boat --stage base --executed-as local --anchor Boat.Waterline --anchor Boat.Stern
```

- 기존 제작 명령에 `--anchor`를 필요한 만큼 붙인다. `review.py`를 Blender에서 직접 실행할 때도 같은 옵션을 쓴다. 보강과 재보강은 이전 목록을 이어받으며 새로 지정하면 해당 목록으로 교체한다. 중복, 누락, Empty가 아닌 대상은 오류다.
- 선택한 이름이 있을 때만 각 버전의 `review/anchors.json`과 채택본의 `final/anchors.json`이 생긴다. 라이브러리에도 채택본의 좌표와 파일 해시를 보존한다. JSON의 `glb_sha256`과 옆의 GLB를 대조한다. GLB 자체에는 Empty가 들어가지 않아 점만 옮기면 같은 GLB 해시가 나올 수 있다. 반드시 해당 버전의 좌표 파일을 쌍으로 보관한다. 다른 모델이나 경량화본에 무조건 재사용하지 않는다.
- `positions`에는 부모·제약을 평가한 월드 원점을 Blender 단위에서 미터로 바꿔 `[x,z,-y]` 순서로 기록한다. `coordinate_system`은 glTF, `up_axis`는 Y, `unit`은 m이다. 모델을 회전·이동·확대한 뒤의 게임 좌표는 게임에서 같은 배치 변환을 한 번 적용한다. 선미의 상대 위치는 `positions["Boat.Stern"] - positions["Boat.Waterline"]`이다.
- `--anchor`는 부착 위치만 전달한다. 방향·계층 회전은 [그룹과 피벗](groups.md), 화면상의 기준점 비교는 [원화 검수](run.md)를 사용한다.

## 여러 모델의 발광 비교

```powershell
python -B "$s/job.py" compare-materials --input ./coast/audit.json ./harbor/audit.json --name Wick --out ./lamp-review
python -B "$s/job.py" compare-materials --input ./voyage.glb ./vesper.glb --name GlowAmber
```

서로 다른 두 파일 이상을 지정한다. 재입력과 단색 재질 검사를 통과한 `audit.json` 또는 이름이 있는 정적 GLB의 값을 읽는다. `--name`은 반복 가능하고, 생략하면 두 입력 이상에 등장하는 정확한 이름만 표시한다. `--out`을 지정하면 새 폴더에 `index.html`과 `materials.json`을 쓴다. 생략하면 JSON을 출력한다.

GLB는 기본 장면의 루트와 그 자식에 연결된 메시만 대조한다. 장면이 여러 개이고 기본 장면이 없으면 중단한다. 사용 부품, 선형 기본색 RGBA, 발광색과 강도를 곱한 값을 표시한다. GLB와 새 검사 기록에서는 발광 필드 생략과 명시적 0을 구분한다. 예전 검사 기록은 필드 유무를 알 수 없어 수치만 비교한다. 게임의 셰이더 보정과 텍스처 픽셀은 포함되지 않는다. 같은 이름에 다른 값이 있어도 원본은 바꾸지 않는다.

## 저장 상태

Blender 실행, 산출물 검사와 GLB 재입력이 통과하고 로그에서 Blender 썸네일 캐시의 PNG 쓰기 오류만 확인되면 별도 저장 안내를 기록한다. 다른 오류도 기록돼 있으면 이 안내를 생략한다. 해당 단계의 `build.log`와 `review.log`는 그대로 남는다.

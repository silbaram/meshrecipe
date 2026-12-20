# 정적 GLB 배치와 회전 자세 검수

스킬 폴더에서 다음처럼 실행한다. `--out`에는 새 폴더를 지정한다. 입력 GLB와 그룹 파일은 그대로 두고 별도 Blender 백그라운드 프로세스가 임시 복사본을 읽는다.

```powershell
python -B scripts/job.py scene --spec scene.json --out scene-check
```

입력은 [game](game.md)과 같은 정적 MeshRecipe 원본 GLB다. 이름이 고유한 독립 루트 메시와 내장 데이터만 허용한다. 장면 계층, 노드에 남아 있는 변환, 스킨, 애니메이션은 지원하지 않는다. 상대 경로는 `--spec` 파일의 폴더를 기준으로 한다.

## 게임 위치에서 두 파일의 접합부 확인

```json
{
  "models": {
    "coast": {"glb": "coast-dawn.glb"},
    "port": {
      "glb": "harbor-dawn.glb",
      "translation_m": [-28, -25.6, 0],
      "rotation_deg": [0, 0, -180],
      "scale": 1
    }
  },
  "contacts": [
    {
      "a": "port:Root.Crown",
      "b": "coast:Island.RootBridge",
      "tolerance_m": 0.02,
      "allow_overlap": true,
      "region_m": {"min": [-40, -15, -16], "max": [-14, -4, -6]}
    }
  ]
}
```

- `models`에는 파일 하나 이상을 넣는다. 모델 이름에는 `:`을 쓰지 않는다. 같은 GLB를 여러 번 배치할 수도 있다. 접합부에 `모델:메시` 형식으로 원본 GLB 노드 이름을 정확하게 쓴다. 파일이 달라도 같은 노드 이름을 구별한다.
- 좌표는 glTF Y축 위쪽, 단위는 미터다. 원점 기준 양수 균일 배율, X → Y → Z축 순서의 오른손 회전, 평행 이동을 적용한다. 생략하면 배율 1, 회전과 이동은 0이다. 위 부두의 `[x,y,z]`는 `[-28-x,-25.6-y,z]`로 배치된다.
- `contacts`는 선택 사항이다. 각 쌍의 `tolerance_m`은 허용할 최대 표면 간격이다. `region_m`을 주면 배치 후 월드 좌표에서 양쪽 삼각형을 상자 경계로 잘라 그 안에서만 검사한다. 한쪽이라도 유효한 표면이 없으면 `indeterminate`로 남긴다.
- `overlap`은 삼각형 표면의 교차 후보이며, `overlap_pairs`는 영역을 자르기 전 원본 삼각형 쌍을 중복 없이 센 값이다. 기본 판정은 `review`다. 의도적으로 묻은 부위는 해당 쌍에만 `allow_overlap: true`를 주면 `allowed_overlap`으로 기록한다.
- 면적이 0인 삼각형은 제외한다. 교차 후보가 없으면 양방향으로 유효한 면의 정점에서 상대 표면까지의 거리를 재고 가장 작은 값을 `gap_estimate_m`에 쓴다. 허용값 이하면 `near`, 초과하면 `gap`이다. 경계에서는 Blender 단정밀도 반올림을 고려해 상대 오차 2⁻²³까지 같은 값으로 처리한다. 모서리끼리 더 가까울 수 있고, 완전한 내부 포함과 같은 평면의 접촉은 놓칠 수 있다. 접합면 전체, 관통 깊이, 수밀성을 보증하지 않는다.

## 회전축과 자세 비교

```json
{
  "models": {
    "flower": {"glb": "vesper.glb", "groups": "groups.json"}
  },
  "poses": {
    "bud": {
      "flower:Vesper.Outer0": -66, "flower:Vesper.Outer1": -66,
      "flower:Vesper.Outer2": -66, "flower:Vesper.Outer3": -66,
      "flower:Vesper.Outer4": -66, "flower:Vesper.Outer5": -66,
      "flower:Vesper.Inner0": -53, "flower:Vesper.Inner1": -53,
      "flower:Vesper.Inner2": -53, "flower:Vesper.Inner3": -53,
      "flower:Vesper.Inner4": -53, "flower:Vesper.Inner5": -53
    },
    "half": {
      "flower:Vesper.Outer0": -33, "flower:Vesper.Outer1": -33,
      "flower:Vesper.Outer2": -33, "flower:Vesper.Outer3": -33,
      "flower:Vesper.Outer4": -33, "flower:Vesper.Outer5": -33,
      "flower:Vesper.Inner0": -26.5, "flower:Vesper.Inner1": -26.5,
      "flower:Vesper.Inner2": -26.5, "flower:Vesper.Inner3": -26.5,
      "flower:Vesper.Inner4": -26.5, "flower:Vesper.Inner5": -26.5
    }
  },
  "views": ["side", "top"]
}
```

- `groups`는 [기존 그룹 설정](groups.md) 파일이다. 또는 `"pivots": "pivots/manifest.json"`으로 같은 원본 GLB에서 `game --pivots`로 만든 매니페스트를 지정한다. 두 옵션은 함께 쓰지 않는다. 매니페스트의 원본 해시가 다르거나 그룹 이름·소속·부모 관계가 잘못되면 중단한다.
- `poses`에는 자세별로 `모델:그룹`과 회전각을 도 단위로 쓴다. 각 자세는 기본 자세인 `original`에서 시작한다. 빠진 그룹은 자체 회전이 0°이고 부모 회전은 따른다. 원본 glTF의 중심과 축에서 자식 회전, 부모 회전, 모델 배치를 순서대로 적용한다.
- 위 예시의 `half`는 두 각도의 절반으로 정한 정지 자세다. 부호를 확인하려면 `bud`를 새 자세 이름으로 복사해 `Outer0`만 66°로 바꿔 본다. 자세마다 같은 파일의 그룹 간 겹침 후보를 `group_overlaps`에 남긴다. 겹침의 의도는 제작자가 판단한다. 미등록 부위나 파일 사이의 관계는 `contacts`로 지정한다.
- `views`를 생략하면 배치에는 사선 `angle`, 자세 비교에는 옆면 `side`(＋Z에서 관찰)와 윗면 `top`(＋Y에서 관찰)을 쓴다. 세 방향을 조합할 수 있다. 한 번의 실행에서 전체 자세가 들어오도록 중심, 폭과 거리를 한 번 계산해 고정한다.

## 결과 읽기

`report.md`에서 800 × 800 PNG와 판정을 비교한다. `scene.json`에는 입력과 이미지의 SHA-256, 배치, 회전축, 카메라, 자세별 그룹 경계와 측정값이 있다. 이미지 이름은 기본 자세부터 `00-angle.png`, `00-side.png`처럼 순번과 시점으로 정한다. 결과는 지정한 정지 자세에 한정된다. 게임 코드의 정점 변형, 자세 사이의 움직임, 실제 게임 조명과 가림은 별도로 확인한다.

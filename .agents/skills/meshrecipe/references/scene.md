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

꽃의 기본 자세, 봉오리, 회전각 절반, 개화율 50%를 비교한다. 아래 각도는 설명을 위한 예시다. 실제 게임에서 계산한 값으로 바꾼다.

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
    },
    "game50": {
      "flower:Vesper.Outer0": -41.25, "flower:Vesper.Outer1": -41.25,
      "flower:Vesper.Outer2": -41.25, "flower:Vesper.Outer3": -41.25,
      "flower:Vesper.Outer4": -41.25, "flower:Vesper.Outer5": -41.25,
      "flower:Vesper.Inner0": -30, "flower:Vesper.Inner1": -30,
      "flower:Vesper.Inner2": -30, "flower:Vesper.Inner3": -30,
      "flower:Vesper.Inner4": -30, "flower:Vesper.Inner5": -30
    }
  },
  "pose_metadata": {
    "half": {"angle_source":"봉오리 각도의 절반"},
    "game50": {"progress":0.5, "angle_source":"게임", "vertex_deformation_applied":true}
  },
  "views": ["side", "top"]
}
```

- `groups`는 [기존 그룹 설정](groups.md) 파일이다. 또는 `"pivots": "pivots/manifest.json"`으로 같은 원본 GLB에서 `game --pivots`로 만든 매니페스트를 지정한다. 두 옵션은 함께 쓰지 않는다. 매니페스트의 원본 해시가 다르거나 그룹 이름·소속·부모 관계가 잘못되면 중단한다.
- `poses`에는 자세별로 `모델:그룹`과 회전각을 도 단위로 쓴다. 각 자세는 기본 자세인 `original`에서 시작한다. 빠진 그룹은 자체 회전이 0°이고 부모 회전은 따른다. 원본 glTF의 중심과 축에서 자식 회전, 부모 회전, 모델 배치를 순서대로 적용한다.
- 위 예시의 `half`는 두 각도의 절반으로 정한 정지 자세다. 부호를 확인하려면 `bud`를 새 자세 이름으로 복사해 `Outer0`만 66°로 바꿔 본다. 자세마다 같은 파일의 그룹 간 겹침 후보를 `group_overlaps`에 남긴다. 겹침의 의도는 제작자가 판단한다. 미등록 부위나 파일 사이의 관계는 `contacts`로 지정한다.
- `views`를 생략하면 배치에는 사선 `angle`, 자세 비교에는 옆면 `side`(＋Z에서 관찰)와 윗면 `top`(＋Y에서 관찰)을 쓴다. 세 방향을 조합할 수 있다. 한 번의 실행에서 전체 자세가 들어오도록 중심, 폭과 거리를 한 번 계산해 고정한다.

### 자세별 게임 정보 기록

게임에서 계산한 실제 회전각을 `poses`에 입력한다. 선택 사항인 `pose_metadata`에는 같은 자세 이름을 쓰며 필요하면 `original`도 지정할 수 있다. 각 자세에는 아래 항목을 하나 이상 입력한다.

| 항목 | 의미 |
| --- | --- |
| `progress` | 개화율 등 게임 진행률을 0 이상 1 이하의 수로 입력한다. |
| `angle_source` | 각도를 어떻게 얻었는지 빈칸이 아닌 문자열로 적는다. |
| `vertex_deformation_applied` | 게임에서 정점 변형을 적용했으면 `true`, 적용하지 않았으면 `false`로 지정한다. 모르면 생략한다. |

위 예시의 `half`는 바깥 꽃잎을 −33° 회전하고 개화율은 지정하지 않았다. `game50`은 개화율 50%에서 입력한 각도가 −41.25°다. 두 경우 모두 입력한 각도를 그대로 적용한다. 진행률에 따른 각도 계산과 정점 변형은 게임에서 처리한다.

`report.md`의 표에는 자세별 입력 정보가 표시되고 빠진 값은 미지정으로 남는다. `scene.json`에는 이름별 `pose_metadata`와 해당 `results` 항목의 `pose_metadata`가 함께 기록된다. 입력한 정보가 실제 동작에 미치는 영향은 게임에서 확인한다.

## 결과 읽기

`report.md`에서 800 × 800 PNG와 판정을 비교한다. `scene.json`에는 입력과 이미지의 SHA-256, 배치, 회전축, 카메라, 자세별 그룹 경계와 측정값이 있다. 이미지 이름은 기본 자세부터 `00-angle.png`, `00-side.png`처럼 순번과 시점으로 정한다. 결과는 지정한 정지 자세에 한정된다. 게임 코드의 정점 변형, 자세 사이의 움직임, 실제 게임 조명과 가림은 별도로 확인한다.

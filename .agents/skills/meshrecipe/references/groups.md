# GLB 그룹 초안과 경계 검사

기존 정적 모델에서 이름 목록, 카메라용 경계, 피벗에서 중심까지의 벡터, 부품별 삼각형 수를 확인한다. 스킬 폴더에서 실행한다. Blender를 실행하거나 GLB를 다시 내보내지 않는다.

```powershell
python -B scripts/job.py inspect --glb model.glb --groups groups.json
python -B scripts/job.py inspect --glb model.glb --groups wings.json --group-by-prefix --out draft
python -B scripts/job.py inspect --glb model.glb --groups draft/groups.json --out measured
```

`--out`을 생략하면 JSON을 화면에 출력한다. `--compact`로 공백을 줄일 수 있다. `--out`은 새 폴더에 `inspect.json`을 저장한다. `--group-by-prefix`도 지정하면 같은 폴더에 편집할 수 있는 `groups.json`을 추가한다. 원본과 입력 그룹 파일은 그대로 둔다.

## 명시한 자식을 먼저 배정하기

`wings.json`에 다음처럼 가동부를 지정할 수 있다. 날개 노드와 부모 그룹의 다른 노드가 실제 GLB에 있어야 한다.

```json
{
  "Tern.WingL": {
    "nodes": ["Tern.WingL"],
    "kind": "hinge",
    "parent": "Tern",
    "center": [0, 1.05, -0.28],
    "axis": "x"
  }
}
```

- `--groups`만 주면 지정한 그룹만 측정한다. 목록에 없는 노드는 `body`에 남는다. 두 그룹 옵션을 모두 생략하면 전체가 `body`다.
- `--group-by-prefix`는 직접 지정한 노드와 축·중심·부모를 유지하고 남은 노드를 첫 마침표 앞 이름으로 묶는다. `Tern.Body`는 부모 `Tern`에 들어간다. `Parasol.Leaf.001`이 추가되면 기존 `Parasol` 목록에만 더한다. 새 그룹은 `generic`으로 시작한다.
- 마침표가 없거나 이름의 일부가 비었을 때, 대소문자만 다른 이름이나 접두사가 겹칠 때, 명시한 자식 그룹과 소속이 모호할 때는 `issues`에 노드 이름과 사유를 기록하고 `body`로 남긴다. 원본 노드명이 정확히 중복되면 이름으로 구분할 수 없어 중단한다. 설정 파일의 중복 키·중복 배정·누락 노드·부모 순환도 오류다.
- 예를 들어 `Tern.WingL.Hinge`를 별도 그룹에 배정했다면 새 `Tern.WingL.Panel`은 앞의 두 이름이 같아 배정을 보류한다. `Tern.Winglet.Panel`은 그대로 `Tern`에 들어간다.
- `inspect.json`의 `group_draft` 또는 별도 `groups.json`을 검토한다. 카메라용 묶음은 그대로 검사에 써도 된다. [게임 패키지](game.md)에 전달할 때는 고정 그룹을 제외하고 가동부와 부모 관계를 확인한다. 초안이 자동으로 게임 설정을 바꾸지는 않는다.

## 경계와 삼각형 수 읽기

- 좌표는 glTF Y축 위쪽, 단위는 미터다. 전체와 각 `groups` 항목, `body`의 `bounds`에 축별 `min`, `max`, `center`, `size`를 기록한다. 삼각형이 참조한 정점만 사용한다. 평평한 축의 크기는 0이고 비어 있는 `body.bounds`는 `null`이다.
- `groups.Tern.pivot`은 [게임용 피벗](game.md)과 같은 규칙으로 계산한다. `pivot_to_center`는 `bounds.center - pivot`이다. 피벗만 바꾸면 경계와 크기는 그대로 유지된다.
- 그룹의 경계와 `triangles`에는 그 그룹에 직접 속한 노드만 포함한다. 부모 합계에 자식을 더하지 않는다. 각 노드의 모든 삼각형 프리미티브를 합산한다. 같은 메시를 공유해도 화면에 배치되는 노드마다 한 번씩 계산한다.
- `game`에서 피벗이나 충돌체를 요청하면 `manifest.json`의 각 `levels[i]`에 단계별 `group_triangles`와 `body_triangles`가 들어간다. 그룹별 합에 나머지 노드 수치인 `body_triangles`를 더하면 그 단계의 `triangles`와 일치한다. `parts.group_triangles_include_children`은 `false`다.
- 입력은 [game](game.md)과 같은 독립 루트 메시 형식이다. 검사에서는 게임용 GLB의 공유 메시와 노드 평행 이동도 읽는다. 회전·축척·자식 변환이 남은 GLB는 지원하지 않는다. 고정 메시 병합으로 이름이 사라졌다면 병합 전 파일에서 그룹 초안을 만든다.

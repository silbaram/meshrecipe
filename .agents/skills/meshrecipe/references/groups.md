# GLB 그룹 초안과 경계 검사

기존 정적 모델에서 이름 목록, 카메라용 경계, 피벗에서 중심까지의 벡터, 부품별 삼각형 수를 확인한다. 스킬 폴더에서 실행한다. Blender를 실행하거나 GLB를 다시 내보내지 않는다.

```powershell
python -B scripts/job.py inspect --glb model.glb --groups groups.json
python -B scripts/job.py inspect --glb model.glb --groups wings.json --group-by-prefix --out draft
python -B scripts/job.py inspect --glb model.glb --groups draft/groups.json --out measured
```

`--out`을 생략하면 JSON을 화면에 출력한다. `--compact`로 공백을 줄일 수 있다. `--out`은 새 폴더에 `inspect.json`을 저장한다. `--group-by-prefix`도 지정하면 같은 폴더에 편집할 수 있는 `groups.json`을 추가한다. 원본과 입력 그룹 파일은 그대로 둔다. 화면 요약과 저장 파일 모두 `issues`를 포함한다. 접두사 문제가 보고되지 않으면 빈 배열이다. 실제로 접두사 분류를 실행했는지는 저장 파일의 `group_draft` 유무로 확인한다.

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
- 그룹 별칭도 첫 마침표 앞 이름으로 검사한다. 별칭 `BOAT.Wing`과 노드 `Boat.Wing`처럼 대소문자가 다르면 초안 작성과 이전 설정 비교에서 모두 부모 `Boat`를 자동으로 정할 수 없다. 별칭의 대소문자를 맞추거나 부모 그룹과 그 구성 노드를 직접 지정한다.
- 예를 들어 `Tern.WingL.Hinge`를 별도 그룹에 배정했다면 새 `Tern.WingL.Panel`은 앞의 두 이름이 같아 배정을 보류한다. `Tern.Winglet.Panel`은 그대로 `Tern`에 들어간다.
- `Door`처럼 마침표가 없는 노드를 같은 이름의 그룹에 지정하거나 자동으로 감지한 경우에도 `Door.Handle`과 `Door.Panel`을 별도로 유지한다. 문과 함께 움직이려면 `{"Door":["Door","Door.Handle","Door.Panel"]}`처럼 직접 배정한다.
- `inspect.json`의 `group_draft` 또는 별도 `groups.json`을 검토한다. 카메라용 묶음은 그대로 검사에 써도 된다. [게임 패키지](game.md)에 전달할 때는 고정 그룹을 제외하고 가동부와 부모 관계를 확인한다. 초안이 자동으로 게임 설정을 바꾸지는 않는다.

## 초안 사이의 변경 확인

잎을 추가한 뒤 이전 설정을 적용하려면 `--groups`로 기존 초안을 지정하고 `--group-by-prefix`로 새 노드를 배정한다. 두 그룹 파일을 대조할 때는 이전 파일을 `--previous-groups`로 지정한다. 이 옵션은 비교 기준만 정하며 `--groups` 또는 `--group-by-prefix`와 함께 사용한다.

```powershell
python -B scripts/job.py inspect --glb updated.glb --groups draft/groups.json --group-by-prefix --out refreshed
python -B scripts/job.py inspect --glb updated.glb --groups edited.json --previous-groups draft/groups.json --out changes
```

`--groups`와 `--group-by-prefix`를 함께 쓰면 기본 비교 기준은 입력한 그룹 설정이다. `--previous-groups`에 같은 설정을 다시 지정해도 결과는 같다. 두 경우 모두 현재 GLB에서 접두사로 그룹을 채운 뒤 부모 관계를 검사한다. `inspect.json`의 `group_changes`에서 두 항목을 확인한다.

- `membership`에는 그룹별 변경 전후 노드 수와 추가·제거된 이름이 들어간다. 잎 하나로 `Parasol`만 10개에서 11개로 늘고 경첩 설정은 유지됐는지 확인한다.
- `manual_pivots`에는 직접 지정한 `center`, `axis`, `parent`의 변경을 기록한다. 축은 단위 벡터로 비교한다. 수동 지정을 해제하면 자동 추정값이 같아도 변경으로 표시한다. `--out`을 쓰면 화면 요약의 `changed_groups`에 두 항목별로 변경된 그룹 수가 나온다.

비교에만 쓰는 이전 파일에는 이미 삭제된 노드가 있어도 된다. `wings.json`처럼 자식만 지정한 파일도 `Tern` 접두사가 통째로 사라진 뒤에 비교할 수 있다. 부모 그룹을 생략했다면 이전 파일의 그룹과 노드 이름에서만 부모를 추론한다. 이름 일부가 비거나 앞뒤에 공백이 있으면 해당 이름으로 부모를 추론하지 않는다. `Boat.Wing`과 `BOAT.Trim`처럼 접두사의 대소문자가 충돌하거나 같은 이름의 노드가 다른 그룹에 배정되어 있다면 부모 그룹을 직접 명시한다. 순환 검사는 자동으로 지정되는 tilt와 pan의 부모 관계까지 포함한다. `--groups`로 적용하는 파일에서는 없어진 이름을 갱신하거나 제거한다.

## 경계와 삼각형 수 읽기

각 부품의 치수를 보려면 `python -B scripts/job.py inspect --glb model.glb --node-bounds --out dimensions`를 실행한다. `dimensions/inspect.json`에서 `node_bounds["Island.Rock"].size`처럼 정확한 노드 이름으로 찾는다. 같은 메시를 공유해도 노드별 평행 이동을 반영한다. 이 옵션은 그룹 구성과 삼각형 수를 바꾸지 않는다.

- 좌표는 glTF Y축 위쪽, 단위는 미터다. 전체와 각 `groups` 항목, `body`의 `bounds`에 축별 `min`, `max`, `center`, `size`를 기록한다. 삼각형이 참조한 정점만 사용한다. 평평한 축의 크기는 0이고 비어 있는 `body.bounds`는 `null`이다.
- `groups.Tern.pivot`은 [게임용 피벗](game.md)과 같은 규칙으로 계산한다. `pivot_to_center`는 `bounds.center - pivot`이다. 피벗만 바꾸면 경계와 크기는 그대로 유지된다.
- 그룹의 경계와 `triangles`에는 그 그룹에 직접 속한 노드만 포함한다. 부모 합계에 자식을 더하지 않는다. 각 노드의 모든 삼각형 프리미티브를 합산한다. 같은 메시를 공유해도 화면에 배치되는 노드마다 한 번씩 계산한다.
- `game`에서 피벗이나 충돌체를 요청하면 `manifest.json`의 각 `levels[i]`에 단계별 `group_triangles`와 `body_triangles`가 들어간다. 그룹별 합에 나머지 노드 수치인 `body_triangles`를 더하면 그 단계의 `triangles`와 일치한다. `parts.group_triangles_include_children`은 `false`다.
- 입력은 [game](game.md)과 같은 독립 루트 메시 형식이다. 검사에서는 게임용 GLB의 공유 메시와 노드 평행 이동도 읽는다. 회전·축척·자식 변환이 남은 GLB는 지원하지 않는다. 병합으로 부품 이름이 사라졌다면 개별 치수는 병합 전 파일에서 확인한다. 게임이 접두사로 그룹을 찾는다면 [고정 메시 병합](budget.md)에 `--merge-by-prefix`를 추가하고 병합 결과에서 그룹 초안을 다시 만든다.

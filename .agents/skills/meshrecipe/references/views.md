# 부품 확대와 게임 캡처

[제작 준비](run.md#준비)에서 정한 `$s`, `$runner`, `$job`을 사용한다. 아래 두 작업은 독립적이다. 기존 4면 검수와 채택본은 보존하고 새 경로에 출력한다.

## 부품별 고정 카메라

`inspect --job $job --stage base`로 메시 이름을 확인한다. 다음 예시를 실제 이름으로 바꿔 `$job/views.json`에 저장한다.

```json
{
  "views": [
    {"name":"종꽃 사선","prefix":"Bloom.","eye":[0,-1,0.15],"hide_others":true},
    {"name":"고래 좌측","prefix":"Whale.","eye":[1,0,0],"hide_others":true},
    {"name":"고래 우측","prefix":"Whale.","eye":[-1,0,0],"hide_others":true}
  ],
  "checks": []
}
```

```powershell
python -B $runner surface --job $job --checks "$job/views.json" --out "$job/closeups-01"
```

- `prefix`는 대소문자를 구별해 이름 앞부분을 검사한다. 대신 `"collection":"Garden"`을 쓰면 각 후보의 검증된 `model.blend`에서 해당 컬렉션과 하위 컬렉션의 보이는 메시 이름을 얻는다. 렌더에는 다시 불러온 GLB를 쓴다. 선택 결과가 비면 중단한다.
- `eye`는 Blender 월드의 중심에서 카메라로 향하는 방향이다. 초안에서 선택한 메시 전체의 경계 중심을 구하고, 투영한 경계가 들어오도록 화면 폭을 필요한 폭의 1.1배로 잡는다. 이후 후보에는 같은 중심·폭·방향·거리를 적용한다. `center_mm` 또는 `span_mm`로 자동값을 재정의할 수 있다. [수동 시점과 광선 검사](hard_surface.md#근접-검수)도 섞어 쓸 수 있다.
- `hide_others`의 기본값은 `false`다. `true`는 해당 화면에서만 다른 부품을 숨긴다. 광선 측정에는 전체 장면을 사용한다. 부품 시점만 필요하면 `checks`를 빈 배열로 둔다.
- 새 폴더의 `report.md`에서 후보별 PNG와 잘림 가능성을 대조한다. `surface.json`의 각 후보 `views`에 선택한 `meshes`와 실제 `camera`가 들어 있다. 보강본이 잘리면 중심·폭을 조정하고 모든 후보를 새 폴더로 다시 출력한다.
- `inspect --job $job --brief --surface "$job/closeups-01"`은 초안의 선택 부품 경계와 잘림 가능성이 있는 시점 이름을 전달한다. 컬렉션을 쓴 뒤 편집본이 바뀌었거나 부품·카메라 기록이 누락되면 다시 검수한다.

## 게임 화면을 포함한 비교 HTML

같은 카메라와 이동 위치에서 직접 찍은 화면을 시점별로 짝짓는다. 다음 예시를 `captures.json`으로 저장한다. `name`은 고유해야 하고 `caption`은 생략할 수 있다. PNG·JPEG 상대 경로는 JSON이 있는 폴더 기준이다.

```json
[
  {"name":"출발","base":"before/opening.png","refined":"after/opening.jpg","caption":"돛 끝과 바위의 윤곽"},
  {"name":"절벽 옆","refined":"after/turn.jpg"},
  {"name":"접안 직전","base":null,"refined":"after/arrival.jpg","caption":"가까운 등불과 돛의 가림"}
]
```

```powershell
$a = (Get-Content -Raw "$job/base/result.json" | ConvertFrom-Json).run
$b = (Get-Content -Raw "$job/refined/result.json" | ConvertFrom-Json).run
python -B "$s/compare.py" --base "$job/base/$a/review" --refined "$job/refined/$b/review" --reference $art --labels 초안 보강본 --game-views captures.json --out "$job/game-01/compare.html"
```

`--reference`에는 시안 한 장 또는 4면 시안 폴더를 준다. 게임 화면은 형상 검사와 구분해 HTML 아래에 나란히 넣는다. 누르면 원본을 확대한다. 생략하거나 `null`로 둔 쪽은 **미확인**, 파일이 없으면 **미확인 · 파일 없음**으로 표시한다. 캡처 파일의 종료 표식이 누락되면 HTML 생성을 중단한다. 브라우저에서 읽을 수 없는 화면도 미확인으로 표시한다. 캡처 시점의 일치 여부와 실제 가림은 사람이 판정한다. 기존 HTML 경로를 출력으로 지정하면 중단한다.

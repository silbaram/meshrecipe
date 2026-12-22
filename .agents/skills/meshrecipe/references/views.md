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

## 정적 렌더의 구도와 크기 맞추기

새 `review.py`는 `audit.json`의 `image_sha256`에 각 시점의 PNG 해시를 기록한다. `compare.py`는 HTML에 넣는 렌더와 해당 시점의 해시를 대조하므로 같은 해상도의 다른 시점이나 버전을 잘못 복사해도 중단한다. 이미지 해시가 없는 이전 기록은 계속 읽을 수 있지만 이미지가 원본인지 확인할 수 없다.

`compare.py`는 양쪽 카메라 기록과 비교 대상 PNG의 크기를 확인한다. 같은 폴더의 `frame.json`과 `audit.json` 중 한쪽에만 있는 설정이나 시점도 검사에 사용한다. 두 파일에 같은 항목이 서로 다르게 기록됐거나 이미지 크기가 맞지 않거나 렌더 PNG의 끝부분이 누락되면 중단한다. 기록한 `frame`이 `null`이거나 비어 있거나 좌표에 `true`나 `false`가 들어 있어도 중단한다.

두 렌더의 크기가 같으면 A와 B가 공통으로 기록한 카메라 설정과 시점 중 값이 다른 항목을 명령창과 HTML에 표시한다. 한쪽 기록에서 일부 항목만 빠졌다면 구도 일치를 확인할 수 없다고 안내한다. 겹쳐 보기 전에 구도를 맞춘다.

`job.py run`에서는 초안 단계에서 `--size`를 정하면 보강 단계가 초안의 구도를 자동으로 재사용한다. 단색 재질의 편집본 두 개를 따로 검수할 때는 아래 파일명을 실제 경로로 바꾸고 새 폴더를 지정한다. `blender`는 PATH에 등록되어 있어야 한다.

```powershell
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P "$s/review.py" -- --blend base.blend --out A --size 960
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P "$s/review.py" -- --blend refined.blend --out B --frame "A/frame.json"
```

B는 A의 카메라와 렌더 크기를 그대로 사용한다. B에서 `--size`를 따로 지정한다면 A와 같은 정수(64~8192)를 쓴다. `compare.py`에는 두 폴더를 `--base A --refined B`로 넘긴다. 중요한 부분이 잘렸다면 A에서 `--padding`을 늘려 두 모델을 다시 렌더한다.

## 게임 화면을 포함한 비교 HTML

같은 카메라와 이동 위치에서 직접 찍은 화면을 시점별로 짝짓는다. 다음 예시를 `captures.json`으로 저장한다. `name`은 고유해야 하고 `caption`은 생략할 수 있다. PNG·JPEG 상대 경로는 JSON이 있는 폴더 기준이다.

```json
[
  {
    "name":"출발","base":"before/opening.png","refined":"after/opening.jpg","caption":"돛 끝과 바위의 윤곽",
    "base_meta":{"camera_matrix":[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,2,5,1],"fov_deg":55,"subject_position_m":[10,0,12]},
    "refined_meta":{"camera_matrix":[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,2,5,1],"fov_deg":65,"subject_position_m":[10,0,12]}
  },
  {"name":"절벽 옆","refined":"after/turn.jpg"},
  {"name":"접안 직전","base":null,"refined":"after/arrival.jpg","caption":"가까운 등불과 돛의 가림"}
]
```

```powershell
$a = (Get-Content -Raw "$job/base/result.json" | ConvertFrom-Json).run
$b = (Get-Content -Raw "$job/refined/result.json" | ConvertFrom-Json).run
python -B "$s/compare.py" --base "$job/base/$a/review" --refined "$job/refined/$b/review" --reference $art --labels 초안 보강본 --game-views captures.json --out "$job/game-01/compare.html"
```

`--reference`에는 시안 한 장 또는 4면 시안 폴더를 준다. 게임 화면은 형상 검사와 구분해 HTML 아래에 나란히 넣는다. 누르면 원본을 확대한다. 기존 HTML 경로를 출력으로 지정하면 중단한다.

### 촬영 조건 대조

촬영 시점의 `base_meta`와 `refined_meta`를 선택적으로 기록한다. 두 화면에서 월드 좌표축과 단위를 통일한다. 위 예시에서는 화각만 55°에서 65°로 달라졌다. 두 화면이 모두 1280 × 720이어도 화각 불일치가 표시된다.

| 항목 | 각 화면에 입력할 값 |
| --- | --- |
| `camera_matrix` | 카메라 월드 행렬을 열 우선 순서로 펼친 숫자 16개 |
| `fov_deg` | 수직 화각을 도 단위로 입력한다. 0°보다 크고 180°보다 작아야 한다. |
| `subject_position_m` | 배 등 피사체의 월드 위치를 미터 단위의 `[x,y,z]`로 입력한다. |

HTML의 시점별 요약에 `data-status`를 기록한다. 해상도가 같고 세 항목 모두 성분별 절대 차이가 0.000001 이하면 일치(`match`)다. 차이가 확인되면 불일치(`mismatch`)와 해당 항목을 표시한다. 이미지가 빠졌거나 해상도를 알 수 없거나 촬영 정보가 없으면 미검증(`unverified`)이다. 일부 정보만으로도 차이를 확인할 수 있지만 전체 일치 판정은 보류한다. 설명과 제공된 화면은 유지한다. 입력한 값만 대조하며 형상 검사 결과는 바뀌지 않는다.

허용 오차는 JSON에 적힌 소수 그대로 비교한다. 예를 들어 카메라 위치가 5에서 5.000001로 바뀌면 허용 범위 안이고, 5.000001000000001로 바뀌면 범위를 벗어난다.

PNG와 JPEG의 EXIF 방향이 회전이나 반전을 지정하거나 방향 정보를 읽을 수 없으면 원본을 표시하고 해당 쌍을 미검증으로 남긴다. EXIF 방향 정보가 없거나 기본 방향(1)이면 그대로 대조한다.

생략하거나 `null`로 둔 쪽은 **미확인**, 파일이 없으면 **미확인 · 파일 없음**으로 표시한다. 캡처 파일의 종료 표식이 누락되면 HTML 생성을 중단한다. 브라우저에서 읽을 수 없는 화면도 미확인으로 표시한다. 구도와 실제 가림은 화면을 보고 판단한다.

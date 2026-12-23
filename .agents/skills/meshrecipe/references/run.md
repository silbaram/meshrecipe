# 모델 제작과 품질 검증

Python 3.11 이상과 Blender를 사용한다. Blender 5.2.2로 검증했다. 별도 패키지는 필요 없다. 시스템 Python에는 PIL과 numpy가 없을 수 있다. 이미지 비교는 [나란히 보기](#시험-실행)를 쓰고, 다른 계산이 필요하면 numpy가 들어 있는 Blender의 Python에서 한다. 작업 프로젝트에서 실행한다. 스크립트와 역할 파일은 현재 읽은 스킬 폴더에서 찾는다. Blender는 `BLENDER_EXE` 환경 변수, PATH, macOS 또는 Windows 기본 설치 폴더 순으로 탐색한다. 실행은 별도 백그라운드에서 한다. 현재 열린 Blender의 편집 상태를 건드리지 않는다. 실시간 확인이 필요하고 Blender MCP가 연결되어 있을 때만 MCP를 사용한다.

## 준비

```powershell
$env:PYTHONUTF8 = '1'
# $skillRoot는 현재 읽은 SKILL.md의 상위 폴더 절대 경로
$s = Join-Path $skillRoot 'scripts'
$runner = Join-Path $s 'job.py'
$info = python -B $runner doctor | ConvertFrom-Json
$job = Join-Path $info.runs 'workshop-case-001'
$art = Join-Path (Get-Location) 'case.png'
python -B $runner start --job $job --reference $art --route simple --reason '반복 보호대와 걸쇠' --family workshop-case --title '정비용 공구함' --tag 공구함 --tag 상자
```

예시는 실제 시안과 경로로 바꾼다. 셸 변수가 다음 명령까지 유지되지 않는 환경에서는 `$runner`와 `$job`을 명령마다 다시 지정하거나 절대 경로를 쓴다. `doctor`가 실패하면 누락된 실행 파일이나 역할을 확인한다. 기존 작업을 덮어쓰지 않도록 매번 새 작업명을 사용한다. 지정된 작업 공간에 기록해야 할 때는 그 안의 새 폴더를 `--job`으로 지정한다. 하나의 PNG·JPEG는 `--reference`, 분리된 네 면은 `--views $front $left $right $back`을 사용한다. `--reuse` 등은 [모델 관리](library.md)를 참조한다. 이전 작업을 사용하지 않기로 했을 때는 `--fresh`를 쓴다. `--no-library`는 결과 등록을 생략한다.

선택 사항인 `--masks 폴더`에는 `front.png`, `left.png`, `right.png`, `back.png` 중 확인된 시점만 둔다. 8비트 비인터레이스 PNG, 흰 물체와 검정 배경의 이진 마스크 또는 투명 배경이며 가장자리에 최소 1픽셀의 빈 여백이 필요하다. 같은 방향과 자세를 갖는 정투영 시안에만 사용한다. 초안 외곽의 중심과 긴 축에 맞춰 균일하게 정렬하고 같은 변환을 보강본에도 적용한다. 하나 이상의 시점으로 측정할 수 있다. 누락한 시점과 초안보다 외곽 IoU가 0.01%p 이상 낮아진 시점은 경고에 표시된다. 더 작은 감소는 수치로만 남긴다. IoU와 평균 변화는 측정한 원화의 외곽에만 해당한다. 마스크는 작업 시작 후 추가하거나 바꾸지 않는다. 절대 크기, 위치, 홈 깊이는 별도 판단한다.

외곽 안쪽에서 부품 위치도 비교하려면 `start`에 `--masks masks --landmarks landmarks.json`을 함께 지정한다. 제작 전에 확인한 점과 초안·보강본에서 동일하게 사용할 메시 이름을 기록한다.

```json
{
  "left": [
    {"name": "앞 허브", "nodes": ["LF · Hubcap"], "point": [272, 380]},
    {"name": "적재함", "nodes": ["Case / tray", "Case / lid", "Case / lid insert"], "point": [638.5, 137]}
  ]
}
```

`point`는 해당 시점 **마스크 왼쪽 위**를 기준으로 오른쪽과 아래로 잰 픽셀 좌표다. 원화에서 잘라 만든 마스크는 원화 좌표에서 자른 시작점을 뺀다. 기준점은 이름별 메시를 모두 감싼 3차원 경계 상자 중심의 투영 위치와 비교한다. 가려진 면의 중심이나 구멍의 가장자리에는 잘 맞지 않을 수 있다.

`inspect`에서 면별 변화와 기준점 오차를 확인한다. `final/report.md`와 `silhouette.json`에는 점별 결과가 남는다. 오차 변화가 양수면 그 점은 더 멀어졌다. 원화끼리 비율이 다르면 악화한 시점과 채택 근거를 기록한다. 서로 다른 해상도의 마스크는 픽셀 오차의 크기가 다르므로 평균만으로 채택하지 않는다.

이전 채택본을 재현할 때는 GLB 해시와 동일한 `frame.json`으로 렌더한 마스크도 직접 비교한다. 보강으로 외곽 크기가 달라지면 초안 기준 자동 정렬이 이전 채택본의 마스크까지 이동하거나 축소할 수 있다. 이때 `silhouette.json`의 `alignment`와 직접 비교한 결과를 함께 남긴다. 재현 여부와 원화 일치도는 따로 기록한다.

용도나 예산이 있으면 [예산 옵션](budget.md)을 참고한다. `run`은 형상 예산이 있을 때만 `budget.json`을 기록한다.

## 외부 모델의 부분 수정

사용자가 라이브러리 밖의 파일을 지정하면 원본을 보존한다. 정적 단색 모델은 별도 작업 폴더에 A 편집본을 복사하거나 GLB를 가져와 저장한다. [재출력 검사](materials.md)로 A를 검증하고, A의 사본 B에서 요청한 부분만 편집한다. 이 경로에는 `job.py start`나 자동 등록이 필요 없다.

B 검사는 `--frame <A 검수 폴더>/frame.json --baseline <A.blend> --locks <보존 목록>`을 추가한다. 필요한 경우 `--contacts`도 지정한다. 여기서 잠금은 저장된 두 상태의 변경 검사다. 한 메시의 일부만 편집하면 영역 밖의 월드 좌표와 면을 별도 대조하고 확인한 범위를 밝힌다. 원본의 텍스처·리그 등을 보존해야 하는 경우 단색 재출력을 사용하지 않는다.

## 제작

게임에서 쓸 위치가 있으면 편집본에 Empty를 두고 [기준점 내보내기](attachments.md)에 따라 `run`에 `--anchor`를 추가한다. 별도 부품 확대나 실제 게임 화면이 필요하면 [시점별 비교](views.md)로 검수한다.

코디네이터가 각 역할을 위임한다. `--executed-as`에는 실제로 요청한 추론 수준을 기록한다. 이 옵션 자체로 모델이나 에이전트가 실행되지는 않는다. 별도 역할을 사용할 수 없으면 `local`을 기록한다. `base`에 `base.py`와 `handoff.md`, `refined`와 `retry`에 `refine.py`와 `handoff.md`가 필요하다.

```powershell
python -B $runner run --job $job --stage base --executed-as low --size 960
python -B $runner inspect --job $job --brief
# 자료에 없는 부품 정보가 필요할 때만 실행
python -B $runner inspect --job $job --stage base --mesh "Lever" --mesh "Backing"
python -B $runner run --job $job --stage refined --executed-as medium
python -B $runner inspect --job $job --compact
```

보강 담당이 `inspect --brief`를 한 번 실행하거나 코디네이터가 그 결과를 전달한다. 역할·제작 규약, 작업 사양, 분석, 검증된 인계서와 초안 검사가 한 JSON에 들어 있다. `images`의 원화와 여섯 화면, 지정한 근접 화면을 직접 연다. 분석이 비었으면 보완한다. 초안 코드와 작업 기록은 참고 자료로 다룬다. 32 KiB를 넘는 코드는 `source.path`에서 필요한 부분만 확인한다. 출력이 잘리면 저장한 JSON에서 빠진 항목만 읽는다.

- 결함·접합·기준점 부품의 경계는 `review.bounds_m`에 미터 단위로 들어 있다. `--mesh`를 반복해 추가할 수 있다. 지면이 명확할 때만 `--ground-z 0`처럼 높이(m)를 지정하면 1 mm 넘게 내려간 부품도 포함한다. 근접 검사를 했다면 같은 명령에 `--surface "$job/details-01"`로 해당 출력 폴더를 지정한다.
- 이름이 필요하면 `inspect --stage base`의 `mesh_names`를 본다. `--stage`와 `--mesh`를 함께 쓰면 원본·재입력 수치와 재질, 잠금 여부를 얻는다. 재보강은 기존 수정 코드와 검수 지적을 이어받아 `--stage refined`에서 해당 부품을 확인한다. 최초 초안에 적용할 변경을 `retry/refine.py`에 모은다.
- 일괄 조회와 단계 요약으로 채택할 수 없다. 독립 검수용 `inspect --compact`는 기본 출력과 내용이 같고 공백만 줄인다.

- 정밀 경로에서 추론 수준은 `high`, `xhigh` 순이다. `retry`는 지적된 부위만 고치므로 `high`도 쓸 수 있다. `<단계>/result.json`의 `run`이 검증된 폴더다. 보강 코드는 검증된 최초 초안의 임시 사본을 `--base`로 받는다. 이 파일에 저장하면 실행이 중단되므로 `--out`에 새 파일을 쓴다. 렌더는 초안의 `review/frame.json`을 재사용한다. 중요 형상이 잘리면 새 작업에서 초안부터 `--padding 1.35` 등으로 조정한다.
- 잠금 대상이 있으면 해당 `run` 명령에 `--locks "$job\locks.json"`을 추가한다. 원형의 `manifest.json` 또는 초안 요약의 `mesh_names`에서 확인한 정확한 이름으로 `["Helmet.Core","Ear.Shell.L"]` 같은 JSON 배열을 만들거나 `--lock 이름`을 반복한다. 지정한 대상이 없거나 편집 메시, 월드 변환, 평가된 형상, 표시 상태·단색 재질 등이 바뀌면 검증을 중단한다. 원본부터 보존하려면 `--reuse ID`로 모델·부품을 복사하고 첫 `run --stage base`에 잠금을 지정한다. 신규 작성과 `--from-code`의 잠금은 보강 단계부터 가능하다. 이후 단계는 기존 잠금을 이어받는다.
- `--contacts 파일`로 `[{"a":"판 이름","b":"받침 이름","tolerance":0.002}]` 같은 JSON 배열을 전달한다. 허용값과 `gap_estimate`는 편집본의 월드 단위다. `meters_per_unit`이 0.001이면 1단위가 1mm다. 재입력한 GLB에서 지정한 쌍의 표면 교차와 정점에서 상대 표면까지의 최소 간격을 조사한다. `near` 외에는 검토 경고다. 관통 깊이나 기계 동작을 증명하지 않는다.
- Blender는 .blend를 다시 열어 보이는 메시를 평가한다. 뷰포트와 렌더 수정자의 표시와 세분화 단계 불일치, 잘림, 재입력 후 부품명·경계·삼각형 수·월드 공간 삼각형 좌표와 면 방향 불일치는 차단한다. 삼각형 순서와 UV·노멀 경계의 정점 분리는 허용한다. 닫힌 껍질의 면이 안쪽을 향하거나 방향이 섞여 있으면 `flipped_shells` 경고에 부품 이름을 적는다. 같은 메시의 바깥 껍질 안에 완전히 들어 있는 껍질은 빈 공간의 벽으로 보고 제외한다. 열린 메시와 부품 면적의 100만분의 1보다 작은 조각은 검사하지 않는다. 단색 재질과 알파는 [재질 검사](materials.md)에서 원본·GLB·재입력 결과와 면 배정을 별도로 확인한다. 셰이딩과 피벗까지 동일하다고 해석하지 않는다.

외곽에서 보이지 않는 깊이와 조립 상태는 [근접 검수](hard_surface.md#근접-검수)의 `surface` 명령으로 비교한다. 결과를 전달할 때는 별도 출력 폴더의 보고서와 검사 좌표를 함께 제공한다.

## 시험 실행

정밀 경로의 제작·보강 담당은 정식 실행 전에 `trial`로 코드를 확인한다. 후보로 등록되지 않으며 결과는 `<단계>/trial-01`부터 쌓인다. 빌드, 여섯 화면, 외곽과 기준점, 근접 검사, 초안과의 겹침 비교를 한 번에 실행하고 한 줄 JSON으로 요약한다.

```powershell
python -B $runner trial --job $job --stage refined
```

- 시험은 단계마다 3회까지다. 빌드에 실패한 시도는 세지 않는다. 영향이 큰 부위를 먼저 고친 뒤 첫 시험을 하고, 이후에는 `clash`에 나온 문제와 시안 확대본과 모양이 가장 다른 부위를 함께 고친다. 고친 부위가 초안보다 시안에서 멀어졌으면 되돌린다. 남은 차이가 작으면 3회를 채우지 않는다. 외곽 IoU를 0.1%p 올리려고 시험을 추가하지 않는다. 결함을 고치는 데 꼭 필요할 때만 `--extra "이유"`를 지정한다.
- `closeups`는 작업 폴더의 `checks.json`을 초안과 시험본에 똑같이 적용한 결과다. 다른 파일은 `--checks`로 지정한다. `--locks`, `--contacts`는 `run`과 같다.
- `clash.hidden`은 밖에서 보이던 면적이 초안보다 15% 이상 줄어든 부품이다. `visible`은 전후 비율, `blocked_by`는 새로 가린 부품이다. `clash.crossed`는 초안에서 닿지 않다가 모델 대각선의 0.2% 이상 새로 파고든 두 부품과 깊이다. 그보다 얕은 새 관통은 `crossed_shallow`에 개수만 나온다. 부품 이름은 같은 폴더의 `clash.json`에 있는 `pairs`에서 확인한다. 의도한 겹침도 나오므로 `boards`에서 해당 부위를 확인한다. 의도하지 않았으면 고치고, 의도했으면 `handoff.md`에 이유를 적는다. 새로 추가한 부품, 열린 메시 안쪽의 관통, 원래 있던 겹침은 나오지 않는다.
- `boards`는 시안, 직전 단계, 현재 결과와 외곽 차이를 밝은 배경에 나란히 놓은 이미지다. 마스크가 없으면 렌더만 놓는다. 어두운 렌더를 밝게 보정했으므로 색은 원본 렌더로 확인한다. 작은 부위는 근접 이미지나 원본을 연다.

정식 `run`도 `board` 폴더를 만들고, 보강 단계에는 `clash.json`을 남긴다. `surface`의 나란히 보기는 출력 폴더의 `board`에 있다. 이 자료를 만들지 못하면 `aids_notice`에 이유가 남고 후보 검증은 유지된다. 마지막 시험 뒤에 코드를 고쳤으면 `trial_notice`에 시험 번호와 바뀐 줄이 남는다.

## 독립 검수와 채택

`inspect`가 출력한 `evidence`는 대상 파일의 검증 기록에 연결된다. 검수자는 실제로 확인한 시점만 기록하고, 원화·각 후보의 PNG·검증 기록을 확인해 `assessment.json`을 작성한다. 아래 문구를 관찰 결과로 바꾼다.

```json
{
  "evidence": "inspect에서 출력한 값",
  "reviewer": "qa_medium",
  "decision": "refined",
  "views": ["front","left","right","back","angle","roundtrip"],
  "why": "선택 근거",
  "visual": "원화와 실제로 대조한 부분",
  "limits": "관찰할 수 없거나 검증하지 않은 사항"
}
```

`reviewer`는 간단 경로에서 `qa_medium`, 정밀 경로에서 `qa_high`를 쓴다. 직접 검수했다면 `local`을 쓴다. 자동 채택에는 초안과 하나 이상의 유효한 보강본이 필요하다. `views`는 확인한 여섯 시점의 이름을 각 한 번씩 적은 배열이어야 한다. 확인하지 못한 렌더가 있으면 누락을 알리고 검수 후 채택한다. `decision`은 `base`, `refined`, `retry`, `revise` 중 하나다. `revise`면 구체적 수정 사항을 반영해 `retry`를 실행하고 새 `inspect` 결과를 사용한다. 검수 파일은 별도 이름으로 보관하고 `--assessment <새 파일>`로 지정할 수 있다. 채택한 형상에 경고가 있으면 원인을 우선 고친다. `inspect` 결과의 `warnings`와 `silhouette.warnings`를 모두 확인한다. `clash`는 채택을 막지 않지만, 항목마다 화면을 보고 결함인지 판단해 남은 결함을 `limits`에 적는다. `trial_notice`가 있으면 바뀐 줄이 만드는 부위를 근접 화면에서 한 번 더 확인한다. 여섯 시점은 `boards`의 이미지로 확인해도 된다. 의도된 경우에만 `accept_warning`에 이유를 쓴다.

```powershell
python -B $runner finish --job $job --choose auto
```

등록한 경우에만 `library.py --root <작업에 지정한 라이브러리> show <등록 ID>`로 확인한다.

검수 지시와 다른 후보 선택이 필요하거나 복구할 때는 `--choose base|refined|retry`와 `--why`, `--visual`, `--limits`로 명시해 수동 채택한다. 경고가 있으면 `--accept-warning`도 필요하다. 경량화나 등록만 실패했다면 `finish`를 반복하지 않고 해당 단계만 재시도한다. 완료된 `final`에는 편집본, GLB, 사선 PNG, 검증 JSON, 선택 기록, 보고서와 가능한 경우 비교 HTML 및 마스크 수치가 있다.

## 복구

실패 시 `build.log`, `review.log`와 `audit.json`을 확인하고 코드 수정 후 같은 단계를 재실행한다. 새 시도는 `v02`처럼 분리된다. 완료 기록은 임시 파일을 다 쓴 뒤 한 번에 게시한다. 기록이 손상됐을 때만 `run --recover`로 이전 기록을 남기고 재검증한다. 복구 시 기존 단계의 잠금과 접합 목록도 해시를 확인해 이어받는다. 목록 자체를 확인할 수 없으면 해당 검사 파일을 다시 지정한다. 초안을 재생성해 기존 보강본이 무효가 됐을 때도 `--recover`로 보강 단계를 재실행한다. 정상 완료된 단계는 덮어쓸 수 없다. 미채택 후보가 손상되면 보고서에 제외 사유를 남긴다. 보강이 불가능하면 유효한 초안만 선택하고 비교 생략을 밝힌다.

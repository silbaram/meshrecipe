# 재질 라이브러리

사용자가 보관을 요청한 재질을 로컬에 등록한다. `$s`는 스킬의 `scripts` 폴더다. 모델과 같은 작업 위치에서 실행한다. 기본 위치는 데이터 홈 아래 `materials/`다. 별도 홈은 `MESHRECIPE_HOME` 또는 명령 앞의 `--home`으로 지정한다. 일반 등록·검색·추천은 로컬에서 처리한다. 사용자가 요청한 경우에만 아래 동기화 명령을 쓴다.

## GitHub 동기화

Git이 필요하다. 사용자가 지정한 `owner/repo`와 기존 브랜치(기본 `main`)를 사용한다. 비공개 저장소는 기존 GitHub CLI 또는 Git 로그인, 환경 변수 `GH_TOKEN` 또는 `GITHUB_TOKEN`을 사용한다. 인증 값은 인수나 문서에 적지 않는다. 모델·부품의 `catalog.py sync`와 재질 동기화는 독립적이다.

### 목록 비교와 받기

```powershell
$repo = 'silbaram/meshrecipe-models'
$tool = "$s/material_sync.py"
python -B $tool status $repo --ref main
# 아래 세 가지 중 필요한 범위 하나를 선택한다.
python -B $tool pull $repo --id $id
python -B $tool pull $repo --binding $key
python -B $tool pull $repo --all
```

- `status`는 로컬 등록 기록과 원격 목록의 버전·명세 해시를 비교한다. `local_only`, `remote_only`, `conflicts`, 한쪽에만 있는 조합 키를 확인한다. 파일 내용 전체를 확인하려면 받은 뒤 `material_library.py verify`를 쓴다.
- `$id`는 버전을 포함한 ID, `$key`는 `remote_bindings`에 나온 SHA-256이다. `--id`와 `--binding`은 반복 지정할 수 있다. 재질만 받으면 조합을 추가하지 않는다. 조합을 고르면 참조하는 모든 재질의 정확한 버전과 원본·가공 맵도 받는다. 동일한 이미지는 재사용한다.
- 받기는 한 커밋을 기준으로 선택한 전체 묶음을 검증하고 한 번에 등록한다. 같은 ID에 다른 명세가 있으면 중단한다. 양쪽 원본을 대조하고 공통 최신 버전에서 수정본을 만들어야 한다. 삭제나 자동 덮어쓰기는 없다. 검색·추천은 다음 조회부터 새 재질을 사용한다. 기존 HTML은 다시 생성한다.

### 선택한 항목 올리기

```powershell
python -B $tool push $repo --id $id
# 전송 범위가 승인된 경우에만 위 결과의 approval 값을 사용한다.
python -B $tool push $repo --id $id --apply $approval
```

1. 첫 명령은 계획만 보여준다. 조합을 공유할 때는 양쪽 명령에 동일한 `--binding $key`를 사용한다. 저장소·브랜치, 추가 버전·조합 이름, 새 이미지 수와 바이트, 프롬프트 포함 여부를 보고한다. 원본 명세 전체(문구·출처·설정 포함)와 모든 이미지가 대상이다. 조합에는 모델명·슬롯·원본 해시가 있다. 개인 경로나 비밀 정보가 있으면 보내지 않는다.
2. 모든 대상의 재배포 조건이 `permitted`이고 라이선스가 있어야 한다. `blocked`에 항목이 있으면 전체를 보류한다. 변경할 내용이 없거나 전송이 차단되면 `approval` 값은 비어 있다. 이 값은 계획의 지문이며 사용자 승인 여부와는 별개다.
3. 사용자가 해당 범위의 업로드를 승인한 뒤에만 검토한 값을 `--apply`에 전달한다. 계획을 자동으로 재발급해 실행하지 않는다. 브랜치나 대상이 바뀌면 다시 비교한다. 성공 시 `published`와 `commit`을 확인한다.

원격에는 `materials/` 아래의 목록·명세·이미지·조합만 관리한다. SQLite, 미리보기 HTML, 로컬 등록 번호와 모델 파일은 전송하지 않는다. 파일당 이미지 제한은 이 동기화에서 100 MiB다. Git LFS 포인터는 지원하지 않는다. 로컬 시험 시 저장소 자리에 Git 저장소 절대 경로를 쓰고 올리기는 별도의 bare 저장소에서 한다.

## SQLite 검색과 미리보기

이름·태그·색상·표면 특성·맵 종류·연결 모델명으로 검색한다. `$data`는 데이터 홈이다. 기존 작업과 같은 홈에서 다음 명령을 실행한다.

```powershell
$data = Split-Path -Parent ((python -B "$s/job.py" doctor | ConvertFrom-Json).library)
python -B "$s/catalog.py" search '마모 고무' --kind material
python -B "$s/catalog.py" search '#EC6817' --kind material --category enamel
python -B "$s/catalog.py" show material/brushed-nickel-v001
python -B "$s/catalog.py" browse --kind material --out "$data/index/materials.html"
python -B "$s/catalog.py" browse --out "$data/index/catalog.html"
```

- 검색은 기본 8건을 반환한다. 분류 필터에는 `enamel`, `rubber` 등 등록한 분류를 쓴다. 검색 키의 `material/`은 복원할 때 뺀다. `VEGA-06`처럼 모델 번호를 포함한 검색은 확인된 연결 기록과 대조한다. 비교용으로만 사용한 조합도 포함한다.
- 색상명은 명칭·태그와 기본색 이미지의 기록된 평균색을 이용한다. 평균색이 없으면 목표색을 참조한다. 색상명은 근사치이며 평균색과 목표색의 HEX 값도 검색할 수 있다.
- 재질 화면이나 통합 목록의 재질 탭에서 맵을 전환한다. 카드를 눌러 원본 크기 정보·결 방향·반복 검수 상태를 확인한다. 타일은 2×2·4×4로도 살펴본다. 모델 전용 UV는 반복 표시하지 않는다. 손상되거나 누락된 맵은 제외하고 `verify`로 보관 상태를 확인한다.
- 등록이 바뀌면 다음 검색에서 SQLite 색인을 갱신한다. HTML은 `browse` 실행 시점의 목록이며 변경 후 다시 만든다. 보관소 파일을 직접 읽으므로 같은 PC의 브라우저에서 연다. 프롬프트와 가공 설정은 검색 목록에 담지 않는다.

## 등록과 확인

```powershell
python -B "$s/material_library.py" register "$bundle"
python -B "$s/material_library.py" verify
python -B "$s/material_library.py" versions international-orange
```

- `$bundle`은 `materials/<id>/manifest.json`과 하위 이미지, 선택 항목인 `bindings/*.json`을 담은 폴더다. 한 재질만 등록할 때는 그 재질 폴더를 지정한다. 각 연결 파일이 가리키는 모든 버전을 묶음에 포함한다. `register`는 ID와 명세 원문을 보존한다. 같은 ID에 다른 명세가 오면 중단한다.
- `verify`는 저장된 명세·연결·파일 해시와 이미지 형식·크기를 검사한다. `images`는 고유한 이미지 수, `saved_bytes`는 모든 재질 버전의 이미지 참조를 각각 복사했을 때와 비교한 절감량이다. 반복 등록을 건너뛴 용량은 별도로 더하지 않는다. `bindings[].key`는 적용 조합의 고유 해시다.
- PNG는 압축된 화소 데이터까지 검사한다. JPEG는 Pillow로 디코딩하며 Windows에서는 Pillow가 없을 때 기본 이미지 디코더를 쓴다. 어느 쪽도 쓸 수 없는 환경에서 JPEG를 확인하려면 Pillow가 필요하다. 파일당 300 MiB, 총 8192×8192픽셀까지 검사한다.
- `versions`에 버전을 뺀 이름을 쓰면 해당 계열의 ID를 번호순으로 반환한다. 생략하면 전체 목록을 반환한다. 내부 등록 폴더와 확장자 없는 이미지 파일은 직접 편집하지 않는다. 백업은 `materials/` 전체를 복사한다.

## 새 버전

```powershell
python -B "$s/material_library.py" restore international-orange-v001 --out "$work/orange"
# 작업 사본의 이미지와 대응하는 명세를 수정한 후 실행
python -B "$s/material_library.py" revise "$work/orange"
```

복원한 작업 사본의 `.meshrecipe-parent.json`에는 원본 ID와 명세 해시가 있다. 이 파일과 명세의 원본 ID를 유지한다. 바뀐 이미지의 길이, 크기, SHA-256, 생성 단계와 설정을 갱신한다. `revise`는 작업 기준이 일치하고 최신 버전에서 내용이 달라진 경우에만 다음 번호를 붙인다. 같은 요청을 반복해도 추가 저장하지 않는다.

기준 파일이 없는 예전 작업 사본은 그대로 보관한다. 원래 버전을 별도 폴더에 다시 복원하고 변경한 내용만 옮긴다. 같은 ID의 명세가 서로 다른 보관소에서는 수정 등록이 중단된다. 이때 기준 파일을 교체하지 말고 어느 원본의 변경인지 먼저 대조한다.

## 모델에서 사용했던 조합 복원

```powershell
python -B "$s/material_library.py" export "$key" --source "$blend" --out "$work/restored"
```

`verify`에서 정확한 모델과 조합의 키를 확인한다. 입력 모델이 있는 경우 `--source`로 해시를 확인한다. 파일만 꺼낼 때는 생략할 수 있고 이때 `source_checked`는 거짓이다. `binding.json`은 버전 기록이고 `materials.json`은 [텍스처 적용](texture.md)에 사용할 슬롯별 입력이다. 전용 UV가 있으면 `materials.json`의 `model_uv`에 원본 해시와 슬롯별 UV 이름이 함께 저장된다. 이전에 내보낸 전용 UV 조합에 이 정보가 없으면 새 폴더로 다시 내보낸다. 적용 전 무늬 크기와 방향, 재배포 조건을 확인한다.

## 재질 명세를 준비할 때

`plan.json`과 받은 이미지 자체는 [수신 작업](material-plan.md)의 자료다. 라이브러리 등록용 `manifest.json`에는 아래 구조를 사용한다. 예시의 해시와 수치는 실제 파일에서 계산해 교체한다.

```json
{
  "schema": 1, "kind": "material", "id": "enamel-v001",
  "title": "Enamel", "category": "paint", "tags": ["도장"],
  "mapping": {"kind": "tile", "seams": "untested"},
  "rights": {"license": null, "redistribution": "unknown"},
  "steps": {"origin": {"method": "local", "inputs": []}},
  "images": {"color": {
    "path": "sources/base.png", "bytes": 1000, "size": [1024, 1024],
    "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "encoding": "srgb", "step": "origin"
  }},
  "maps": {"base_color": "color"}
}
```

- 경로는 재질 폴더 안의 PNG·JPEG 상대 경로로 쓴다. 이름을 바꾸면 명세의 경로도 갱신한다. `base_color`는 `srgb`, `roughness`와 `metallic`은 `scalar_r`, `normal`은 `normal_gl`을 사용한다. 가공 단계의 `inputs`에는 입력 이미지 키를 적는다.
- 생성한 재질은 알려진 도구, 버전, 요청 크기, 문구를 해당 단계의 `tool`, `tool_version`, `requested_size`, `requested_prompt`로 남긴다. 비공개 경로·계정·인증 정보는 남기지 않는다. 특정 모델만을 위한 재질은 `mapping.kind`를 `model_uv`로 두고 `source_sha256`과 `uv_name`만 함께 넣는다.
- 연결 기록은 `schema: 1`, `kind: "material-binding"`, `model`, `source_sha256`, `status`, `slots`를 갖는다. 정확한 슬롯명마다 `id`, 명세 원본 바이트의 `manifest_sha256`, 사용한 `channels` 배열을 적는다. 채택이 확인되지 않은 비교 결과는 `comparison`으로 보존한다.

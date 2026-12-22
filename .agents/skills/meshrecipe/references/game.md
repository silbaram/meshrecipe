# 게임용 LOD와 엔진별 검증

정적 모델의 화면 크기에 따라 형상을 전환하거나 반복 배치 비용을 줄일 때 쓴다. Blender로 확인한 분리형 GLB를 입력한다. 기존 작업에서 채택한 경량본이 있으면 파일과 검사 기록을 대조하고 그 GLB를 사용한다. 지정한 삼각형 상한과 텍스처 예산은 먼저 [용도별 최적화](budget.md)에서 처리한다.

## 생성

원본 GLB에서 [그룹 초안과 경계](groups.md)를 먼저 확인할 수 있다. 피벗이나 충돌체를 출력하면 각 LOD의 `group_triangles`는 직접 소속된 노드만 집계하고, 미배정 노드는 `body_triangles`에 포함한다. 가동부 설정과 파일별 배치는 [장면 및 회전 자세 검사](scene.md)에서 확인한다.

스킬 폴더에서 실행한다. 출력은 새 경로여야 한다.

```powershell
python -B scripts/job.py game --glb model.glb --merge-static moving.json --fbx --godot --out game
```

- 기본 출력은 단계별 GLB와 상대 경로가 담긴 `manifest.json`이다. `--godot`은 비교 프로젝트를, `--fbx`는 각 단계 FBX를 추가한다. `--preset`을 사용하면 대상에 필요한 형식도 자동으로 선택된다.
- 병합 옵션을 생략하면 이름이 있는 모든 부품을 유지한다. 가동부·교체 부품·판단이 불확실한 부품은 `["Wheel L", "Wheel R"]`처럼 실제 노드 이름을 나열한다. `--merge-static all`은 모든 부품이 고정일 때 쓴다. 반투명 및 투과 부품은 자동으로 분리한다. 목록은 병합만 막으며 삼각형 수나 편집 잠금을 보장하지 않는다.
- 단일 장면의 이름이 서로 다른 독립 루트 메시, 변환을 적용한 삼각형, 법선, 최대 두 UV, 내장 PNG·JPEG를 지원한다. 리그·계층·모프·애니메이션·이미 인스턴스화된 메시·외부 파일은 지원하지 않는다. 단순한 모델은 `--ratios 1`로 공유와 내보내기만 실행할 수 있다.
- 기본 설정은 `--ratios 1 .5 .225 .09 --pixels 480 210 80 0`이다. 단계는 1~4개다. 비율은 원본에 적용할 첫 시도이며 실제 삼각형 수는 부품별 안전 검사에 따라 달라진다. 픽셀 기준은 화면에 투영한 모델 경계구의 지름 하한이다. 단계별 값은 감소하고 마지막은 0이어야 한다. 기본 전환 여유 폭은 양쪽 10%이므로 인접 기준을 충분히 띄운다.

### 게임에서 접두사로 부품을 찾을 때

게임 로더가 `Island.*`와 `Drift.*`를 구별한다면, 병합하는 단계마다 `--merge-static`과 `--merge-by-prefix`를 함께 쓴다. 아래 예시는 모두 고정된 모델에 해당한다. 가동부가 있으면 `all` 대신 분리할 노드 목록을 지정한다.

```powershell
python -B scripts/job.py game --glb model.glb --merge-static all --merge-by-prefix --out game-prefixed
```

이미 [접두사별 병합](budget.md)을 마친 GLB의 이름을 그대로 쓰려면 두 병합 옵션을 모두 생략한다. `game --merge-static all`만 지정하면 서로 다른 접두사도 다시 하나로 합쳐질 수 있다.

`--merge-by-prefix`를 쓰면 각 LOD에서 가동부와 소속이 모호한 부품을 분리해 두고 병합 전후의 그룹 소속을 대조한다. `--groups`로 지정한 날개와 이름이 겹치는 새 패널은 직접 배정할 때까지 독립된 노드로 남는다.

접두사별 병합을 선택하면 `manifest.json`의 각 단계에 `prefix_triangles`가 기록된다. 해당 단계의 감축 후 병합 직전 수치를 최종 GLB의 Blender 재입력 결과(`LOD*/glb.json`)와 대조하고, 불일치하면 출력을 중단한다. 첫 마침표 앞의 이름이 없는 노드는 이 집계에서 제외한다. 가동부 기준 `group_triangles`는 별도 집계다. `LOD*/batch.json`에는 원본 이름 대응표 또는 병합을 생략한 이유가 남는다.

### LOD 검사에서 중단됐을 때

접두사별 병합을 선택했다면 실패 기록의 `last_passed.prefix_triangles`에서도 마지막 통과 단계의 접두사별 삼각형 수를 확인할 수 있다. `group_triangles`와 `body_triangles`는 같은 메시를 가동부 기준으로 나눈 값이므로 접두사 합계에 더하지 않는다.

한 단계에서 감축이나 윤곽 검사를 다섯 번 시도해도 통과하지 못하면 패키지를 내보내지 않는다. `--out game`이면 옆에 `game.lod-failure.json`만 남긴다. 재시도하면 `-2`, `-3`을 붙여 이전 기록을 보존한다. 입력 오류나 Blender 실행 실패가 있거나 진단 저장 시 원본 GLB가 달라졌다면 이 파일을 만들지 않는다.

`attempts`에서 요청 비율(`requested_ratio`), 실제 시도값(`setting`), 원본 대비 삼각형 비율(`actual_ratio`), 네 방향 `iou`와 `minimum_iou`를 비교한다. `below_minimum`이 비었는데도 실패했다면 직전 단계보다 삼각형이 줄었는지 확인한다. `last_passed`는 마지막 통과 단계의 그룹별 삼각형과 미배정 합계를 담는다. 그룹이 없으면 전체가 `body_triangles`다. 윤곽이 무너진다면 `--ratios 1 .90 .80 .70 --pixels 480 210 80 0`처럼 감축 폭을 줄여 본다.

## 게임 기능을 함께 검사하는 경우

```powershell
python -B scripts/job.py game --glb model.glb --merge-static moving.json --groups groups.json --pivots --colliders --preset all --verify-godot "C:/Tools/Godot.exe" --out game-checked
```

모델별 경로와 프로그램 경로를 실제 파일로 바꾼다. Godot이 없는 PC에서는 검증 옵션을 생략하고 엔진 미검증으로 표시한다.

- **그룹과 피벗**. `--pivots`는 가동부의 중심과 회전축을 계산한다. `--groups` 생략 시 이름과 형상에 따라 일부 바퀴·문·뚜껑을 추정한다. 그룹을 제공할 때는 모든 가동부를 넣는다. 그룹에 속한 부품은 병합에서 자동으로 제외된다. 예를 들어 `{"Left Wheel":["Tire","Hub"],"Lid":{"nodes":["Cover"],"kind":"hinge","center":[0,1,0],"axis":"x"}}`처럼 작성한다. 좌표는 glTF 기준 Y축 위쪽, 미터 단위다. `parent`는 상위 그룹 이름이고 `kind`는 wheel, pan, tilt, hinge, generic 중 하나다. 추정이 맞지 않으면 축과 중심을 직접 지정한다.
- **충돌체**. `--colliders`는 LOD0에서 차체와 각 그룹의 상자, 휠의 원통을 만든다. 가벼운 근사 형상이라 빈 공간이나 겹침이 있을 수 있다. 한 대를 독립시킨 뒤 `parts.gd`의 `attach(model, manifest.parts)`로 활성화한다. 그룹별 정적 물체이므로 차량 역학과 연속 충돌은 별도 구현이 필요하다.
- **텍스처**. 기본값은 원본 공유다. `--texture-profile mobile`은 512·512·256·256, `desktop`은 2048·1024·512·256 픽셀을 긴 변 상한으로 둔다. `--texture-limits 1024 512 256 256`처럼 직접 지정해도 된다. 작은 이미지는 그대로 유지하며, 축소가 필요한 알파 PNG와 데이터 맵 JPEG 등은 안전하게 중단한다. 동일 이미지 세트는 검증한 고유 재질 이름으로 공유한다. 모든 단계가 동시에 로드되므로 해상도 종류가 늘면 메모리도 늘 수 있다. 각 maps.json과 manifest의 texture_memory에서 밉맵 포함 RGBA8 추정치와 exceeds_source_set을 확인하고, 실측은 같은 기기에서 비교한다.
- **엔진 선택**. `--preset godot`은 GLB와 실행 프로젝트, `unity`와 `unreal`은 FBX 및 가져오기 참고용 JSON, `all`은 세 종류를 출력한다. JSON은 MeshRecipe에서 쓰는 모델 목록이다. [Unity의 화면 높이 기준](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/LOD-screenRelativeTransitionHeight.html)과 [Unreal의 FBX LOD 가져오기](https://dev.epicgames.com/documentation/unreal-engine/importing-static-mesh-lods-using-fbx-in-unreal-engine?lang=en-US)를 참고해 대상 프로젝트에서 직접 등록한다. 단위와 1080p 기준 화면 크기는 초기 설정값이며 엔진마다 경계와 전환을 확인한다. Unity·Unreal의 자동 등록, 재질 생성, 물리 동작은 이 출력 단계에서 검증되지 않는다.

## 반복 배치와 데스크톱 자동 설정

`--copies`와 `--instancing`은 `--preset`, `--godot` 또는 `--verify-godot`을 쓸 때만 지정한다. 일반 GLB에서 피벗이나 충돌체만 구할 때는 장면에 놓을 수량을 알아도 두 옵션을 생략한다.

`game --preset all`에 `--copies 100`을 추가하면 예상 배치 수가 각 프로필에 기록된다. 기본은 한 대다. `--instancing auto`는 Godot·Unity에서 50대부터 병행하고 Unreal은 LOD를 유지한다. `--instancing on` 또는 `off`로 바꿀 수 있다. 한 단계만 출력하면 LOD 전환은 생략한다. 이 기준은 ORBIT-04 시험에서 정한 보수적인 시작값이다. 실제 모델과 기기에서 확인한다.

기본 패키지만 필요하면 여기서 마친다. Unity와 Unreal의 자동 구성이 필요하면 별도 MR-Dev 템플릿과 새 출력 폴더를 사용한다. 설치한 스킬에는 어댑터 소스만 들어 있다.

```powershell
python -B scripts/game_desktop.py --game game-checked --template D:/MR-Dev --out D:/MR4 --copies 100
```

준비 도구는 원본 MR-Dev 또는 아직 편집하지 않은 검증 묶음에서 설정·빈 맵·메모리 도구 49개를 해시로 확인한다. 기존 프리팹이나 모델을 가져오지 않는다. 4단계, 1080p 기준 정수 전환값, 단일 공유 텍스처 세트, 첫 UV 채널, 정규화해도 고유한 재질·부품 이름이 필요하다. 원본 프로젝트를 보존하고 출력에는 새 폴더를 지정한다. 에디터를 실행하기 전까지는 준비 완료로만 기록한다.

- Unity 6000.7.0f1은 URP용 금속도와 매끄러움, 기본색·노멀, LODGroup과 가동부 계층을 만든다. 검사용 프리팹과 추천 설정 프리팹을 구분한다.
- Unreal 5.5.4는 재질·노멀 방향, LOD와 인스턴싱 설정을 새 경로에 만들고 다시 열어 슬롯과 임계값을 대조한다. 가동부와 충돌체는 검사 장면에서 조립한다. FBX 스무딩과 탄젠트 포함 여부는 각 단계의 `fbx.json`에서 확인한다. 유효한 탄젠트가 없으면 Unreal에서 다시 계산한다.
- [데스크톱 실행 안내](../assets/desktop/README.md)를 따른다. 검사 실행은 각 엔진에서 새로 생성한 결과만 사용한다. 같은 GPU·버전의 결과끼리 비교하고 수동 설정, 미실행과 실패를 구분한다.

## 확인할 기록

그룹 파일은 중복 키와 `null`을 허용하지 않는다. `--pivots`에서 가동부를 찾지 못하면 발행을 중단한다. 축이 필요하면 `--groups`에 실제 노드 목록을 명시하고, 고정 물체의 충돌만 필요하면 `--colliders`만 사용한다.

1. 원본에서 매번 별도로 감축한다. 겹치는 경계 정점을 연결하고 오일러 지표, 양방향 거리 표본, 면 방향, UV 방향과 부품별 경계를 검사한다. 실패한 부품에는 더 완만한 비율을 시도하거나 직전 통과 형상을 유지한다. 원본 대비 정면·측면·상면·사선의 192픽셀 투영 윤곽 IoU 하한은 각각 LOD1에서 98%, LOD2에서 96%, LOD3에서 93%다. 실제 감축 또는 검사에 실패하면 패키지를 발행하지 않는다. 내부 틈, UV 늘어짐, 접합부와 전환 순간은 화면에서 별도로 확인한다.
2. `batch.json`은 병합을 요청했을 때만 만든다. `sharing.json`에서 병합 이후의 반복 후보, 제외 이유와 실제 공유 수를 확인한다. 동일 재질과 삼각형 순서, 법선, 모든 UV가 일치하고 평행 이동만 다른 경우 메시를 공유한다. 이름과 개별 노드는 유지한다. 회전·반사·비율 변경은 추론하지 않는다.
3. 각 `glb.json`은 Blender 재입력 후 부품, 재질, UV 레이어 수와 삼각형을 대조한 기록이다. 모든 단계에 원본 이미지와 재질을 그대로 담으므로 파일 크기는 삼각형 수에 비례해 줄지 않는다. Godot은 검증한 재질 이름이 고유하면 여러 단계에서 같은 재질 리소스를 사용한다.
4. `--fbx`는 단계별 `model.fbx`와 `fbx.json`을 생성한다. 월드 좌표, 모서리별 법선 방향(오차 1도 이내), UV, 면별 재질, 인스턴스, 기본색·노멀 맵이 재입력되는지 확인한다. 텍스처가 있으면 `model.fbm`도 유지한다. 금속도·거칠기는 `bindings`에 기록된 이미지의 B·G 채널이다. 엔진의 재질 연결, 발광과 투명도, 스케일, LOD 등록을 엔진에서 다시 검사한다. FBX 변환이 지원하지 않는 맵이 있으면 GLB만 별도로 생성할 수 있다.

## Godot에서 실행

전체 패키지를 풀고 `Godot/project.godot`을 연다. 이 프로젝트는 상위 폴더에서 매니페스트와 GLB를 읽는다. Godot 편집기 전용 가져오기 옵션에 의존하지 않는다. 실행 파일로 배포할 때도 외부 리소스 경로를 지정해야 한다.

| 조작 | 결과 |
| --- | --- |
| 1 / 2 / 3 / 4 | LOD0 고정 / 자동 LOD / LOD0 MultiMesh / 자동 LOD와 MultiMesh |
| 0 | 실제 배치 수를 기준으로 인스턴싱 자동 선택 복귀 |
| 마우스 휠, 스페이스 | 한 대일 때 확대·축소, 한 대와 100대 전환 |
| 2 또는 4에서 F1~F4, A | 고정 카메라로 각 단계 비교, 자동 전환 복귀 |
| 한 대에서 P | 부품 회전과 충돌체 활성화, 다시 누르면 자동 배치로 복귀 |

직접 연동할 때는 `meshrecipe.gd` 노드를 트리에 추가한다. `configure(매니페스트 절대 경로, Transform3D 배열, 모드)`로 한 번 설정한 뒤 매 프레임 `update_camera(camera)`를 호출한다. 모드는 `base`, `lod`, `instanced`, `combined`다. 물체 중심 기준의 공간 구역별로 같은 LOD의 메시를 묶는다. 한 대를 조작할 때는 `make_independent(index)`가 반환하는 LOD0 노드를 쓰고 `return_to_crowd(index)`로 원래 배치에 복귀한다. 재질과 메시 데이터는 계속 공유한다.

## 자동 품질 검사

`--verify-godot`은 패키지를 발행하기 전에 생성한 프로젝트로 검사를 수행한다. 하나라도 실패하면 종료 코드 2로 중단한다. 이미 발행한 모델은 아래 명령으로 별도 출력 경로에 다시 검사할 수 있다. Godot 4.7.2에서 확인했다. 명령은 패키지 루트에서 실행하고, Godot 실행 파일을 PATH에 둔다.

```powershell
godot --path Godot --disable-vsync --audio-driver Dummy -- quality "$PWD/visual-01"
godot --headless --path Godot --script res://physics_check.gd -- "$PWD/physics-01.json"
```

- 화면 검사는 실제 렌더러가 필요하다. `Checks/visual/quality.json`에 고정 카메라 3개에서 LOD0과 비교한 윤곽 IoU, RGB 평균 절대 오차, 모델 내부의 배경 노출과 큰 색 변화 비율을 기록한다. 큰 색 변화는 픽셀당 RGB 절대 차이 평균이 50/255를 넘을 때다. 단계별 허용 비율은 5·8·10%다. 이 기준은 ORBIT-04의 손상 사례에서 조정한 경험값이다. 의도적인 재질 변화나 작은 물체는 오판할 수 있으니 PNG도 검토한다.
- 인접 단계는 설정한 기준 지름으로 같은 구도에서 비교한다. 화면 검사에서 지원하는 최대 지름은 4,088픽셀이다. 원근 카메라로 241프레임 왕복하며 전환 순서와 전환 전후 지름이 방향별 기준을 통과했는지 확인한다. 기본 480픽셀 경계는 여유 폭 10%를 적용해 멀어질 때 432픽셀, 가까워질 때 528픽셀이다. 프레임 시간은 장치에 따라 달라지므로 참고용이다.
- 화면 검사와 벤치마크는 각 GLB의 해시를 대조하고 매니페스트와 단계별 해시를 결과에 남긴다. `--verify-godot`은 시점·단계별 검사 누락, 전환 누락, 물리 질의 수 불일치 또는 군집 복귀 실패가 있으면 발행하지 않는다.
- 피벗 또는 충돌체를 요청했으면 `Checks/physics.json`에서 가동부 변환, 복귀, 물리 질의와 군집 복귀 후 충돌체 제거 결과를 확인한다.

## 성능 측정

```powershell
godot --path Godot --disable-vsync --audio-driver Dummy --rendering-method forward_plus --rendering-driver vulkan -- benchmark "$PWD/run-01"
```

근거리와 원거리 왕복 후 한 위치에서 단계별 화면을 저장한다. 이어 1920×1080에서 1·10·50·100대, 네 모드를 시험한다. `results.json`의 FPS, 프레임 시간 95백분위, 화면·그림자 드로 콜, 실제 단계와 스크린샷을 함께 본다. `frame_ms`에는 정렬 전 프레임 시간을 남긴다. Godot의 `configure`에서 모드를 생략하거나 `auto`를 지정하면 실제 배치 수에 따라 설정한다. 측정은 네 모드를 모두 명시한다. 로딩과 전환 비용은 정상 상태 FPS에 포함되지 않는다.

각 측정 끝의 `video_bytes_device`, `texture_bytes_device`, `buffer_bytes_device`는 Godot이 보고한 전체 비디오 메모리와 텍스처·버퍼 사용량(바이트)이다. 엔진과 상주 LOD가 포함되므로 세 값을 합산하거나 특정 모델 한 대의 비용으로 환산하지 않는다. 장치가 값을 제공하지 않거나 0을 반환하면 미측정으로 해석한다.

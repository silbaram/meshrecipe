# 단색 재질 검사와 GLB 재출력

다른 모델과 발광값을 대조하거나 재출력 때 선택한 Empty의 좌표를 남기려면 [기준점과 재질 대조](attachments.md)를 함께 본다.

## 재질을 작성할 때

출력에 직접 연결한 Principled BSDF의 상수 입력을 사용한다. 색은 선형 RGB다. 유리의 불투명도는 독립된 Alpha 입력에 기록한다. 0.37은 불투명도 37%다. 이미지 배경의 투명도 옵션인 `review.py --alpha`는 GLB 재질에 영향을 주지 않는다.

```python
# SPDX-FileCopyrightText: 2026 silbaram
# SPDX-License-Identifier: GPL-3.0-or-later
mat = bpy.data.materials.new("Cab glass")
p = mat.node_tree.nodes.get("Principled BSDF").inputs
rgb, opacity = (0.18, 0.405, 0.41), 0.37
mat.diffuse_color = (*rgb, opacity)
p["Base Color"].default_value = (*rgb, 1)
p["Alpha"].default_value = opacity
mat.surface_render_method = "BLENDED"
mat.metallic = p["Metallic"].default_value = 0.08
mat.roughness = p["Roughness"].default_value = 0.25
```

- 단색 유리에서도 색상만으로 투명도를 추정하지 않는다. 물리적인 빛 투과율인 Transmission Weight와 알파를 구별한다.
- 예전 작업에서 뷰포트만 편집했다면 기본값이 남은 셰이더 입력에 한해 뷰포트 값을 쓴다. 알파는 셰이더 Alpha가 1이면 뷰포트 알파, 이어서 Base Color의 알파를 참고한다. 값이 충돌하면 기본값에서 변경된 셰이더 입력이 우선이다. 신규 작업에서는 처음부터 값을 일치시킨다.
- 검사 범위는 색상과 알파, 금속성, 거칠기, 양면 표시, 발광 색상과 강도의 곱, 투과율과 투과 재질의 굴절률, 부품·면별 재질 배정이다. 이미지 텍스처와 연결된 복잡한 셰이더는 굽지 않는다. 출력의 Volume·Displacement 연결이나 Principled 입력의 노드 연결은 오류로 알린다. 코팅·세부 광택 등 모든 입력의 보존을 보장하지 않는다.

## 기존 모델의 GLB만 다시 만들 때

먼저 보존 범위를 확인한다. `review.py`는 보이는 메시를 정적 형상으로 내보내고 위의 단색 재질을 검사한다. 리그·스킨·애니메이션·모프·이미지 텍스처·정점 색상은 보존하지 않는다. 이 중 하나라도 보존해야 한다면 아래 명령을 실행하지 말고 지원 범위를 알린다.

기존 .blend와 GLB, 검수 기록은 수정하지 않는다. 새 결과를 원래 작업의 `final`, 제작 단계, 라이브러리 항목 밖에 둔다. 백그라운드 Blender에서 검수용 장면을 만든다. 아래 예시에서 `$s`는 이 스킬의 scripts 폴더, `$blend`는 편집본, `$out`은 존재하지 않는 새 결과 폴더의 절대 경로다.

```powershell
$info = python -B "$s/job.py" doctor | ConvertFrom-Json
& $info.blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python "$s/review.py" -- --blend $blend --out $out
```

기존 채택 단계의 `review/frame.json`이 있으면 `--frame <경로>`를 추가해 카메라와 해상도를 고정한다. 기존 잠금·접촉까지 재확인하려면 같은 `--baseline`, `--locks`, `--contacts`를 사용한다. 판정에 실패하거나 출력이 중단된 폴더의 GLB는 전달하지 않는다.

## 판정

- 신규 제작과 경량화에서도 자동 검사한다. `audit.json`의 `materials.passed`와 `roundtrip.passed`가 모두 참이고 잘림이 없어야 한다. `materials.source.values`, `materials.glb`, `materials.imported`에서 재질명별 값을 대조한다. 실수 허용 오차는 절대·상대 각각 0.00001이다.
- 실제 GLB의 알파 처리 방식은 `materials.alpha_modes`에서 확인한다. 부분 투명은 BLEND, 불투명은 OPAQUE다. 알파가 정확히 0이고 양수 임곗값으로 전부 가려지는 MASK는 완전 투명으로 인정한다.
- `angle.png`와 `roundtrip.png`를 같은 구도로 비교한다. 유리 뒤쪽의 좌석이나 내부 프레임을 확인한다. 여러 재질이 있는 부품은 같은 삼각형들에 재질이 배정됐는지도 검사한다. 실패 원인은 `materials.mismatches`에 남는다.
- 기존 기록에 검사가 없으면 미검증으로 표시한다. Workbench는 발광과 굴절의 물리적 렌더를 검증하지 않는다. 엔진별 반투명 정렬, 조명과 후처리 차이도 별도 확인한다.

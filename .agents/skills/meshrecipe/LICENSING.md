# MeshRecipe licensing

[한국어](#한국어) · [Apache-2.0](LICENSES/Apache-2.0.txt) · [GPL-3.0-or-later](LICENSES/GPL-3.0-or-later.txt)

Copyright 2026 silbaram

## Which license applies?

MeshRecipe uses separate licenses for different components. The default for project code and documentation is the **Apache License, Version 2.0**. Files and examples marked `SPDX-License-Identifier: GPL-3.0-or-later` are licensed under the **GNU General Public License, version 3 or any later version**, at your option. The identifier on the component determines its terms.

| Component | Terms |
| --- | --- |
| Skill instructions, CLI, catalog, standalone inspection and packaging tools, documentation | Apache-2.0 by default |
| MeshRecipe's independent Godot, Unity, and Unreal adapters | Apache-2.0 |
| Blender Python workers and starter scripts, including `assembly_base.py` and `reuse_base.py` | GPL-3.0-or-later, marked in each file |
| Blender integration tests (`tests/blender_*.py`), `tests/test_extract.py` and marked Blender code examples | GPL-3.0-or-later |

For example, `scripts/surface.py` validates a request and launches a separate Blender process. The marked `scripts/surface_blender.py` runs inside Blender. Both license texts are included in the installed skill.

## Sharing code and assets

- **Apache components.** Include the license, retain applicable attribution and other required notices, and mark files you changed. The exported Godot project and desktop test package include `MeshRecipe-Apache-2.0.txt` for MeshRecipe's adapter code. Keep it with the code when copying an adapter out of the package.
- **GPL components.** Keep the license and warranty notices. If you distribute a modified version, identify your changes and dates and provide it under the applicable GPL terms. Include the GPL text and provide corresponding source as required. When distributing a covered combined work, comply with the GPL for the combined work and preserve applicable Apache notices.
- **Copied scripts.** A starter copied to `base.py` keeps its license after renaming. Preserve its header and include the GPL text if you redistribute it. Check the source before sharing extracted functions or assembled packages. Generated snippets can omit comments.
- **Model data.** Running MeshRecipe does not automatically apply its code licenses to your geometry, renders, or static GLB data. Check any included code, embedded scripts, reused parts, reference artwork, and third-party materials separately. The private model library, external templates, and game engines have their own terms.

The full license texts govern redistribution. See also the [Blender licensing FAQ](https://www.blender.org/support/faq/).

## 한국어

저작권 2026 silbaram

MeshRecipe는 구성 요소별로 라이선스를 구분합니다. 프로젝트 코드와 문서에는 기본적으로 **Apache License 2.0**을 적용합니다. `SPDX-License-Identifier: GPL-3.0-or-later`로 표시한 파일과 예제에는 **GNU GPL 3.0 또는 그 이후 버전** 중 선택한 버전을 적용합니다. 각 구성 요소의 표시를 확인하세요.

| 구성 요소 | 적용 조건 |
| --- | --- |
| 스킬 지침, CLI, 카탈로그, 독립 검사 및 패키징 도구, 문서 | 기본 Apache-2.0 |
| MeshRecipe에서 작성한 독립 Godot·Unity·Unreal 어댑터 | Apache-2.0 |
| Blender 안에서 동작하는 Python 코드와 `assembly_base.py`, `reuse_base.py` 등 시작 스크립트 | 파일에 표시한 GPL-3.0-or-later |
| Blender 통합 시험(`tests/blender_*.py`), `tests/test_extract.py`, 별도로 표시한 Blender 코드 예제 | GPL-3.0-or-later |

예를 들어 `scripts/surface.py`는 요청을 확인하고 별도 Blender 프로세스를 실행합니다. GPL 표시가 있는 `scripts/surface_blender.py`는 그 안에서 작동합니다. 설치한 스킬에도 두 라이선스의 원문이 들어 있습니다.

### 코드와 결과물을 공유할 때

- **Apache 구성 요소** · 라이선스 원문, 해당 저작자 표시와 필요한 고지를 보존하고 수정한 파일에 변경 사실을 표시하세요. Godot 프로젝트와 데스크톱 시험 패키지에는 어댑터용 `MeshRecipe-Apache-2.0.txt`가 포함됩니다. 어댑터만 별도로 복사해 배포할 때도 함께 제공하세요.
- **GPL 구성 요소** · 라이선스와 보증 관련 고지를 유지하세요. 수정한 코드를 배포할 때는 변경 내용과 날짜를 표시하고 해당 GPL 조건으로 제공하세요. GPL 원문을 포함하고 조건에 따라 대응하는 소스 코드도 제공하세요. GPL이 적용되는 결합물을 배포하면 전체 결합물에 GPL을 준수하고 해당 Apache 고지도 유지하세요.
- **복사한 스크립트** · 시작 스크립트를 `base.py`로 복사해도 기존 라이선스가 유지됩니다. 재배포할 때는 머리말을 보존하고 GPL 원문을 함께 제공하세요. 추출한 코드에는 원본 주석이 빠질 수 있으므로 함수나 조립 패키지를 공유하기 전에 출처를 확인하세요.
- **모델 데이터** · 도구를 사용했다는 이유만으로 형상, 렌더, 정적 GLB 데이터에 코드 라이선스가 자동 적용되지는 않습니다. 포함된 코드와 내장 스크립트, 재사용 부품, 원화, 외부 재질의 이용 조건을 각각 확인하세요. 비공개 모델 라이브러리, 외부 템플릿, 게임 엔진에는 각자의 조건이 적용됩니다.

재배포 시에는 [Apache 원문](LICENSES/Apache-2.0.txt)과 [GPL 원문](LICENSES/GPL-3.0-or-later.txt)을 기준으로 하세요. [Blender 라이선스 FAQ](https://www.blender.org/support/faq/)도 참고할 수 있습니다.

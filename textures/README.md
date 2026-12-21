# 텍스처 작업

[English texture handoff](../docs/en/texture-inbox.md) · [한국어 README](../README.ko.md)

MeshRecipe와 AGY에서 같은 프로젝트를 연다. 모델과 버전별로 폴더 하나를 사용한다.

```text
textures/
  VEGA-06-v001/
    prompts.txt
    incoming/
      01-base_color.png
      02-base_color.png
```

1. MeshRecipe에 “VEGA-06의 나노바나나용 재질 프롬프트를 프로젝트에 준비해 줘”라고 요청한다. 모델과 버전에 맞는 새 폴더를 만든다.
2. AGY에 아래 요청을 전달한다. 실제 폴더 이름으로 바꾼다.
3. 생성이 끝나면 MeshRecipe에 “VEGA-06-v001 텍스처를 확인하고 적용해 줘”라고 요청한다. 원본은 유지하고 적용본을 별도 저장한다.

## AGY에 전달할 요청

> `textures/VEGA-06-v001/prompts.txt`에서 각 재질의 영문 프롬프트를 읽고, 재질마다 정사각형 기본색 타일을 한 장씩 생성해 줘. 각 항목에 적힌 파일명 그대로 같은 폴더의 `incoming/`에 저장해 줘. 기존 이미지는 건너뛰고, 누락되거나 생성하지 못한 항목은 알려 줘. 다른 파일은 수정하지 마.

기본색 이미지로 PNG와 JPEG를 받는다. 한 번호에 파일 하나만 둔다. `plan.json`과 `plan.sha256`은 모델과 재질을 대조하는 데 사용한다. 작업별 폴더는 Git에서 제외되므로 두 도구에서 같은 로컬 경로를 사용한다.

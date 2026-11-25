# 제주시 관계 기반 단지 식별 V2

감사 실행은 2026-11-22 보존 제주시 745개 코호트에 적용한다. 최초 V1, 확장 V1, 개선 R5를 같은 원천 ID로 비교한다. V2 판정과 PostgreSQL 감사 스키마에는 운영 게시 경로가 없다. 운영 승인, 면적형 확인 및 실거래 비교 단위 검증은 기존 절차를 따른다.

## 판정 기준

1. 공시가격 원본 단지코드의 제주시 전유부 전부를 모은다. 공식 기본정보의 공시 명칭과 법정동·지번이 일치하는 코드가 하나이고 반대 방향에서도 공식 ID가 유일해야 한다. 공식 기본정보 분류 1과 2를 같은 방식으로 탐색한다.
2. 표제부별 주거 전유부 관리번호를 만든다. 관리번호 교집합, 각 차집합 및 포함 방향을 보존한다. 대장 상위 표제부가 연결되고 양수인 전용면적이 소수점 계산으로 같아야 대응에 채택한다. 주거를 아파트·다세대 등 실제 전유부 용도별로 기록한다. 비주거와 미분류 용도도 남긴다.
3. 동별 대응, 지번·도로명, 승인일, 확인한 원천 페이지, 원천 세대수·동수와 범위를 함께 검증한다. 복수 주거 표제부는 상위 대장 관계를 확인한다. 주거 전유부 누락, 동수 미기재, 세대수 차이 및 다른 후보·원천 ID와의 경쟁은 전체 1:1 확정을 막는다. 공시와 건축물대장 PK 대응은 공유 원천 계통 한 개로 기록한다.
4. 공식 단지끼리 겹치지 않는 주거 집합이 원천 주소·제원 전체를 덮으면 1:N으로 기록한다. 같은 공식 코드나 같은 주거 표제부를 가리키는 복수 원천 ID의 관계는 각각 보존한다. 기존 운영 REB 연결은 양방향 충돌 검사에만 사용한다.
5. 정체성, 주거 범위, 통계 적격성을 별도 필드로 보존한다. V2의 운영 호환 상태는 전체 1:1 확정에 `CONFIRMED`, 나머지에 `CANDIDATE`다. 1:N은 전체 주거동 범위가 확인되더라도 단일 정체성 연결로 집계하지 않는다. 모든 V2 관측의 비교 단위 검증 참조는 비어 있고 고객 통계에서 제외된다.

## 재실행

저장소 루트에서 프로젝트 Python 환경을 사용한다. 보존 입력은 `artifacts/` 아래 최초 V1, 확장 V1, 개선 R5, 경계 연구와 관계 검증 2단계의 2026-11-22 자료다. 실행기는 해당 입력을 읽기 전용으로 연다.

```sh
python -m scripts.identity.complex_identity_v2 --out artifacts/complex-identity-v2-20261122
python -m pytest -q tests/test_complex_identity_v2.py
```

`decisions.json`에 입력 SHA-256, 규칙 버전, 실행 ID, 비교 집계, 745개 판정, 고정 회귀 20개 결과가 있다. `graph.jsonl.gz`는 압축 해제 시 사례당 JSON 한 줄이며, 각 간선은 두 노드, 직접 관측 또는 추론, 원본 식별자와 참조, 관측·취득 시점, 증거 계통 및 규칙 버전을 갖는다. 관측 시점을 확정할 수 없는 자료는 원본에 있는 취득 시점만 기록한다. `independent-review.json`은 표본 시드, 모집단과 계층별 선택 ID 및 행안부·MOLIT 검토 기록을 보존한다.

다음 명령은 별도 PostgreSQL 인스턴스의 새 감사 DB를 대상으로 한다. V1 감사 스키마가 이미 있는 경우 V2 마이그레이션부터 실행한다. V2 스키마는 V1의 `run` 테이블을 재사용하고 식별자 노드와 직접·추론 간선을 관계형 테이블로 저장한다.

```sh
psql "$COMPLEX_IDENTITY_AUDIT_DSN" -v ON_ERROR_STOP=1 -f db/audit/complex_identity_v1.sql
psql "$COMPLEX_IDENTITY_AUDIT_DSN" -v ON_ERROR_STOP=1 -f db/audit/complex_identity_v2.sql
python -m scripts.identity.complex_identity_v2_store artifacts/complex-identity-v2-20261122
```

감사 저장기는 전용 DB 이름, 실행·입력·그래프 해시와 코호트를 검사한다. 기존 실행을 재시도하면 기존 결과의 일치를 확인한다. 운영 검증은 DB 읽기 전용 연결의 전체 매핑과 세 서비스 GET 응답을 해시한다.

```sh
python -m scripts.identity.complex_identity_v2_verify_service /tmp/jeju-v2-service-before.json
python -m scripts.identity.complex_identity_v2 --out artifacts/complex-identity-v2-20261122
python -m scripts.identity.complex_identity_v2_verify_service /tmp/jeju-v2-service-after.json
cmp /tmp/jeju-v2-service-before.json /tmp/jeju-v2-service-after.json
```

"""Register a read-only investigation router without replacing existing V2 main."""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
main = root / 'backend/app/main.py'
router = root / 'backend/app/api/v2_kcr_html_audit.py'
page = root / 'backend/app/static/kcr-html-audit.html'
if not main.is_file() or not router.is_file() or not page.is_file():
    raise SystemExit('필수 파일 누락: backend/app/main.py, api/v2_kcr_html_audit.py, static/kcr-html-audit.html')
body = main.read_text(encoding='utf-8')
sentinel = 'app.include_router(kcr_html_audit_router)'
if sentinel in body:
    print('이미 등록되어 있습니다. main.py 변경 없음.')
else:
    if 'app = FastAPI(' not in body:
        raise SystemExit('FastAPI app 정의를 찾을 수 없어 자동 수정 중단')
    backup = main.with_name('main.py.before_kcr_html_audit')
    if not backup.exists():
        backup.write_text(body, encoding='utf-8')
    main.write_text(body.rstrip() + '\n\n# KCR detailed HTML visual comparison (read-only)\n'
        + 'from .api.v2_kcr_html_audit import router as kcr_html_audit_router\n'
        + 'app.include_router(kcr_html_audit_router)\n', encoding='utf-8')
    print('HTML 구조 비교 페이지 등록 완료. 원본 백업:', backup)

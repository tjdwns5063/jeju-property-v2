"""Idempotently register the read-only investigation router in the existing V2 app.

No DB changes. Keeps a backup copy of main.py before modifying it.
"""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
main = root / 'backend' / 'app' / 'main.py'
module = root / 'backend' / 'app' / 'api' / 'v2_unlinked.py'
page = root / 'backend' / 'app' / 'static' / 'unlinked.html'
if not all(p.is_file() for p in (main,module,page)):
    raise SystemExit('누락 파일 있음: backend/app/main.py, api/v2_unlinked.py, static/unlinked.html 확인')
text = main.read_text(encoding='utf-8')
if 'app.include_router(v2_unlinked_router)' in text:
    print('이미 조사 페이지가 등록되어 있습니다. 파일 변경 없음.')
else:
    if 'app = FastAPI(' not in text:
        raise SystemExit('main.py에 FastAPI 앱 정의가 없습니다. 안전을 위해 자동 수정 중단')
    backup=main.with_name('main.py.before_unlinked_page')
    if not backup.exists():
        backup.write_text(text,encoding='utf-8')
    main.write_text(text.rstrip()+"\n\n# V2 KCR unlinked listing investigation (read-only)\n"
                    +"from .api.v2_unlinked import router as v2_unlinked_router\n"
                    +"app.include_router(v2_unlinked_router)\n",encoding='utf-8')
    print('조사 페이지 등록 완료. main.py 원본 백업:', backup)

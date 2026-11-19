# V2 가격 분석 화면

매물 목록 API를 포함한 로컬 백엔드를 별도로 실행한다. 운영 API 컨테이너를 재시작하지 않는다. 저장소 루트에서:

```sh
docker compose run --rm --no-deps -p 127.0.0.1:8002:8000 -v "$PWD/backend/app:/srv/app:ro" api
```

다른 터미널에서 프런트엔드를 실행한다.

```sh
python3 frontend/server.py
```

브라우저에서 http://127.0.0.1:8080/ 을 연다. 프런트엔드 서버는 로컬에서만 수신하며 API 요청을 8002로 전달한다. 각각 Ctrl-C로 종료한다. 배포용 서버가 아니다. 이미 8080을 사용 중이면 `V2_FRONTEND_PORT=8081 python3 frontend/server.py`로 실행할 수 있다.

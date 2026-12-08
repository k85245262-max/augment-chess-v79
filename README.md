# 증강 체스 V79 공개 테스트 서버

GitHub의 새 저장소에 ZIP을 풀어 나온 파일들을 저장소 최상위에 업로드하세요. ZIP 자체를 올리지 마세요.
Render Web Service 설정: Python, Build Command `python -m py_compile server.py world76.py`, Start Command `python server.py`, Free, Singapore. 환경변수 AC_HOST=0.0.0.0, AC_SECURE_COOKIE=1. Render PORT 자동 적용.
상태 검사: /api/health.
일반판만 포함하며 관리자 페이지는 404를 반환합니다. 계정/전적 SQLite는 무료 인스턴스의 임시 파일 시스템에 저장되므로 재배포 또는 재시작으로 삭제될 수 있습니다. 방/채팅은 메모리에 저장됩니다. 이 배포는 테스트용이며 실제 운영 전 서버 권위형 게임 판정, 전적 검증 및 로그인 요청 제한 등 보안 보완이 필요합니다.

#!/usr/bin/env python3
"""
Callback 수신 테스트 서버 (dummy callback receiver)

vms-back 역할을 흉내내어, 5번 서버가 보내는 callback POST 를 받아 출력한다.
통합 테스트 시 callbackUrl 을 이 서버로 지정하면 callback body 를 눈으로 확인 가능.

사용법:
    python3 dummy_callback_server.py                 # 기본 포트 19999
    python3 dummy_callback_server.py --port 20000    # 포트 지정
    python3 dummy_callback_server.py --save           # 받은 콜백을 파일로도 저장

5번 서버 요청 시 callbackUrl 예:
    "callbackUrl": "http://192.168.50.245:19999"

종료: Ctrl+C
"""
import argparse
import json
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer


SAVE_DIR = "received_callbacks"


class CallbackHandler(BaseHTTPRequestHandler):
    # 클래스 변수 (인스턴스 간 공유)
    save_enabled = False
    count = 0

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        CallbackHandler.count += 1
        n = CallbackHandler.count

        print("\n" + "=" * 70)
        print(f"[#{n}] {ts}  POST {self.path}")
        print(f"     From: {self.client_address[0]}:{self.client_address[1]}")
        # 헤더 중 인증 관련만 보여주기
        api_key = self.headers.get("X-Api-Key")
        if api_key:
            masked = api_key[:8] + "…" + api_key[-4:] if len(api_key) > 12 else api_key
            print(f"     X-Api-Key: {masked}")
        print("-" * 70)

        # body 파싱 + 출력
        parsed = None
        try:
            parsed = json.loads(raw)
            pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
            print(pretty)

            # 핵심 필드 요약
            status = parsed.get("status")
            print("-" * 70)
            print(f"  status        : {status}")
            if "outputs" in parsed:
                print(f"  outputs       : {len(parsed['outputs'])}개")
            if "reports" in parsed:
                for r in parsed["reports"]:
                    if r.get("status") == "FAILED":
                        print(f"  report        : ❌ FAILED ({r.get('errorMessage', '')})")
                    else:
                        print(f"  report        : ✅ {r.get('filePath', '')}")
            if status == "FAILED":
                print(f"  errorCode     : {parsed.get('errorCode')}")
                print(f"  errorMessage  : {parsed.get('errorMessage')}")
        except json.JSONDecodeError:
            print("(JSON 파싱 실패, 원문 출력)")
            print(raw)

        print("=" * 70)

        # 파일 저장 (옵션)
        if CallbackHandler.save_enabled and parsed is not None:
            import os
            os.makedirs(SAVE_DIR, exist_ok=True)
            ext_job = parsed.get("externalJobId", f"unknown-{n}")
            fname = os.path.join(
                SAVE_DIR,
                f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{ext_job}.json"
            )
            with open(fname, "w", encoding="utf-8") as f:
                json.dump(parsed, f, indent=2, ensure_ascii=False)
            print(f"  💾 저장: {fname}")

        # 200 OK 응답
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"received": true}')

    def do_GET(self):
        # 헬스체크용
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
        else:
            self.send_response(404)
            self.end_headers()

    # 기본 액세스 로그 억제 (우리가 직접 출력하므로)
    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description="Callback 수신 테스트 서버")
    parser.add_argument("--port", type=int, default=19999, help="리스닝 포트 (기본 19999)")
    parser.add_argument("--host", default="0.0.0.0", help="바인드 주소 (기본 0.0.0.0)")
    parser.add_argument("--save", action="store_true", help="받은 콜백을 파일로 저장")
    args = parser.parse_args()

    CallbackHandler.save_enabled = args.save

    server = HTTPServer((args.host, args.port), CallbackHandler)
    print("=" * 70)
    print(f"📡 Callback 수신 서버 시작")
    print(f"   주소: http://{args.host}:{args.port}")
    print(f"   헬스: http://{args.host}:{args.port}/health")
    print(f"   저장: {'켜짐 (' + SAVE_DIR + '/)' if args.save else '꺼짐'}")
    print(f"   종료: Ctrl+C")
    print("=" * 70)
    print("callback 대기 중...")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n\n종료합니다. 총 {CallbackHandler.count}개 콜백 수신.")
        server.server_close()
        sys.exit(0)


if __name__ == "__main__":
    main()
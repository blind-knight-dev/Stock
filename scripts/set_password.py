#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
화면 잠금(index.html) 비밀번호 해시 설정 도우미.

- 비밀번호는 숨김 입력(getpass)으로만 받고, SHA-256 해시(hex)만 index.html 의
  `const AUTH_SHA256 = "...";` 에 써 넣는다. 원문은 어디에도 저장하지 않는다.
- 해제하려면 --clear (플레이스홀더 REPLACE_WITH_SHA256 으로 되돌림 → 잠금 비활성).

사용 예:
    python3 scripts/set_password.py              # 새 비밀번호 입력 (숨김)
    python3 scripts/set_password.py --clear      # 화면 잠금 끄기
    python3 scripts/set_password.py --file index.html

주의: 이 저장소는 공개(Public)다. 해시는 index.html 소스에 그대로 들어가므로
      누구나 볼 수 있고, 짧은 비밀번호는 오프라인 대입으로 추측될 수 있다.
      '가족 공유용 화면 가림' 이상의 보안이 필요하면 서버 인증을 써야 한다.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "REPLACE_WITH_SHA256"
PATTERN = re.compile(r'(const\s+AUTH_SHA256\s*=\s*")([^"]*)(";)')


def main() -> int:
    ap = argparse.ArgumentParser(description="화면 잠금 비밀번호(SHA-256) 설정")
    ap.add_argument("--file", default=str(ROOT / "index.html"), help="대상 index.html 경로")
    ap.add_argument("--password", help="(권장하지 않음) 명령줄 인자로 비밀번호 전달 — 셸 히스토리에 남을 수 있음")
    ap.add_argument("--clear", action="store_true", help="잠금 해제(플레이스홀더로 되돌림)")
    args = ap.parse_args()

    path = Path(args.file)
    if not path.exists():
        print(f"파일이 없습니다: {path}", file=sys.stderr)
        return 1
    html = path.read_text(encoding="utf-8")

    if args.clear:
        new_hash = PLACEHOLDER
    else:
        if args.password:
            pw = args.password
        else:
            pw = getpass.getpass("새 화면 잠금 비밀번호: ")
            if not pw:
                print("비밀번호가 비어 있습니다.", file=sys.stderr)
                return 1
            if getpass.getpass("한 번 더 입력: ") != pw:
                print("두 입력이 서로 다릅니다.", file=sys.stderr)
                return 1
        new_hash = hashlib.sha256(pw.encode("utf-8")).hexdigest()

    new_html, n = PATTERN.subn(lambda m: m.group(1) + new_hash + m.group(3), html, count=1)
    if n != 1:
        print("index.html 에서 `const AUTH_SHA256 = \"...\";` 를 찾지 못했습니다.", file=sys.stderr)
        return 1
    path.write_text(new_html, encoding="utf-8")
    if args.clear:
        print("화면 잠금을 해제했습니다(플레이스홀더로 되돌림).")
    else:
        print(f"AUTH_SHA256 = \"{new_hash}\" 로 저장했습니다.")
        print("비밀번호 원문은 저장되지 않았습니다. 원문은 따로 안전하게 보관하세요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

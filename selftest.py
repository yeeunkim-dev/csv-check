"""csv-check 시험 체크리스트: 알려진 함정을 profile.py가 찾는지 확인한다.

사용: python3 .claude/skills/csv-check/selftest.py
스킬이나 profile.py를 고친 뒤에 돌린다. 하나라도 실패하면 종료 코드 1.
- 모두마켓: 프로젝트의 input/data/에 모두마켓 데이터가 있을 때만 시험한다 (없으면 건너뜀).
- 예시 데이터: 규칙 파일이 없는 작은 CSV 두 개를 임시 폴더에 만들어 일반 기능을 시험한다.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODU = HERE.parents[2] / "input" / "data"
sys.stdout.reconfigure(encoding="utf-8")  # 한글 Windows(cp949)에서도 결과 출력이 깨지지 않게
sys.stderr.reconfigure(encoding="utf-8")

# (데이터, 파일, 깊게 여부, 출력에 있어야 할 문자열, 이 문자열이 뜻하는 함정)
CHECKS = [
    ("모두마켓", "orders", False, "| **유효 주문** | **7,635** |", "유효 주문은 canceled·C 전표·상쇄 원 주문을 뺀 7,635행"),
    ("모두마켓", "orders", False, "| C 취소 전표 | 1 |", "C 취소 전표 1행(C110065)"),
    ("모두마켓", "orders", False, "| `customer_id` | ID | 0 | 8,238 |", "customer_id가 주문마다 다름 → member_id로 세야 함"),
    ("모두마켓", "orders", False, "| FALL_FIRST | 1,211 |", "FALL_FIRST 쿠폰 주문 1,211행"),
    ("모두마켓", "orders", False, "| 규칙 파일 | 모두마켓 (`rules_modumarket.py`) |", "모두마켓 데이터면 규칙 파일을 자동으로 고름"),
    ("모두마켓", "order_items", False, "| -3,000 | 1 |", "취소 전표의 qty -3,000"),
    ("모두마켓", "order_items", False, "| 3,000 | 1 |", "O110065의 qty 3,000 (3,600만 원)"),
    ("모두마켓", "order_items", False, "| 값 하나에 1~4행 (평균 2.2) | 값마다 1행 |", "주문 1건에 상품 줄 1~4개 → 합치면 주문 수가 부풀려짐"),
    ("모두마켓", "members", False, "| 2026-09 | 3,269 |", "9월 가입자 급증"),
    ("모두마켓", "events", False, "| `member_id` | `members.member_id` | 3,112행 (고유 1,067개) | **확인 필요** |",
     "members.csv에 없는 member_id 1,067개(이벤트 3,112행)"),
    ("모두마켓", "customers", False, "| `member_id` | `members.member_id` | 0행 (고유 0개) | 통과 |", "고객→회원 매핑이 빠지지 않음"),
    ("모두마켓", "order_items", True, "| 같은 주문 안의 같은 상품 (키 열 중복과 같은 기준) | 0 |", "같은 값의 상품 줄을 의미상 중복으로 잘못 세지 않음"),
    ("모두마켓", "order_items", True, "`category` × `qty`", "값이 적은 수치 열(qty)도 교차표에 들어감"),
    ("모두마켓", "order_items", True, "## 날짜 세분화\n날짜 열 없음", "날짜 열이 없으면 빈 섹션 대신 안내"),
    ("예시", "users", False, "| `joined` | 날짜 |", "이름이 _ts가 아니어도 날짜 열을 찾음 (2025/01/05 형식)"),
    ("예시", "users", False, "| 규칙 파일 | 없음 |", "규칙 파일이 맞지 않는 데이터에는 규칙을 쓰지 않음"),
    ("예시", "payments", False, "pay_id: 0행 (자동 추정)", "키 열을 자동으로 추정"),
    ("예시", "payments", False, "| `user_id` | `users.user_id` | 2행 (고유 1개) | **확인 필요** |", "같은 폴더 CSV와 이름이 같은 ID 열로 자동 연결, users에 없는 회원을 찾음"),
    ("예시", "payments", False, "이 데이터에 맞는 규칙 파일(rules_*.py)이 없어 생략", "규칙 검사는 생략하고 안내"),
    ("예시", "payments", False, "| `pay_id` | `refunds.pay_id` | 4행 (고유 4개) | 참고 (키끼리 겹침 0%",
     "서로 겹치지 않는 키끼리(train.Id·test.Id 같은)는 '확인 필요'로 잘못 경고하지 않음"),
]

SAMPLE = {
    "users.csv": "user_id,joined,plan\nu1,2025/01/05,free\nu2,2025/01/20,pro\nu3,2025/02/03,free\n",
    "payments.csv": "pay_id,user_id,amount,paid_at\np1,u1,9900,2025-01-06 10:00\np2,u2,19900,2025-01-21 09:30\n"
                    "p3,u9,9900,2025-02-01 12:00\np4,u9,9900,2025-02-02 12:00\n",
    "refunds.csv": "pay_id,refund\np8,1000\np9,500\n",
}


def run(path, deep):
    out = subprocess.run(
        [sys.executable, str(HERE / "profile.py"), str(path), "--no-save"] + (["--deep"] if deep else []),
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return out.stdout


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        sample = Path(tmp) / "sample"
        sample.mkdir()
        for name, text in SAMPLE.items():
            (sample / name).write_text(text)
        folders = {"모두마켓": MODU if (MODU / "orders.csv").exists() else None, "예시": sample}
        outputs = {}
        failed = skipped = 0
        print("| 데이터 | 파일 | 모드 | 함정 | 결과 |\n|---|---|---|---|---|")
        for data, stem, deep, needle, trap in CHECKS:
            mode = "깊게" if deep else "기본"
            if folders[data] is None:
                skipped += 1
                print(f"| {data} | {stem} | {mode} | {trap} | 건너뜀 (데이터 없음) |")
                continue
            if (data, stem, deep) not in outputs:
                outputs[(data, stem, deep)] = run(folders[data] / f"{stem}.csv", deep)
            ok = needle in outputs[(data, stem, deep)]
            failed += not ok
            print(f"| {data} | {stem} | {mode} | {trap} | {'찾음' if ok else '**못 찾음**'} |")
    done = len(CHECKS) - skipped
    print(f"\n{done - failed}/{done} 통과" + (f" ({skipped}개 건너뜀)" if skipped else ""))
    sys.exit(1 if failed else 0)

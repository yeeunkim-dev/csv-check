"""모두마켓 데이터 규칙. 같은 폴더에 모두마켓 CSV 다섯 개가 모두 있을 때만 profile.py가 쓴다.

정의는 input/context.md(공식 정의)와 input/data/README.md(값 목록)를 따른다.
다른 데이터에 규칙을 넣으려면 이 파일을 본떠 rules_<이름>.py를 만든다.
필요한 것: NAME, applies(data_dir), 그리고 필요한 것만 KEYS, EXTRA_LINKS, rules(), semantic()
"""
import pandas as pd

NAME = "모두마켓"
FILES = {"orders", "order_items", "customers", "members", "events"}

# 파일별 키 열 (없으면 profile.py가 자동 추정)
KEYS = {
    "orders": ["order_id"],
    "order_items": ["order_id", "product_id"],
    "customers": ["customer_id"],
    "members": ["member_id"],
    "events": ["session_id", "event_ts", "event_type"],
}
# 이름이 달라 자동으로 못 찾는 연결: (파일, 열) → (파일, 열)
EXTRA_LINKS = {("orders", "ref_order_id"): ("orders", "order_id")}
ALLOWED = {
    "members": {"signup_channel": {"organic", "search_ad", "social_ad", "referral"}},
    "orders": {"status": {"delivered", "canceled"}},
    "events": {"event_type": {"visit", "view_item", "add_to_cart", "begin_checkout", "purchase"}},
}


def applies(data_dir):
    return FILES <= {p.stem for p in data_dir.glob("*.csv")}


def rules(df, stem, table):
    """(먼저 출력할 표, [(규칙, 해당 행 수, 기대: 0 또는 '참고')], 요약에 남길 값)을 돌려준다."""
    checks, extra, keep = [], "", {}
    for col, allowed in ALLOWED.get(stem, {}).items():
        bad = int((~df[col].dropna().isin(allowed)).sum())
        checks.append((f"`{col}` 값은 {', '.join(sorted(allowed))} 중 하나", bad, 0))
    if stem == "orders":
        slip = df["order_id"].str.startswith("C")
        offset = df["order_id"].isin(df.loc[slip, "ref_order_id"].dropna())
        canceled = df["status"] == "canceled"
        checks += [
            ("C 취소 전표에는 `ref_order_id`가 있다", int((slip & df["ref_order_id"].isna()).sum()), 0),
            ("`ref_order_id`는 C 취소 전표에만 있다", int((~slip & df["ref_order_id"].notna()).sum()), 0),
            ("`ref_order_id`가 가리키는 원 주문이 있다", int((~df["ref_order_id"].dropna().isin(df["order_id"])).sum()), 0),
        ]
        excluded = canceled | slip | offset
        extra = table(["유효 주문 계산", "행 수"], [
            ["canceled 상태", f"{int(canceled.sum()):,}"],
            ["C 취소 전표", f"{int(slip.sum()):,}"],
            ["취소 전표가 상쇄한 원 주문", f"{int(offset.sum()):,}"],
            ["제외 합계 (겹침은 한 번)", f"{int(excluded.sum()):,}"],
            ["**유효 주문**", f"**{int((~excluded).sum()):,}**"],
        ], ["---", "---:"])
        keep["valid_orders"] = int((~excluded).sum())
    if stem == "order_items":
        slip = df["order_id"].str.startswith("C")
        checks += [
            ("0 이하 `qty`는 C 취소 전표에만 있다", int(((df["qty"] <= 0) & ~slip).sum()), 0),
            ("C 취소 전표의 `qty`는 음수다", int(((df["qty"] > 0) & slip).sum()), 0),
            ("`unit_price`는 0보다 크다", int((df["unit_price"] <= 0).sum()), 0),
        ]
    if stem == "customers":
        checks.append(("`customer_id` 하나에 `member_id`는 하나", int(df.groupby("customer_id")["member_id"].nunique().gt(1).sum()), 0))
    if stem == "events":
        checks.append(("비회원 이벤트(`member_id` 빈칸) — 회원 단위 분석에서 빠짐", int(df["member_id"].isna().sum()), "참고"))
    return extra, checks, keep


def semantic(df, stem, data_dir):
    """의미상 중복의 기준: (비교할 표, 기준 열, 설명). 없으면 None(일반 기준 사용)."""
    if stem == "orders":
        cust = pd.read_csv(data_dir / "customers.csv", dtype=str)
        d = df.merge(cust, on="customer_id", how="left")
        d["minute"] = d["order_ts"].dt.floor("min")
        return d, ["member_id", "minute"], "같은 회원이 같은 분(分)에 넣은 주문"
    if stem == "events":
        return df, ["session_id", "event_ts", "event_type"], "같은 세션·시각·이벤트"
    if stem == "order_items":
        # 같은 상품을 같은 수량·단가로 산 줄은 주문이 달라도 값이 같으므로, 같은 주문 안에서만 본다
        return df, ["order_id", "product_id"], "같은 주문 안의 같은 상품 (키 열 중복과 같은 기준)"
    return None

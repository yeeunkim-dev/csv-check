"""CSV 하나를 점검해 마크다운 표로 출력한다. /csv-check 스킬이 부른다.

사용: python3 .claude/skills/csv-check/profile.py <CSV 경로> [--deep] [--no-save]
- 기본: 기본 정보, 열, 수치 분포, 범주 상위 값, 날짜, 같은 폴더 CSV와의 연결, 규칙 검사, 지난 점검과 비교
- --deep: 교차표, 날짜 세분화(일·요일·시간대), 의미상 중복, 차트(PNG)
- 같은 폴더의 다른 CSV를 '같은 데이터 묶음'으로 보고, 이름이 같은 ID 열끼리 자동으로 맞춰 본다.
- 규칙 검사는 이 폴더의 rules_*.py 중 그 데이터에 맞는 것이 있을 때만 한다 (예: rules_modumarket.py).
- 점검 요약은 <프로젝트>/outputs/csv-check/에 저장해 다음 점검 때 비교한다.
  프로젝트는 CSV 위쪽에서 처음 만나는 git 저장소, 없으면 CSV가 있는 폴더.
"""
import importlib.util
import json
import re
import sys
from datetime import datetime
from itertools import combinations
from pathlib import Path

import pandas as pd

# 한글 Windows는 출력을 cp949로 내보내 히스토그램의 █ 등에서 UnicodeEncodeError가 난다. 운영체제와 상관없이 UTF-8로 고정한다.
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
SKILL_PROJECT = HERE.parents[2]  # 프로젝트의 .claude/skills/csv-check/에 설치됐을 때의 프로젝트

TOP_N = 10
BAR_WIDTH = 20
LOW_CARD = 10  # 고유 값이 이 이하면 범주로 보고 교차표에 쓴다
ID_RATIO = 0.9  # 고유 값 비율이 이 이상이면 ID 열로 본다
DATE_PATTERN = r"^\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})"
SKIP_DIRS = {"outputs", "node_modules", "__pycache__"}


# ---------- 출력 도우미 ----------

def table(headers, rows, align=None):
    align = align or ["---"] * len(headers)
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(align) + "|"]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def bar(n, top):
    return "█" * max(1, round(BAR_WIDTH * n / top)) if n and top else ""


def num(x):
    if pd.isna(x):
        return "-"
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,.2f}"


def pct(n, total):
    return f"{n / total:.1%}" if total else "-"


def section(title):
    print(f"\n## {title}")


def rel(p):
    try:
        return Path(p).resolve().relative_to(ROOT)
    except ValueError:
        return p


# ---------- 읽기 ----------

def resolve(arg):
    p = Path(arg)
    if not p.is_absolute() and not p.exists():
        p = SKILL_PROJECT / arg
    return p.resolve()


def project_root(path):
    for p in path.parents:
        if (p / ".git").exists():
            return p
    return path.parent


def find_profile(data_dir):
    """이 폴더의 rules_*.py 중 이 데이터에 맞는 규칙 파일을 찾는다. 없으면 None."""
    for f in sorted(HERE.glob("rules_*.py")):
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if mod.applies(data_dir):
            return mod
    return None


def date_cols(df):
    return df.attrs.get("date_cols", [])


def to_dates(s):
    parsed = pd.to_datetime(s, format="ISO8601", errors="coerce")
    if parsed[s.notna()].isna().any():
        parsed = pd.to_datetime(s, format="mixed", errors="coerce")
    return parsed


def load(path):
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    dates = []
    for c in df.columns:
        s = df[c].dropna()
        if s.empty:
            continue
        converted = pd.to_numeric(df[c], errors="coerce")
        if converted.notna().sum() == len(s):
            df[c] = converted
        elif s.head(500).str.match(DATE_PATTERN).all():
            # 이름과 상관없이, 값이 모두 날짜로 읽히면 날짜 열로 본다
            parsed = to_dates(df[c])
            if parsed[df[c].notna()].notna().all():
                df[c] = parsed
                dates.append(c)
    df.attrs["date_cols"] = dates
    return df


def id_name(c):
    return bool(re.search(r"(^|[_\s])id$", c, re.I) or c.endswith(("Id", "ID")))


def kind(df, c):
    s = df[c]
    if c in date_cols(df):
        return "날짜"
    many = s.nunique() > LOW_CARD
    if pd.api.types.is_numeric_dtype(s):
        return "ID" if id_name(c) and many else "수치"
    if (id_name(c) or s.nunique() >= ID_RATIO * s.notna().sum()) and many:
        return "ID"
    return "범주"


def key_columns(df, stem, prof):
    if prof and stem in getattr(prof, "KEYS", {}):
        return [k for k in prof.KEYS[stem] if k in df.columns], "규칙 파일"
    for c in df.columns:
        if (kind(df, c) == "ID" or id_name(c)) and df[c].notna().all() and df[c].is_unique:
            return [c], "자동 추정"
    return [], None


# ---------- 기본 섹션 ----------

def basic(df, stem, prof, summary):
    section("기본 정보")
    keys, source = key_columns(df, stem, prof)
    key_dup = int(df.duplicated(keys).sum()) if keys else None
    rows = [
        ["파일", f"`{rel(PATH)}`"],
        ["크기", f"{len(df):,}행 × {df.shape[1]}열"],
        ["키 열 중복", f"{'+'.join(keys)}: {key_dup:,}행 ({source})" if keys else "키 열을 찾지 못함 (값이 모두 다른 ID 열 없음)"],
        ["완전 중복 행", f"{int(df.duplicated().sum()):,}행"],
        ["같은 폴더의 다른 CSV", f"{len(OTHERS)}개"],
        ["규칙 파일", f"{prof.NAME} (`{Path(prof.__file__).name}`)" if prof else "없음"],
    ]
    print(table(["항목", "값"], rows))
    summary["rows"] = len(df)
    summary["columns"] = list(df.columns)
    summary["key_dup"] = key_dup


def columns(df, summary):
    section("열")
    rows = []
    summary["cols"] = {}
    for c in df.columns:
        s = df[c]
        example = s.dropna().iloc[0] if s.notna().any() else "-"
        rows.append([f"`{c}`", kind(df, c), f"{int(s.isna().sum()):,}", f"{s.nunique():,}", example])
        summary["cols"][c] = {"null": int(s.isna().sum()), "unique": int(s.nunique())}
    print(table(["열", "종류", "빈 값", "고유 값 수", "예시 값"], rows, ["---", "---", "---:", "---:", "---"]))


def numeric(df, summary):
    cols = [c for c in df.columns if kind(df, c) == "수치"]
    section("수치 분포")
    if not cols:
        print("수치 열 없음")
        return
    rows = []
    summary["numeric"] = {}
    for c in cols:
        s = df[c].dropna()
        q = s.quantile([0.01, 0.5, 0.99])
        stats = {
            "min": s.min(), "p1": q[0.01], "p50": q[0.5], "p99": q[0.99], "max": s.max(),
            "over_p99": int((s > q[0.99]).sum()), "under_p1": int((s < q[0.01]).sum()),
            "le_zero": int((s <= 0).sum()),
        }
        summary["numeric"][c] = {k: float(v) for k, v in stats.items()}
        rows.append([f"`{c}`"] + [num(stats[k]) for k in ["min", "p1", "p50", "p99", "max"]]
                    + [f"{stats['under_p1']:,}", f"{stats['over_p99']:,}", f"{stats['le_zero']:,}"])
    print(table(["열", "min", "p1", "중앙값", "p99", "max", "p1 미만", "p99 초과", "0 이하"], rows,
                ["---"] + ["---:"] * 8))
    for c in cols:
        print(f"\n`{c}` 히스토그램")
        print(histogram(df[c].dropna()))


def histogram(s):
    if s.nunique() <= LOW_CARD:
        counts = s.value_counts().sort_index()
        labels = [num(v) for v in counts.index]
    else:
        lo, hi = s.quantile(0.01), s.quantile(0.99)
        inner = s[(s >= lo) & (s <= hi)]
        binned = pd.cut(inner, bins=8, include_lowest=True).value_counts().sort_index()
        labels = [f"{num(max(iv.left, lo))} ~ {num(iv.right)}" for iv in binned.index]
        counts = binned
        if (s < lo).any():
            labels = [f"< {num(lo)} (p1 미만)"] + labels
            counts = pd.concat([pd.Series([(s < lo).sum()]), counts])
        if (s > hi).any():
            labels = labels + [f"> {num(hi)} (p99 초과)"]
            counts = pd.concat([counts, pd.Series([(s > hi).sum()])])
    top = counts.max()
    rows = [[l, f"{n:,}", bar(n, top)] for l, n in zip(labels, counts.values)]
    return table(["구간·값", "행 수", "분포"], rows, ["---", "---:", "---"])


def categorical(df, summary):
    section(f"범주 상위 값 (열마다 상위 {TOP_N}개)")
    cols = [c for c in df.columns if kind(df, c) == "범주"]
    ids = [c for c in df.columns if kind(df, c) == "ID"]
    if ids:
        print("ID로 보여 분포를 생략한 열: " + ", ".join(f"`{c}`" for c in ids) + "\n")
    if not cols:
        print("범주 열 없음")
        return
    rows = []
    summary["categorical"] = {}
    for c in cols:
        vc = df[c].fillna("(빈칸)").value_counts()
        top, rest = vc.head(TOP_N), vc.iloc[TOP_N:]
        summary["categorical"][c] = {str(k): int(v) for k, v in top.items()}
        mx = top.max()
        for i, (v, n) in enumerate(top.items()):
            rows.append([f"`{c}`" if i == 0 else "", v, f"{n:,}", pct(n, len(df)), bar(n, mx)])
        if len(rest):
            rows.append(["", f"나머지 {len(rest)}개 값", f"{rest.sum():,}", pct(rest.sum(), len(df)), ""])
    print(table(["열", "값", "행 수", "비율", "분포"], rows, ["---", "---", "---:", "---:", "---"]))


def dates(df, summary):
    section("날짜 범위와 월별 행 수")
    cols = date_cols(df)
    if not cols:
        print("날짜 열 없음 (값이 모두 날짜로 읽히는 열이 없음)")
        return
    summary["monthly"] = {}
    for c in cols:
        s = df[c].dropna()
        print(f"`{c}`: {s.min()} ~ {s.max()}\n")
        m = s.dt.to_period("M").value_counts().sort_index()
        summary["monthly"][c] = {str(k): int(v) for k, v in m.items()}
        print(table(["월", "행 수", "분포"], [[str(k), f"{v:,}", bar(v, m.max())] for k, v in m.items()],
                    ["---", "---:", "---"]))


def raw_column(path, col):
    return pd.read_csv(path, usecols=[col], dtype=str, keep_default_na=False, na_values=[""])[col].dropna()


def links(df, stem, prof, summary):
    section("같은 폴더 CSV와의 연결")
    pairs = []  # (이 파일의 열, 상대 파일 경로, 상대 열)
    for c in [c for c in df.columns if kind(df, c) == "ID" or id_name(c)]:
        pairs += [(c, p, c) for p in OTHERS if c in header(p)]
    for (s, c), (t, tc) in getattr(prof, "EXTRA_LINKS", {}).items() if prof else []:
        if s == stem and c in df.columns:
            pairs.append((c, PATH.with_name(f"{t}.csv"), tc))
    if not pairs:
        print("이름이 같은 ID 열을 가진 CSV가 같은 폴더에 없음")
        return
    rows = []
    summary["links"] = {}
    for col, path, tcol in pairs:
        mine, other = raw_column(PATH, col), raw_column(path, tcol)
        gone = mine[~mine.isin(other)]
        # 상대 파일에서 그 열이 키(값마다 1행)면 그 파일이 정의 파일이다. 거기서 못 찾으면 데이터 문제.
        # 단, 양쪽 다 키이고 겹치는 값이 절반도 안 되면 서로 다른 집합(예: train.Id와 test.Id)으로 본다
        overlap = 1 - len(gone) / len(mine) if len(mine) else 0
        key_to_key = mine.is_unique and other.is_unique
        is_home = other.is_unique and not (path == PATH and col == tcol) and (not key_to_key or overlap >= 0.5)
        if is_home:
            verdict = "통과" if gone.empty else "**확인 필요**"
        else:
            verdict = f"참고 (키끼리 겹침 {overlap:.0%}, 서로 다른 집합으로 보임)" if key_to_key else "참고"
        rows.append([f"`{col}`", f"`{path.stem}.{tcol}`", f"{len(gone):,}행 (고유 {gone.nunique():,}개)", verdict,
                     shape(mine), shape(other)])
        summary["links"][f"{col}->{path.stem}.{tcol}"] = len(gone)
    print("상대 파일에서 그 열이 값마다 1행(키)이면 정의 파일로 보고, 거기서 못 찾으면 '확인 필요'. 그 밖은 참고\n")
    print(table(["이 파일의 열", "연결 파일.열", "상대 파일에 없는 값", "판정", "이 파일 쪽", "상대 파일 쪽"], rows,
                ["---", "---", "---:", "---", "---", "---"]))


def shape(values):
    per_key = values.value_counts()
    if per_key.empty or per_key.max() == 1:
        return "값마다 1행"
    return f"값 하나에 {per_key.min()}~{per_key.max()}행 (평균 {per_key.mean():.1f})"


def header(path):
    return pd.read_csv(path, nrows=0).columns


def rules(df, stem, prof, summary):
    section("정의 기반 규칙 검사")
    if not prof:
        print("이 데이터에 맞는 규칙 파일(rules_*.py)이 없어 생략")
        return
    extra, checks, keep = prof.rules(df, stem, table)
    summary.update(keep)
    if extra:
        print(extra + "\n")
    if not checks:
        print(f"{prof.NAME} 규칙 파일에 이 파일({stem}) 규칙 없음")
        return
    rows = [[r, f"{n:,}", "통과" if exp == 0 and n == 0 else ("참고" if exp == "참고" else "**확인 필요**")]
            for r, n, exp in checks]
    summary["rules"] = {r: n for r, n, _ in checks}
    print(table(["규칙", "해당 행 수", "결과"], rows, ["---", "---:", "---"]))


def compare(summary):
    section("지난 점검과 비교")
    if not SUMMARY.exists():
        print("첫 점검이라 비교할 기록이 없음")
        return
    prev = json.loads(SUMMARY.read_text(encoding="utf-8"))
    rows = []
    if prev["rows"] != summary["rows"]:
        rows.append(["행 수", f"{prev['rows']:,}", f"{summary['rows']:,}"])
    for c in set(prev["columns"]) ^ set(summary["columns"]):
        rows.append([f"열 `{c}`", "있음" if c in prev["columns"] else "없음", "있음" if c in summary["columns"] else "없음"])
    for c, now in summary["cols"].items():
        before = prev["cols"].get(c)
        if before and before["null"] != now["null"]:
            rows.append([f"`{c}` 빈 값", f"{before['null']:,}", f"{now['null']:,}"])
    for key in ["valid_orders", "key_dup"]:
        if prev.get(key) != summary.get(key):
            rows.append([key, prev.get(key), summary.get(key)])
    for r, n in summary.get("rules", {}).items():
        if prev.get("rules", {}).get(r) != n:
            rows.append([f"규칙: {r}", prev.get("rules", {}).get(r, "-"), n])
    for c, months in summary.get("monthly", {}).items():
        new = sorted(set(months) - set(prev.get("monthly", {}).get(c, {})))
        if new:
            rows.append([f"`{c}` 새 월", "-", ", ".join(new)])
    print(f"지난 점검: {prev['checked_at']}\n")
    print(table(["항목", "지난 점검", "이번"], rows) if rows else "달라진 점 없음")


# ---------- 깊게 ----------

def crosstabs(df):
    section("교차표 (범주 × 범주, 월 × 범주)")
    # 값이 적은 수치 열(예: qty 1~3)도 범주처럼 교차한다.
    # 값이 1% 미만으로만 채워진 열(예: ref_order_id)은 교차해도 볼 것이 없어 뺀다
    cats = [c for c in df.columns if kind(df, c) in ("범주", "수치") and df[c].nunique(dropna=False) <= LOW_CARD
            and df[c].notna().mean() >= 0.01]
    frame = df[cats].astype(object).fillna("(빈칸)")
    for c in date_cols(df):
        frame[f"{c} 월"] = df[c].dt.to_period("M").astype(str)
    pairs = list(combinations(cats, 2)) + [(f"{d} 월", c) for d in date_cols(df) for c in cats]
    if not pairs:
        print("교차할 범주 열이 두 개 이상 없음")
        return
    for a, b in pairs:
        ct = pd.crosstab(frame[a], frame[b])
        print(f"\n`{a}` × `{b}` (괄호는 행 비율)")
        share = ct.div(ct.sum(axis=1), axis=0)
        rows = [[str(i)] + [f"{ct.loc[i, j]:,} ({share.loc[i, j]:.0%})" for j in ct.columns] for i in ct.index]
        print(table([a] + [str(j) for j in ct.columns], rows, ["---"] + ["---:"] * len(ct.columns)))


def date_detail(df):
    section("날짜 세분화")
    days = ["월", "화", "수", "목", "금", "토", "일"]
    if not date_cols(df):
        print("날짜 열 없음")
    for c in date_cols(df):
        s = df[c].dropna()
        full = pd.date_range(s.min().normalize(), s.max().normalize(), freq="D")
        daily = s.dt.normalize().value_counts().reindex(full, fill_value=0)
        empty = daily[daily == 0].index
        print(f"\n`{c}` 일별: 하루 {daily.min():,}~{daily.max():,}행, 중앙값 {daily.median():,.0f}행. "
              f"행이 없는 날 {len(empty)}일" + (f" ({', '.join(d.strftime('%m-%d') for d in empty[:10])})" if len(empty) else ""))
        top = daily.sort_values(ascending=False).head(5)
        print("\n가장 많은 날 5일\n" + table(["날짜", "행 수"], [[d.strftime("%Y-%m-%d"), f"{n:,}"] for d, n in top.items()], ["---", "---:"]))
        wd = s.dt.dayofweek.value_counts().reindex(range(7), fill_value=0)
        print("\n요일\n" + table(["요일", "행 수", "분포"], [[days[i], f"{n:,}", bar(n, wd.max())] for i, n in wd.items()], ["---", "---:", "---"]))
        hr = s.dt.hour.value_counts().reindex(range(24), fill_value=0)
        print("\n시간대\n" + table(["시", "행 수", "분포"], [[f"{h:02d}", f"{n:,}", bar(n, hr.max())] for h, n in hr.items()], ["---", "---:", "---"]))


def semantic_dups(df, stem, prof):
    section("의미상 중복")
    spec = prof.semantic(df, stem, PATH.parent) if prof and hasattr(prof, "semantic") else None
    if spec:
        d, cols, rule = spec
    else:
        d = df.drop(columns=[c for c in df.columns if kind(df, c) == "ID"])
        cols, rule = list(d.columns), "ID 열을 뺀 나머지 값이 모두 같은 행"
        if not cols:
            print("ID 열밖에 없어 의미상 중복을 볼 수 없음 (키 열 중복은 '기본 정보' 참고)")
            return
    dup = d[d.duplicated(cols, keep=False)]
    print(table(["기준", "해당 행 수", "묶음 수"], [[rule, f"{len(dup):,}", f"{dup.groupby(cols).ngroups:,}" if len(dup) else "0"]],
                ["---", "---:", "---:"]))
    if len(dup):
        ex = dup.sort_values(cols).head(6)
        print("\n예시 (최대 6행)\n" + table(list(ex.columns), ex.astype(str).values.tolist()))


def charts(df):
    section("차트")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plots = [(c, "num") for c in df.columns if kind(df, c) == "수치"] + [(c, "date") for c in date_cols(df)]
    if not plots:
        print("그릴 수치·날짜 열 없음")
        return
    fig, axes = plt.subplots(len(plots), 1, figsize=(7, 2.6 * len(plots)), squeeze=False)
    for ax, (c, t) in zip(axes[:, 0], plots):
        s = df[c].dropna()
        if t == "num":
            lo, hi = s.quantile(0.01), s.quantile(0.99)
            ax.hist(s[(s >= lo) & (s <= hi)], bins=30, color="#4C72B0")
            ax.set_title(f"{c} (p1~p99, excluded {int(((s < lo) | (s > hi)).sum())} rows)")
        else:
            s.dt.normalize().value_counts().sort_index().plot(ax=ax, color="#4C72B0")
            ax.set_title(f"{c} daily rows")
    fig.tight_layout()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{KEY}_charts.png"
    fig.savefig(path, dpi=110)
    print(f"저장: `{rel(path)}`")


# ---------- 실행 ----------

def list_csvs():
    base = Path.cwd()
    found = [p for p in sorted(base.rglob("*.csv"))
             if not any(part.startswith(".") or part in SKIP_DIRS for part in p.relative_to(base).parts)]
    rows = [[f"`{p.relative_to(base)}`", f"{sum(1 for _ in open(p, encoding='utf-8', errors='ignore')) - 1:,}"] for p in found[:30]]
    print(table(["파일", "행 수(헤더 제외)"], rows) if rows else "이 폴더 아래에 CSV가 없음")
    if len(found) > 30:
        print(f"\n(그 밖에 {len(found) - 30}개 더 있음)")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    deep = "--deep" in sys.argv
    if not args:
        list_csvs()
        sys.exit("경로가 없습니다. 위 파일 중 하나를 골라 주세요.")
    PATH = resolve(args[0])
    if not PATH.exists():
        sys.exit(f"파일이 없습니다: {args[0]}")
    ROOT = project_root(PATH)
    OUT = ROOT / "outputs" / "csv-check"
    KEY = "__".join(Path(rel(PATH)).with_suffix("").parts)  # 예: input__data__orders
    SUMMARY = OUT / f"{KEY}_summary.json"
    OTHERS = [p for p in sorted(PATH.parent.glob("*.csv")) if p != PATH]
    stem = PATH.stem
    prof = find_profile(PATH.parent)
    df = load(PATH)
    summary ={"checked_at": datetime.now().isoformat(timespec="seconds"), "file": str(rel(PATH))}

    print(f"# /csv-check 점검: `{rel(PATH)}`" + (" (깊게)" if deep else ""))
    basic(df, stem, prof, summary)
    columns(df, summary)
    numeric(df, summary)
    categorical(df, summary)
    dates(df, summary)
    links(df, stem, prof, summary)
    rules(df, stem, prof, summary)
    if deep:
        crosstabs(df)
        date_detail(df)
        semantic_dups(df, stem, prof)
        charts(df)
    compare(summary)
    if "--no-save" not in sys.argv:  # selftest.py는 기록을 남기지 않는다
        OUT.mkdir(parents=True, exist_ok=True)
        SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\n점검 요약 저장: `{rel(SUMMARY)}`")

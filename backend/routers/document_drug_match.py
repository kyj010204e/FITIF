"""처방전 OCR 약품명을 HIRA 약물 마스터의 EDI 후보로 조회한다."""
import re
from decimal import Decimal
from unicodedata import normalize


def compact_name(value):
    compact = re.sub(r"\s+", "", normalize("NFKC", value).lower())
    compact = re.sub(r"(?<=\d)마이크로그램", "μg", compact)
    return re.sub(r"(?<=\d)밀리그램", "mg", compact)


# 수량 표기가 독립된 단위일 때만 제거한다. /mL·/mg 등 농도 단위는 보존한다.
PACKAGE = re.compile(r"/1(정|캡슐|포|앰플|병)$")
ROUTE = re.compile(r"\((?:내복|외용|주사)\)$")
LABELLED_STRENGTH = re.compile(
    r"(?P<name>.+(?P<form>정|캡슐|포|앰플|병))"
    r"(?P<amount>[0-9]{1,9}(?:\.[0-9]{1,6})?)(?P<unit>mg|μg)"
)

DRUG_NAME_LOOKUP = r"""
WITH master AS (
    SELECT drug_id, edi_code, drug_name,
           regexp_replace(
             regexp_replace(
               regexp_replace(lower(normalize(drug_name, NFKC)), '[[:space:]]+', '', 'g'),
               '([0-9])마이크로그램', '\1μg', 'g'),
             '([0-9])밀리그램', '\1mg', 'g') AS compact_name
    FROM public.drug
    WHERE NULLIF(BTRIM(edi_code), '') IS NOT NULL
),
product_names AS (
    SELECT *,
           regexp_replace(compact_name, '(?:_?\([^()]*\))+$', '') AS base_name,
           regexp_match(compact_name,
             '_?\((?:[^(),]+,)?([0-9]{1,9}(?:\.[0-9]{1,6})?)(mg|μg)/1(정|캡슐|포|앰플|병)\)$'
           ) AS single_unit_strength
    FROM master
),
ranked AS (
    SELECT drug_id, edi_code, drug_name,
           CASE
             WHEN compact_name = %s THEN 0
             WHEN %s AND base_name = %s THEN 1
             WHEN base_name = %s
              AND single_unit_strength[1]::numeric = %s
              AND single_unit_strength[2] = %s
              AND single_unit_strength[3] = %s
             THEN 2
           END AS priority
    FROM product_names
)
SELECT drug_id, edi_code, drug_name, priority > 0 AS requires_review
FROM ranked
WHERE priority = (SELECT min(priority) FROM ranked)
ORDER BY edi_code, drug_id
LIMIT 21
"""


def find_drug_matches(cursor, term, include_review_candidates):
    compact = compact_name(term)
    if re.fullmatch(r"[0-9]{9}", compact):
        cursor.execute(
            """
            SELECT drug_id, edi_code, drug_name, false
            FROM public.drug
            WHERE edi_code = %s
            ORDER BY drug_id
            LIMIT 21
            """,
            (compact,),
        )
    else:
        base = ROUTE.sub("", PACKAGE.sub("", compact))
        package = PACKAGE.search(compact)
        strength = LABELLED_STRENGTH.fullmatch(base) if include_review_candidates else None
        strength_values = (None, None, None, None)
        if strength and (not package or strength["form"] == package[1]):
            # 제품명에서 함량이 빠진 마스터 행도 제형 1단위당 동일한 함량을 명시한 경우만 후보로 표시한다.
            strength_values = (strength["name"], Decimal(strength["amount"]), strength["unit"], strength["form"])
        cursor.execute(
            DRUG_NAME_LOOKUP,
            (compact, include_review_candidates and bool(base), base, *strength_values),
        )
    return cursor.fetchall()

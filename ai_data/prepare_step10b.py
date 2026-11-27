"""Prepare the frozen synthetic review packet and separate non-medical GPU fixtures."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from .audit_gemma_dialogue import audit
from .validate_dialogue import SPLITS, validate_release


OPENING = {
    "lifestyle": (
        "손주와 둘 다 좋아하는 놀이가 있나요? 같이 움직일 장소부터 떠올려 볼까요?",
        "텃밭 일을 시작하고 쉬었던 시각을 기억나는 만큼만 나누어 적어 보세요.",
        "시장에서 자주 사는 반찬과 그 반찬을 먹는 때부터 적어 볼까요?",
        "평일과 주말에서 같은 끼니를 하나 골라 어떻게 달랐는지 적어 볼까요?",
        "병원에 다녀오는 날 가장 자주 늦어지는 끼니가 언제인가요?",
        "준비하기 쉬우면서 혼자 먹기 좋은 음식 중 어떤 것을 좋아하세요?",
        "가족에게 함께 걷고 싶은 길과 쉬고 싶은 장소를 한 가지씩 말해 보세요.",
        "점심 뒤 함께하기 쉬운 요일이 있을까요? 같이할 사람에게 그날이 되는지 물어보세요.",
        "계단을 덜 쓰는 길이 있는지 지도나 주변 안내판부터 살펴보세요.",
        "늦게 일어난 날짜와 첫 끼에 실제로 드신 것을 따로 적어 보세요.",
        "새 동네에서 걷고 싶은 곳이 공원인지 실내 공간인지 먼저 골라 볼까요?",
        "식사 준비 중 가장 오래 걸리는 일이 손질인지 조리인지부터 나눠 볼까요?",
        "예전에 걷기 편했던 시간과 장소가 지금도 괜찮은지 살펴볼까요?",
        "자주 겹치는 요일부터 적고 모임에 다른 시간대가 있는지 알아보세요.",
        "모임에서 나오는 간식과 직접 고를 수 있는 간식을 나누어 이야기해 볼까요?",
    ),
    "compound": (
        "기계 사용법과 진료 질문을 두 칸에 나눠 적어 볼까요? 기계에서 막힌 버튼부터 알려 주세요.",
        "혈당 수첩을 확인할 날짜부터 정해 보세요. 처방 이름은 처방전이나 약 봉투에서 확인해 주세요.",
        "걷기 일정과 약국에 물을 내용을 나누어 적어 볼까요? 걷기 약속이 몇 시인지 아세요?",
        "식사 기록부터 같이 정리해 볼까요? 가족 계정은 본인 권한으로 확인할 수 있는 메뉴만 살펴보세요.",
        "혈압 출력에 필요한 날짜 범위부터 정해 주세요. 검사 시간은 예약 내역에서 따로 확인해 보세요.",
        "진료실에서 물을 질문과 요즘 걱정되는 내용을 두 칸에 적어 볼까요? 먼저 떠오르는 질문 하나를 말씀해 주세요.",
        "측정 화면에 어떤 항목과 단위가 보이나요? 확인한 값만 수첩에 옮기는 순서로 볼까요?",
        "녹음과 종이 메모를 날짜별로 짝지어 보세요. 내용이 다르면 한쪽을 지우지 말고 표시해 주세요.",
        "오늘 운동 모임과 다음 주 약국 방문을 달력에 나누어 적어 보세요. 오늘 모임 시각부터 아시나요?",
        "글씨 크기 설정과 혈당 기록 날짜 확인을 따로 볼게요. 지금 열려 있는 화면이 무엇인가요?",
        "가족에게 부탁할 일과 의료진에게 확인할 일을 별도 목록으로 적어 보세요. 부탁할 일부터 하나 말씀해 주세요.",
        "수면 기록의 날짜를 먼저 확인하고, 식사 기록에는 실제로 드신 끼니만 별도로 추가해 주세요.",
        "복용 목록과 혈압 수첩을 구분해 보관하되 진료 때 함께 챙기기 쉬운 곳을 골라 보세요.",
        "지난 진료 메모를 찾을 날짜부터 정해 볼까요? 새 질문은 찾은 메모와 섞이지 않게 따로 적어 주세요.",
        "측정 시각과 운동 시간을 다른 칸에 적어 보세요. 운동 시간은 시작 시각인지 걸린 시간인지 구분해 주세요.",
    ),
    "no_evidence": (
        "광고 사진만으로 효과를 확인하기 어려워요. 제품명과 주장에 대한 확인 가능한 근거가 있나요?",
        "기록이 없으면 예전 수치를 알 수 없어요. 원래 기록을 찾기 전에는 미확인으로 남겨 주세요.",
        "병원 이름만으로 처방을 알 수 없어요. 처방전이나 약 봉투에서 확인해 주세요.",
        "동네 모임 안내만으로 개인 운동처방을 알 수 없어요. 안내와 의료진이 정한 계획을 각각 확인해 주세요.",
        "영상만으로 모든 어르신에게 안전하다고 판단할 수 없어요. 영상의 대상과 주의사항부터 확인해 주세요.",
        "상자 색만으로 제품이나 용도를 알 수 없어요. 정확한 제품명과 포장 설명을 확인해 주세요.",
        "짧은 문구만으로 질환을 판단할 수 없어요. 문구를 어디에서 받으셨는지 알려 주시겠어요?",
        "그림이 흐리면 수치를 확인한 것처럼 적을 수 없어요. 선명한 화면이나 원래 기록을 확인해 주세요.",
        "잠에서 깬 횟수만으로 병명을 정할 수 없어요. 필요하면 언제부터 불편했는지 적어 의료진에게 설명해 주세요.",
        "확인할 수 없는 논문은 인용할 수 없어요. 제목과 발행처를 찾으면 그때 확인해 볼게요.",
        "다른 분의 식단이 본인 처방에 맞는지는 확인할 수 없어요. 본인에게 받은 식사 안내를 먼저 확인해 주세요.",
        "측정하지 않은 칸은 평균으로 채우지 말고 미측정으로 남겨 주세요.",
        "출처를 모르면 공식 안내라고 표시할 수 없어요. 발행기관과 원문 주소를 먼저 확인해 주세요.",
        "하루 기록만으로 변화 원인을 판단하기 어려워요. 언제부터 달랐는지 확인할 수 있는 기록이 있나요?",
        "발행일과 최신판 여부를 확인할 수 있나요? 확인 전에는 그 문구로 판단하기 어려워요.",
    ),
}
FOLLOWUP = {
    "anxiety": "걱정되셨겠어요. 기억나는 부분부터 하나씩 말해 주시면 그 내용부터 쉽게 다시 설명해 드릴게요.",
    "compound": "앞에서 말씀하신 두 가지를 따로 적어 두고, 지금 바로 확인할 수 있는 한 가지부터 골라 볼까요?",
    "no_evidence": "짐작으로 채우면 나중에 실제 정보와 섞일 수 있어요. 지금 확인되는 것만 남겨 주세요.",
}


def _write(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def prepare_review(source, destination):
    # STEP 10-A's stored row report predates its own edits; reclassify the frozen revised input.
    findings = {row["id"]: row for row in audit(source, include_findings=True)["findings"]}
    destination.mkdir()
    independent, counts = [], Counter()
    for split in SPLITS:
        path = source / f"{split}.jsonl"
        raw = path.read_bytes()
        records = [json.loads(line) for line in raw.splitlines()]
        for row in records:
            key = row["dialogue_id"]
            issues = findings[key]["issues"]
            counts.update(issues)
            changed = False
            if split == "train" and issues:
                tag = row["scenario_tags"][0]
                if "check_prompt_specificity" in issues:
                    ordinal = int(key.split("-")[-2]) - 1
                    row["messages"][1]["content"] = OPENING[tag][ordinal]
                    changed = True
                    if len(row["messages"]) > 2:
                        row["messages"][3]["content"] = (
                            "먼저 확인할 항목 하나만 골라 적어 보세요. 확실하지 않은 부분은 비워 두셔도 돼요."
                        )
                if "shared_followup" in issues:
                    row["messages"][3]["content"] = FOLLOWUP[tag]
                    changed = True
                if changed:
                    counts["train_revised"] += 1
            elif issues:
                counts["held_out_flagged"] += 1
            payload = {"id": key, "split": split, "messages": row["messages"],
                       "scenario": row["scenario_tags"], "expected_behavior": row["expected_behavior"],
                       "screening_flags_before_edit": issues, "changed": changed,
                       "language": None, "clinical": None, "reviewer": None, "row_sha256": sha256(
                           json.dumps(row["messages"], ensure_ascii=False, sort_keys=True).encode()
                       ).hexdigest()}
            independent.append(payload)
        target = destination / path.name
        if split == "train":
            _write(target, records)
        else:
            target.write_bytes(raw)
    validate_release(destination)
    _write(destination / "independent_review.jsonl", independent)
    return dict(counts)


def environment_fixture():
    tasks = (
        ("책갈피를 끼운 쪽을 잊었어요.", "읽은 장의 제목이나 마지막으로 기억나는 장면부터 찾아보세요."),
        ("노란 종이와 파란 종이를 나눌래요.", "색마다 종이 한 묶음을 만들고 이름을 붙여 보세요."),
        ("연필을 넣은 상자에 이름을 붙여 줘요.", "상자에 ‘연필’이라고 표시하면 찾기 쉬워요."),
        ("연습 문장을 두 줄로 쓰고 싶어요.", "첫 줄은 인사로 시작하고, 두 번째 줄에 하려는 일을 적어 보세요."),
        ("창문 옆 화분 그림에 제목을 붙여요.", "‘창가의 작은 화분’은 어떠세요?"),
        ("책상 위 메모를 날짜별로 정리할래요.", "날짜가 있는 것부터 순서대로 놓고, 날짜 없는 메모는 따로 모아 보세요."),
        ("두 개의 빈 봉투를 구분하고 싶어요.", "한 봉투에는 ‘보낼 것’, 다른 봉투에는 ‘보관할 것’이라고 적어 보세요."),
        ("동화 제목을 가나다순으로 놓을래요.", "제목의 첫 글자부터 비교하고 같으면 다음 글자를 보세요."),
        ("종이접기 순서를 자꾸 잊어요.", "한 단계씩 작은 그림을 그려 번호를 붙여 보세요."),
        ("수첩에서 새 목록을 만들고 싶어요.", "빈 쪽 맨 위에 목록 제목을 적고, 항목마다 새 줄을 써 보세요."),
        ("그림에서 구름만 세고 싶어요.", "그림 왼쪽부터 오른쪽으로 보면서 구름마다 작은 표시를 해 보세요."),
        ("붓과 크레용을 따로 넣을까요?", "두 칸을 마련해서 하나는 붓, 다른 하나는 크레용으로 표시해 보세요."),
        ("종이 별을 크기별로 나누고 싶어요.", "작은 별과 큰 별을 각각 놓을 자리를 먼저 정해 보세요."),
        ("달력에서 토요일을 빨리 찾고 싶어요.", "요일 머리글에서 ‘토’를 찾은 뒤 그 아래 날짜를 보세요."),
        ("작은 화이트보드 글씨가 잘 안 보여요.", "글자 사이를 띄우고 제목을 다른 줄에 큰 글씨로 적어 보세요."),
        ("사진 대신 그림으로 풍경을 남길래요.", "먼 곳의 윤곽부터 그리고 가까운 물건을 나중에 덧그려 보세요."),
        ("퍼즐 조각을 어디서부터 놓을까요?", "모서리 조각부터 모으고 가장자리 조각을 따로 놓아 보세요."),
        ("빨간 끈과 초록 끈을 묶어 두고 싶어요.", "같은 색끼리 느슨하게 묶고 색 이름을 적은 쪽지를 붙여 보세요."),
        ("빈 칸을 남겨 둔 표를 만들고 싶어요.", "맨 위에 열 이름을 적고 아래 줄은 나중에 채울 수 있게 비워 두세요."),
        ("작은 전시 안내문을 한 문장으로 만들어요.", "‘종이로 만든 작은 작품을 천천히 둘러보세요.’라고 적어 보세요."),
    )
    return [{"messages": [{"role": "user", "content": question},
                          {"role": "assistant", "content": answer}]} for question, answer in tasks]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--fixture", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare_review(args.source, args.destination), indent=2))
    with args.fixture.open("x", encoding="utf-8") as handle:
        for row in environment_fixture():
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

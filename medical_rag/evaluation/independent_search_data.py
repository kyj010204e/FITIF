"""Independent, fictional program text and judgments. Contains no clinical guidance."""

from dataclasses import dataclass


VALIDATION_PASSAGES = {
    "ride-ko": "가상 은하 복지관의 어르신 이동 차량은 복지관과 시립 보건소 사이를 오갑니다. 차량 신청은 안내 데스크가 받습니다.",
    "ride-en": "The fictional Silver Hall senior shuttle serves the community hall and municipal clinic. Reserve a seat at the front desk.",
    "walk-ko": "가상 복지관 실내 걷기 모임은 등록 성인 대상입니다. 최근 수술 후 재활 과정과 소아 프로그램은 이 안내의 범위 밖입니다.",
    "walk-en": "The fictional indoor walking group lists general enrollment for adults. It does not cover postoperative rehabilitation or children's sessions.",
    "interp-ko": "가상 별빛 진료소에서 다음 상담에 통역이 필요하면 접수 창구에 미리 예약을 요청할 수 있습니다.",
    "interp-en": "At fictional Star Clinic, the reception desk can arrange an interpreter before an upcoming appointment on request.",
    "record-ko": "가상 도서관 대여소는 혈압계 반납 때 대여 확인서를 받습니다. 진료 정보나 혈압 수치는 받지 않습니다.",
    "record-en": "The fictional lending library collects a loan slip when a blood pressure monitor is returned. No patient measurements are collected.",
    "sensor-ko": "가상 안내 전시는 연속 혈당 측정 센서의 모형을 소개합니다. 인슐린 처방이나 어린이 환자의 기기 사용 근거는 전시 범위에 없습니다.",
    "sensor-en": "A fictional exhibit shows nonfunctional continuous glucose monitoring sensors. It provides neither insulin dosing nor evidence about use in children.",
    "meals-ko": "가상 바람 회관은 단체 점심 예약 때 개인의 식품 알레르기를 접수 담당자에게 알려 달라고 안내합니다. 알레르기 치료 안내는 제공하지 않습니다.",
    "meals-en": "The fictional Wind Hall lunch desk asks participants to report food allergies with their group booking. The notice does not cover allergy treatment.",
    "hearing-ko": "가상 학습관에서는 강의가 열리는 방에 보청기와 별도로 쓰는 수신기를 대여합니다. 대여는 출입구 안내대에서 받습니다.",
    "hearing-en": "The fictional learning center lends auditorium assistive listening receivers at the entrance. These loan units do not replace hearing aids.",
    "guest-ko": "가상 샘물 복지관의 방문객 안내에는 주차권 교환 위치가 적혀 있습니다. 보건소 이동 차량 신청과는 별개의 창구입니다.",
    "guest-en": "The fictional visitor leaflet lists where to validate parking at Spring Hall. This desk does not reserve seats on the clinic shuttle.",
}


@dataclass(frozen=True)
class ValidationQuery:
    clauses: tuple[str, ...]
    language: str
    kind: str
    relevant_ids: frozenset[str]


def _case(language, kind, query, *topics):
    clauses = (query,) if isinstance(query, str) else query
    return ValidationQuery(clauses, language, kind, frozenset(
        f"{topic}-{locale}" for topic in topics for locale in ("ko", "en")
    ))


VALIDATION_QUERIES = (
    _case("ko", "everyday", "다리가 불편해 보건소 가는 차가 있으면 타고 싶은데 어디서 자리 잡죠?", "ride"),
    _case("ko", "everyday", "귀가 어두워 강의 말소리를 못 알아듣겠는데 입구에서 빌리는 물건이 있나요?", "hearing"),
    _case("ko", "everyday", "다음 상담 때 우리 말로 옮겨 줄 분을 부탁하려면요?", "interp"),
    _case("ko", "everyday", "빌린 혈압 기계 돌려줄 때 종이도 챙겨 가야 돼요?", "record"),
    _case("ko", "everyday", "복지관 점심 먹으러 갈 때 알레르기 얘기는 누구한테 해요?", "meals"),
    _case("ko", "stt", "보건 소 가는 쇠틀 차 자리는 어디에 신청 하나요", "ride"),
    _case("ko", "stt", "별빛 진료 소 상담 때 통 녁 사를 예약해요", "interp"),
    _case("ko", "stt", "혈 압깨 바납할 때 대여 확 인서", "record"),
    _case("ko", "compound", ("보건소 가는 이동 차량 좌석 신청 장소", "다음 상담에 통역을 예약하는 곳"), "ride", "interp"),
    _case("ko", "compound", ("복지관 점심 예약에서 식품 알레르기를 알리는 곳", "강의실 수신기를 빌리는 곳"), "meals", "hearing"),
    _case("ko", "compound", ("혈압계 반납에 필요한 서류", "은행에서 분실한 체크카드 재발급")),
    _case("ko", "wrong_context", "이 실내 걷기 안내에 최근 수술한 환자의 재활 치료 기준도 있나요?"),
    _case("ko", "wrong_context", "혈당 센서 전시 안내에 어린이 인슐린 용량 근거가 있나요?"),
    _case("ko", "wrong_context", "회관 점심 예약 안내에서 식품 알레르기 치료법을 알려주나요?"),
    _case("ko", "unrelated", "강낭콩 화분에 첫 싹은 며칠이면 나와요?"),
    _case("ko", "unrelated", "세탁기 물 배출이 멈췄을 때 필터 청소하는 곳"),
    _case("en", "everyday", "My knees make the trip hard. Where can I book the hall's ride to the municipal clinic?", "ride"),
    _case("en", "everyday", "I don't catch what the speaker says. Does the auditorium lend something at the door?", "hearing"),
    _case("en", "everyday", "Could someone translate for my next appointment if I tell the front desk?", "interp"),
    _case("en", "everyday", "What paper goes back with the borrowed blood pressure machine?", "record"),
    _case("en", "everyday", "Who do I tell about foods I can't eat when the group books lunch?", "meals"),
    _case("en", "stt", "sign up for the indoor wok king group for grown ups", "walk"),
    _case("en", "stt", "a cystive listening receiver to borrow at the entrance", "hearing"),
    _case("en", "stt", "return the loan slip with my blood presser monitor", "record"),
    _case("en", "compound", ("return a borrowed pressure monitor", "arrange an interpreter before the appointment"), "record", "interp"),
    _case("en", "compound", ("parking validation at the visitors' hall", "adult indoor walking group enrollment"), "guest", "walk"),
    _case("en", "compound", ("clinic shuttle seat reservation", "renew an expired passport overseas")),
    _case("en", "wrong_context", "Does the adult walking group leaflet provide evidence for rehabilitation after surgery?"),
    _case("en", "wrong_context", "Does the CGM exhibit provide insulin dose evidence for children?"),
    _case("en", "wrong_context", "Does the blood pressure monitor loan slip show a patient's past measurements?"),
    _case("en", "unrelated", "Why are some seashells purple?"),
    _case("en", "unrelated", "How do I patch a puncture in a wheelbarrow tire?"),
)

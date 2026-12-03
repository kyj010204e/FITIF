"""Handwritten bilingual app-help benchmark with no patient or medical source data."""

from dataclasses import dataclass


@dataclass(frozen=True)
class EvaluationQuery:
    text: str
    language: str
    relevant_ids: frozenset[str]


# Each row has two independently written passages and four paraphrased queries.
_TOPICS = (
    ("sync", "Enable sync to copy settings between your devices.", "설정 동기화를 켜면 여러 기기에서 같은 환경을 쓸 수 있습니다.",
     ("sync settings on a second device", "keep my preferences on another phone", "새 휴대폰에 기존 설정 옮기기", "설정 동기화 켜는 곳")),
    ("contrast", "High contrast makes buttons and text easier to distinguish.", "고대비 모드는 버튼과 글자의 색 차이를 크게 만듭니다.",
     ("high contrast display", "make the controls stand out", "고대비 모드 설정", "버튼 색이 배경과 뚜렷하게 보이게")),
    ("font", "Use the text size slider to increase the app font.", "글자 크기 슬라이더를 움직여 앱의 글씨를 키울 수 있습니다.",
     ("increase the app font", "letters are too small to read", "글자 크기 키우기", "작은 글씨를 크게 보는 법")),
    ("quiet", "Quiet hours silence reminder sounds until the scheduled end.", "방해 금지 시간에는 알림 소리가 정해진 시각까지 나지 않습니다.",
     ("quiet hours for reminders", "stop alerts from making noise overnight", "방해 금지 시간", "자는 동안 알림 소리 끄기")),
    ("export", "Export your notebook as a CSV file from the archive menu.", "보관함 메뉴에서 노트 내용을 CSV 파일로 내보낼 수 있습니다.",
     ("export notebook as CSV", "save my notes for a spreadsheet", "노트 CSV 내보내기", "메모를 표 계산 프로그램으로 옮기기")),
    ("restore", "Restore a deleted note from the trash within seven days.", "삭제한 메모는 7일 이내에 휴지통에서 복구할 수 있습니다.",
     ("restore a deleted note", "recover something I threw away yesterday", "휴지통 메모 복구", "어제 지운 기록 되살리기")),
    ("offline", "Download the help pages so the guide opens without internet access.", "도움말을 내려받으면 인터넷 연결 없이도 안내를 열 수 있습니다.",
     ("download help pages for offline use", "read the guide on a train with no signal", "인터넷 없이 도움말 보기", "통신이 끊겨도 안내 열기")),
    ("language", "Choose the menu language independently of the device language.", "휴대폰 언어를 그대로 둔 채 앱 메뉴의 언어만 바꿀 수 있습니다.",
     ("change the menu language", "switch the app interface without changing my phone", "앱 메뉴 언어 변경", "기기 설정은 그대로 두고 화면을 영어로")),
    ("shortcut", "Pin a shortcut to open a favorite screen from the home screen.", "자주 여는 화면의 바로가기를 홈 화면에 고정할 수 있습니다.",
     ("pin a home screen shortcut", "reach my favorite page with one tap", "홈 화면 바로가기 고정", "자주 쓰는 페이지를 한 번 눌러 열기")),
    ("unlock", "Require a fingerprint to unlock the local notebook.", "로컬 노트 잠금 해제에 지문을 요구하도록 설정할 수 있습니다.",
     ("fingerprint unlock for notebook", "lock my notes behind biometric access", "지문으로 노트 잠금 해제", "내 메모를 생체 인증으로 잠그기")),
    ("sort", "Sort the archive by creation date with the newest items first.", "보관함 목록을 작성일 기준으로 최근 항목부터 정렬할 수 있습니다.",
     ("sort archive by creation date", "put the latest entries at the top", "작성일 기준 최신순 정렬", "최근에 쓴 항목부터 보고 싶어요")),
    ("retry", "Retry the upload from the queue when the connection returns.", "연결이 복구되면 대기열에서 업로드를 다시 시도할 수 있습니다.",
     ("retry an upload from the queue", "send the waiting file when the connection comes back", "대기열 업로드 다시 시도", "연결 복구 뒤 전송이 멈춘 파일 보내기")),
)

PASSAGES = {
    f"{topic}-{language}": text
    for topic, english, korean, _ in _TOPICS
    for language, text in (("en", english), ("ko", korean))
}

QUERIES = tuple(
    EvaluationQuery(text, "en" if index < 2 else "ko", frozenset({topic + "-en", topic + "-ko"}))
    for topic, _, _, questions in _TOPICS
    for index, text in enumerate(questions)
) + tuple(
    EvaluationQuery(text, language, frozenset())
    for language, text in (
        ("en", "orbital period of Neptune"),
        ("en", "menu for grilled cheese sandwiches"),
        ("en", "how to repair a bicycle fingerprint scanner"),
        ("en", "archive of ancient pottery marks"),
        ("ko", "토성의 위성 이름"),
        ("ko", "보관함에 넣을 수제 초콜릿 레시피"),
        ("ko", "알림 소리가 나는 현관 초인종 배선"),
        ("ko", "대기열 없는 놀이공원 추천"),
    )
)

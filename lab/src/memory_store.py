from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

# Preference cộng dồn được (không mâu thuẫn nhau); các field còn lại: giá trị mới thay giá trị cũ.
ADDITIVE_FIELDS = {"interests": ", ", "response_style": " | "}
MAX_ADDITIVE_ITEMS = 3

_SAFE_USER_ID = re.compile(r"[\w\-]+")


def estimate_tokens(text: str) -> int:
    """Ước lượng token ~ 4 ký tự / token; dùng chung cho mọi agent và benchmark."""

    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + 3) // 4)


@dataclass
class UserProfileStore:
    """Mỗi user một file `root_dir/<user_id>/User.md`."""

    root_dir: Path

    def __post_init__(self) -> None:
        self.root_dir = Path(self.root_dir)

    def path_for(self, user_id: str) -> Path:
        user_id = str(user_id)
        if not _SAFE_USER_ID.fullmatch(user_id):
            raise ValueError(f"Unsafe user id: {user_id!r}")
        path = self.root_dir / user_id / "User.md"
        if not path.resolve().is_relative_to(self.root_dir.resolve()):
            raise ValueError(f"User path escapes profile root: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        with path.open(encoding="utf-8", newline="") as handle:
            return handle.read()

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # newline="": không đổi \n thành \r\n trên Windows, để file_size/memory growth giống mọi OS.
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        content = self.read_text(user_id)
        if not search_text or search_text not in content:
            return False
        self.write_text(user_id, content.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    def facts(self, user_id: str) -> dict[str, str]:
        return parse_profile(self.read_text(user_id))

    def upsert_facts(self, user_id: str, updates: dict[str, str]) -> bool:
        """Gộp fact mới vào User.md; chỉ ghi file khi nội dung thực sự đổi."""

        if not updates:
            return False
        current = self.facts(user_id)
        merged = merge_profile_updates(current, updates)
        if merged == current:
            return False
        self.write_text(user_id, render_profile(merged))
        return True


def render_profile(facts: dict[str, str]) -> str:
    lines = ["# User Profile", ""]
    for key, label in PROFILE_FIELDS.items():
        if facts.get(key):
            lines.append(f"- {key} ({label}): {facts[key]}")
    for key, value in facts.items():
        if key not in PROFILE_FIELDS and value:
            lines.append(f"- {key}: {value}")
    return "\n".join(lines) + "\n"


_PROFILE_LINE = re.compile(r"^- (\w+)(?: \([^)]*\))?: (.+)$")


def parse_profile(text: str) -> dict[str, str]:
    facts: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = _PROFILE_LINE.match(line.strip())
        if match:
            facts[match.group(1)] = match.group(2).strip()
    return facts


def merge_profile_updates(current: dict[str, str], updates: dict[str, str]) -> dict[str, str]:
    merged = dict(current)
    for key, value in updates.items():
        value = normalize_text(value)
        if not value:
            continue
        sep = ADDITIVE_FIELDS.get(key)
        if sep and merged.get(key):
            items = [x for x in merged[key].split(sep) if x]
            for new_item in value.split(sep):
                if new_item.casefold() not in (x.casefold() for x in items):
                    items.append(new_item)
            merged[key] = sep.join(items[-MAX_ADDITIVE_ITEMS:] if sep == " | " else items)
        else:
            merged[key] = value
    return merged


# --- Extraction -----------------------------------------------------------------------------

_CLAUSE_SPLIT = re.compile(r"\s*[,;:]\s*|\s+(?:nhưng|chứ|dù|song)\s+", re.IGNORECASE)
_NEGATION = re.compile(r"(?<!\w)(không|đừng|chẳng)(?!\w)", re.IGNORECASE)
_NOISE_MARKERS = ("đùa", "chỉ là", "đi họp", "ra họp", "bay ra")
_STALE_MARKERS = ("lúc đầu", "trước đó", "trước đây", "ví dụ cũ", "thông tin cũ", "từng")
_LOCATION_CUE = re.compile(r"(?<!\w)(ở|sống|nơi ở)(?!\w)", re.IGNORECASE)
_PROFESSION = re.compile(
    r"(?<!\w)([A-Za-z][\w\-]*\s+(?:engineer|developer|manager|scientist|designer|analyst|researcher))(?!\w)",
    re.IGNORECASE,
)
_NAME = re.compile(r"(?<!\w)tên (?:mình |tôi |em |của mình )?là ([^,.;!?]+)", re.IGNORECASE)
_DRINK = re.compile(r"đồ uống yêu thích (?:của mình |của tôi )?(?:là|vẫn là) ([^,.;!?]+)", re.IGNORECASE)
_FOOD = re.compile(r"món ăn yêu thích (?:của mình |của tôi )?(?:là|vẫn là) ([^,.;!?]+)", re.IGNORECASE)
_PET = re.compile(r"(?<!\w)nuôi\s+(?:một\s+)?(?:bé\s+|con\s+)?([^,.;!?]+)", re.IGNORECASE)
_STYLE_CUE = re.compile(r"trả lời|giải thích|style", re.IGNORECASE)
_STYLE_DESCRIPTOR = re.compile(r"ngắn|gọn|bullet", re.IGNORECASE)
_INTEREST_CUE = re.compile(r"(?<!\w)(thích|quan tâm)(?!\w)", re.IGNORECASE)
TECH_INTERESTS = (
    "AI ứng dụng", "AI agent", "Python", "MLOps", "RAG", "LLM", "memory architecture",
    "benchmark memory", "evaluation", "AI",
)


def _is_question(sentence: str) -> bool:
    return sentence.rstrip().endswith("?")


def _has_any(text: str, markers: tuple[str, ...]) -> bool:
    lowered = text.casefold()
    return any(marker in lowered for marker in markers)


_QUESTION_WORD = re.compile(r"(?<!\w)(gì|đâu|nào|sao|ai|bao nhiêu)(?!\w)", re.IGNORECASE)


def _clean_value(value: str, max_words: int = 6) -> str:
    """Rút gọn giá trị fact; trả "" nếu đó là từ để hỏi ("đồ uống yêu thích là gì.")."""

    value = re.split(r"\s+(?:và|nhé|nha|hiện|đang)(?:\s|$)", normalize_text(value), maxsplit=1)[0]
    value = " ".join(value.split()[:max_words]).strip()
    return "" if _QUESTION_WORD.search(value) else value


def _assertive_clauses(sentence: str) -> list[str]:
    """Mệnh đề khẳng định: bỏ mệnh đề phủ định, nhiễu và thông tin đã cũ."""

    return [
        clause
        for clause in _CLAUSE_SPLIT.split(sentence)
        if clause
        and not _NEGATION.search(clause)
        and not _has_any(clause, _NOISE_MARKERS)
        and not _has_any(clause, _STALE_MARKERS)
    ]


def _extract_location(clauses: list[str]) -> str | None:
    found = None
    for clause in clauses:
        if not _LOCATION_CUE.search(clause):
            continue
        locations = find_known_locations(clause)
        if not locations:
            continue
        lowered = clause.casefold()
        after_shift = [loc for loc, pos in locations if "sang" in lowered[:pos]]
        found = after_shift[-1] if after_shift else locations[0][0]
    return found


def _extract_profession(clauses: list[str]) -> str | None:
    found = None
    for clause in clauses:
        matches = _PROFESSION.findall(clause)
        if matches:
            found = matches[-1]
    return found


def _extract_style(sentence: str) -> str | None:
    clauses = [c for c in _CLAUSE_SPLIT.split(sentence) if c and not _NEGATION.search(c)]
    for index, clause in enumerate(clauses):
        if _STYLE_CUE.search(clause):
            style = ", ".join(clauses[index:]).rstrip(".! ")
            return style if _STYLE_DESCRIPTOR.search(style) else None
    return None


def _extract_interests(sentence: str) -> list[str]:
    if not _INTEREST_CUE.search(sentence) or _NEGATION.search(sentence):
        return []
    found: list[str] = []
    remaining = sentence
    for term in TECH_INTERESTS:
        pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)")
        if pattern.search(remaining):
            found.append(term)
            remaining = pattern.sub(" ", remaining)
    return found


def extract_profile_updates(message: str) -> dict[str, str]:
    """Tách fact ổn định từ tin nhắn user theo `PROFILE_FIELDS`.

    - Câu hỏi (kết thúc bằng `?`) không sinh fact.
    - Mệnh đề phủ định / nhiễu / thông tin cũ bị bỏ, nên "không còn ở Đà Nẵng, giờ ở Huế" chỉ giữ Huế.
    - Câu điều kiện ("Nếu ...") không được dùng để đổi tên, nơi ở, nghề.
    """

    updates: dict[str, str] = {}
    interests: list[str] = []
    styles: list[str] = []

    for sentence in split_sentences(message):
        if _is_question(sentence):
            continue
        conditional = sentence.casefold().startswith("nếu")
        clauses = _assertive_clauses(sentence)

        if not conditional:
            for clause in clauses:
                name = _NAME.search(clause)
                if name and _clean_value(name.group(1), max_words=4):
                    updates["name"] = _clean_value(name.group(1), max_words=4)
            location = _extract_location(clauses)
            if location:
                updates["location"] = location
            profession = _extract_profession(clauses)
            if profession:
                updates["profession"] = profession

        for key, pattern in (("favorite_drink", _DRINK), ("favorite_food", _FOOD), ("pet", _PET)):
            for clause in clauses:
                match = pattern.search(clause)
                if match and _clean_value(match.group(1)):
                    updates[key] = _clean_value(match.group(1))

        style = _extract_style(sentence)
        if style:
            styles.append(style)
        interests.extend(i for i in _extract_interests(sentence) if i not in interests)

    if styles:
        updates["response_style"] = " | ".join(styles)
    if interests:
        updates["interests"] = ", ".join(interests)
    return updates


# --- Offline answer (dùng chung cho Baseline và Advanced) -----------------------------------

_FIELD_QUESTION_CUES = {
    "name": re.compile(r"(?<!\w)(tên|là ai)(?!\w)", re.IGNORECASE),
    "location": re.compile(r"ở đâu|nơi ở|(?<!\w)(sống|còn ở|đang ở)(?!\w)", re.IGNORECASE),
    "profession": re.compile(r"nghề|làm gì|công việc", re.IGNORECASE),
    "response_style": re.compile(r"style|kiểu trả lời|cách trả lời", re.IGNORECASE),
    "interests": re.compile(r"quan tâm|là ai", re.IGNORECASE),
    "favorite_drink": re.compile(r"đồ uống|(?<!\w)uống(?!\w)", re.IGNORECASE),
    "favorite_food": re.compile(r"món ăn|(?<!\w)ăn gì(?!\w)", re.IGNORECASE),
    "pet": re.compile(r"(?<!\w)nuôi(?!\w)|thú cưng", re.IGNORECASE),
}
_RECALL_REQUEST = re.compile(r"\?|nhắc lại|tóm tắt|là gì|(?<!\w)gì(?!\w)", re.IGNORECASE)


def asked_fields(message: str) -> list[str]:
    """Các field mà một câu hỏi / yêu cầu nhắc lại đang hỏi tới (rỗng nếu không phải câu hỏi)."""

    text = normalize_text(message)
    if not _RECALL_REQUEST.search(text):
        return []
    return [key for key, cue in _FIELD_QUESTION_CUES.items() if cue.search(text)]


def answer_from_facts(message: str, facts: dict[str, str]) -> str:
    """Câu trả lời xác định từ fact đang có; không lặp lại nội dung câu hỏi của user."""

    fields = asked_fields(message)
    if not fields:
        return "Mình đã ghi nhận. Bạn cần mình hỗ trợ gì tiếp?"
    known = [f"- {PROFILE_FIELDS[k]}: {facts[k]}" for k in fields if facts.get(k)]
    missing = [PROFILE_FIELDS[k].lower() for k in fields if not facts.get(k)]
    lines = ["Theo những gì mình nhớ:"] + known if known else []
    if missing:
        lines.append("Mình chưa có thông tin về: " + ", ".join(missing) + ".")
    return "\n".join(lines)


# --- Compact memory -------------------------------------------------------------------------

_NOTE_CHARS = 80


def _note_for(message: dict[str, str]) -> str:
    text = normalize_text(message.get("content", ""))
    if len(text) > _NOTE_CHARS:
        text = text[:_NOTE_CHARS].rstrip() + "…"
    return f"{message.get('role', 'user')}: {text}"


def _facts_from_messages(messages: list[dict[str, str]], facts: dict[str, str] | None = None) -> dict[str, str]:
    merged = dict(facts or {})
    for message in messages:
        if message.get("role") == "user":
            merged = merge_profile_updates(merged, extract_profile_updates(message.get("content", "")))
    return merged


def _render_summary(facts: dict[str, str], notes: list[str]) -> str:
    parts = []
    if facts:
        parts.append("Facts: " + "; ".join(f"{k}={v}" for k, v in facts.items()))
    if notes:
        parts.append("Earlier: " + " / ".join(notes))
    return "\n".join(parts)


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Tóm tắt heuristic: fact ổn định trích được + vài ghi chú cắt ngắn của các lượt gần nhất."""

    notes = [_note_for(m) for m in messages][-max_items:]
    return _render_summary(_facts_from_messages(messages), notes)


@dataclass
class CompactMemoryManager:
    """Giữ nguyên `keep_messages` lượt gần nhất; khi vượt ngưỡng, nén phần cũ vào summary."""

    threshold_tokens: int
    keep_messages: int
    max_notes: int = 6
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def _thread(self, thread_id: str) -> dict[str, object]:
        return self.state.setdefault(
            thread_id, {"messages": [], "summary": "", "compactions": 0, "facts": {}, "notes": []}
        )

    def _context_tokens(self, thread: dict[str, object]) -> int:
        return estimate_tokens(thread["summary"]) + sum(
            estimate_tokens(m["content"]) for m in thread["messages"]
        )

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self._thread(thread_id)
        thread["messages"].append({"role": role, "content": content})
        keep = max(0, self.keep_messages)
        if self._context_tokens(thread) > self.threshold_tokens and len(thread["messages"]) > keep:
            self._compact(thread, keep)

    def _compact(self, thread: dict[str, object], keep: int) -> None:
        messages = thread["messages"]
        cut = len(messages) - keep
        older, recent = messages[:cut], messages[cut:]
        thread["facts"] = _facts_from_messages(older, thread["facts"])
        thread["notes"] = (thread["notes"] + [_note_for(m) for m in older])[-self.max_notes:]
        thread["summary"] = _render_summary(thread["facts"], thread["notes"])
        thread["messages"] = recent
        thread["compactions"] += 1

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if thread is None:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": [dict(m) for m in thread["messages"]],
            "summary": thread["summary"],
            "compactions": thread["compactions"],
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0

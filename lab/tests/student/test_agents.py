from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

import pytest

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore, estimate_tokens, extract_profile_updates


def make_config(tmp_path: Path):
    config = load_config(tmp_path)
    return replace(
        config,
        state_dir=tmp_path / "state",
        compact_threshold_tokens=120,
        compact_keep_messages=2,
    )


def norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def ask(agent, user_id: str, thread_id: str, message: str) -> str:
    return norm(agent.reply(user_id, thread_id, message)["response"])


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    store = UserProfileStore(make_config(tmp_path).state_dir / "profiles")
    assert store.read_text("minh") == ""
    assert store.file_size("minh") == 0

    path = store.write_text("minh", "- location: Hải Phòng\n- location_note: Hải Phòng")
    assert path.exists() and path.name == "User.md"
    assert store.edit_text("minh", "Hải Phòng", "Cần Thơ") is True
    # Chỉ thay lần xuất hiện đầu tiên.
    assert store.read_text("minh") == "- location: Cần Thơ\n- location_note: Hải Phòng"
    assert store.edit_text("minh", "Vũng Tàu", "x") is False
    assert store.file_size("minh") == len(store.read_text("minh").encode("utf-8"))

    # Fact có cấu trúc: correction thay giá trị cũ, user khác không bị ảnh hưởng.
    store.upsert_facts("minh", {"profession": "data scientist"})
    store.upsert_facts("minh", {"profession": "ML engineer"})
    store.upsert_facts("other", {"profession": "designer"})
    assert store.facts("minh")["profession"] == "ML engineer"
    assert "data scientist" not in store.read_text("minh")
    assert store.facts("other") == {"profession": "designer"}

    with pytest.raises(ValueError):
        store.path_for("../escape")


def test_compact_trigger(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    manager = CompactMemoryManager(config.compact_threshold_tokens, config.compact_keep_messages)
    manager.append("long", "user", "Mình tên là Thu Trang.")
    for index in range(12):
        manager.append("long", "user", f"Đoạn log pipeline số {index}. " * 15)
    manager.append("long", "user", "tin gần cuối")
    manager.append("long", "assistant", "tin cuối")

    ctx = manager.context("long")
    assert manager.compaction_count("long") >= 2
    assert ctx["compactions"] == manager.compaction_count("long")
    assert ctx["messages"] == [
        {"role": "user", "content": "tin gần cuối"},
        {"role": "assistant", "content": "tin cuối"},
    ]
    # Fact từ đầu thread phải sống sót qua nhiều lần nén, summary phải ngắn hơn lịch sử bị thay.
    assert "thu trang" in norm(ctx["summary"])
    replaced = sum(estimate_tokens(f"Đoạn log pipeline số {i}. " * 15) for i in range(12))
    assert estimate_tokens(ctx["summary"]) < replaced
    assert manager.compaction_count("other") == 0 and manager.context("other")["messages"] == []


def test_cross_session_recall(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    # Ca ngoài dataset: tên, nơi ở, nghề khác dataset; có correction, nhiễu và câu hỏi.
    for agent in (baseline, advanced):
        agent.reply("trang", "learn", "Mình tên là Thu Trang. Mình đang sống ở Hải Phòng.")
        agent.reply("trang", "learn", "Mình làm data scientist.")
        agent.reply("trang", "learn", "Mình không còn ở Hải Phòng, giờ mình chuyển sang sống ở Cần Thơ.")
        agent.reply("trang", "learn", "Hà Nội chỉ là nơi đi họp, mình không sống ở đó.")
        agent.reply("trang", "learn", "Bạn thử nhớ lại xem đồ uống yêu thích của mình là gì.")
        agent.reply("trang", "learn", "Mình có sống ở Hải Phòng không?")

    question = "Mình tên gì, đang ở đâu và làm nghề gì?"
    assert "thu trang" not in ask(baseline, "trang", "fresh", question)
    assert "cần thơ" in ask(baseline, "trang", "learn", question)

    restarted = AdvancedAgent(config, force_offline=True)
    answer = ask(restarted, "trang", "fresh", question)
    assert "thu trang" in answer and "cần thơ" in answer and "data scientist" in answer
    assert "hải phòng" not in answer and "hà nội" not in answer
    # "là gì." không được biến thành fact "đồ uống = gì".
    assert "favorite_drink" not in restarted.profile_store.facts("trang")
    # User khác không thấy hồ sơ của Thu Trang.
    assert "thu trang" not in ask(restarted, "someone_else", "fresh", question)


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    advanced.reply("reader", "long", "Mình tên là Thu Trang.")
    baseline.reply("reader", "long", "Mình tên là Thu Trang.")
    for index in range(25):
        text = f"Bản tin kỹ thuật dài số {index} về hệ thống dữ liệu và vận hành. " * 8
        baseline.reply("reader", "long", text)
        advanced.reply("reader", "long", text)

    assert baseline.compaction_count("long") == 0
    assert advanced.compaction_count("long") > 0
    assert 0 < advanced.prompt_token_usage("long") < baseline.prompt_token_usage("long") / 2
    # Agent tokens (user + assistant) không phụ thuộc lịch sử nên phải xấp xỉ nhau; cái giảm là prompt load.
    assert abs(advanced.token_usage("long") - baseline.token_usage("long")) < baseline.token_usage("long") * 0.2
    # Nén không làm mất fact: vẫn trả lời được tên ngay trong thread dài.
    assert "thu trang" in ask(advanced, "reader", "long", "Mình tên gì?")

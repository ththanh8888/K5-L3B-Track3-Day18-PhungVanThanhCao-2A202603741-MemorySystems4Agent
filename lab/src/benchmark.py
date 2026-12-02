from __future__ import annotations

import json
import re
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from tabulate import tabulate

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import estimate_tokens

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


COLUMNS = (
    "Agent",
    "Agent tokens only",
    "Prompt tokens processed",
    "Cross-session recall",
    "Response quality",
    "Memory growth (bytes)",
    "Compactions",
)
CONCISE_TOKEN_LIMIT = 120


def load_conversations(path: Path) -> list[dict[str, Any]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _hits(answer: str, expected: list[str]) -> int:
    normalized = _norm(answer)
    return sum(1 for item in expected if _norm(item) in normalized)


def recall_points(answer: str, expected: list[str]) -> float:
    """Đủ mọi chuỗi kỳ vọng = 1, có một phần = 0.5, không có hoặc expected rỗng = 0."""

    if not expected:
        return 0
    hits = _hits(answer, expected)
    if hits == len(expected):
        return 1
    return 0.5 if hits else 0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Heuristic offline 0–5, KHÔNG phải đánh giá ngữ nghĩa của model thật.

    quality = 3 × (tỉ lệ chuỗi kỳ vọng xuất hiện)
            + 1 nếu câu trả lời ngắn gọn (≤ CONCISE_TOKEN_LIMIT token ước lượng)
            + 1 nếu trình bày dạng bullet (dataset yêu cầu "bullet ngắn")
    Câu trả lời rỗng = 0.
    """

    if not (answer or "").strip():
        return 0.0
    coverage = _hits(answer, expected) / len(expected) if expected else 0.0
    concise = 1.0 if estimate_tokens(answer) <= CONCISE_TOKEN_LIMIT else 0.0
    structured = 1.0 if re.search(r"^\s*[-•*]\s+", answer, re.MULTILINE) else 0.0
    return round(min(5.0, 3.0 * coverage + concise + structured), 3)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Nạp từng conversation vào thread huấn luyện riêng, hỏi recall ngay sau đó, mỗi câu một thread mới."""

    users = list(dict.fromkeys(conv["user_id"] for conv in conversations))
    size_before = {user: agent.memory_file_size(user) for user in users}
    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []

    for conv_index, conv in enumerate(conversations):
        user_id = conv["user_id"]
        train_thread = f"{agent_name}:{conv.get('id', conv_index)}:train"
        threads.append(train_thread)
        for turn in conv["turns"]:
            agent.reply(user_id, train_thread, turn)

        for q_index, item in enumerate(conv.get("recall_questions", [])):
            recall_thread = f"{agent_name}:{conv.get('id', conv_index)}:recall-{q_index}"
            threads.append(recall_thread)
            answer = agent.reply(user_id, recall_thread, item["question"])["response"]
            expected = item.get("expected_contains", [])
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=round(sum(recall_scores) / len(recall_scores), 3) if recall_scores else 0.0,
        response_quality=round(sum(quality_scores) / len(quality_scores), 3) if quality_scores else 0.0,
        memory_growth_bytes=sum(agent.memory_file_size(u) - size_before[u] for u in users),
        compactions=sum(agent.compaction_count(t) for t in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    table = [
        [
            row.agent_name,
            row.agent_tokens_only,
            row.prompt_tokens_processed,
            f"{row.recall_score:.3f}",
            f"{row.response_quality:.2f}",
            row.memory_growth_bytes,
            row.compactions,
        ]
        for row in rows
    ]
    return tabulate(table, headers=COLUMNS, tablefmt="github", disable_numparse=True)


def _dataset_stats(conversations: list[dict[str, Any]]) -> str:
    turns = sum(len(c["turns"]) for c in conversations)
    recalls = sum(len(c.get("recall_questions", [])) for c in conversations)
    return f"{len(conversations)} conversations, {turns} turns, {recalls} recall questions"


def run_suite(title: str, conversations: list[dict[str, Any]], config) -> list[BenchmarkRow]:
    rows = []
    for name, agent_cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
        with tempfile.TemporaryDirectory(prefix=f"day18-{title.lower()}-") as tmp:
            suite_config = replace(config, state_dir=Path(tmp))
            rows.append(run_agent_benchmark(name, agent_cls(suite_config, force_offline=True), conversations, suite_config))
    return rows


def main() -> None:
    """TODO CP4: run both benchmark suites.

    Required benchmark sections:
    - Standard benchmark from `lab/raw-data/conversations.json`
    - Long-context stress benchmark from `lab/raw-data/advanced_long_context.json`

    Compare:
    - Baseline
    - Advanced

    Keep the same output columns as listed in README.md:
    - Agent tokens only
    - Prompt tokens processed
    - Cross-session recall
    - Response quality
    - Memory growth (bytes)
    - Compactions
    """

    config = load_config(Path(__file__).resolve().parents[2])
    suites = (
        ("Standard", config.data_dir / "conversations.json"),
        ("Long-Context Stress", config.data_dir / "advanced_long_context.json"),
    )
    print(
        f"Offline mode | compact threshold={config.compact_threshold_tokens} tokens, "
        f"keep={config.compact_keep_messages} messages | estimator: ceil(chars/4)"
    )
    for title, path in suites:
        conversations = load_conversations(path)
        print(f"\n## {title} benchmark ({_dataset_stats(conversations)})\n")
        print(format_rows(run_suite(title, conversations, config)))


if __name__ == "__main__":
    main()

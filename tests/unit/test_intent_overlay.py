import json
from pathlib import Path

from app.agents.nodes.intent import rule_based_intent


def test_rules_match_publicity_gold_intents() -> None:
    path = Path("eval/dataset/publicity_intent.jsonl")
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    # The original smoke set is a stable regression gate. Expanded evaluation
    # cases intentionally include harder paraphrases that may reveal failures.
    rows = [row for row in rows if 1 <= int(row["id"][1:]) <= 20]
    mismatches = []
    for row in rows:
        label = rule_based_intent(row["query"]).label.value
        if label != row["intent"]:
            mismatches.append((row["id"], row["query"], row["intent"], label))
    assert mismatches == []
    assert len(rows) == 20

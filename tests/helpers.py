import copy
import json
import os
from datetime import datetime, timezone

from leadflow.adapters.notify.memory import RecordingNotifier
from leadflow.adapters.storage.memory import InMemoryRepository
from leadflow.core import FixedClock, RetryPolicy, WorkflowEngine, load_rules, parse_rules

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_PATH = os.path.join(ROOT, "config", "rules.json")
T0 = datetime(2026, 1, 5, 9, 0, 0, tzinfo=timezone.utc)


def rules(**overrides):
    with open(RULES_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    for k, v in overrides.items():
        data[k] = v
    return parse_rules(data)


def raw_rules():
    with open(RULES_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def make_engine(repo=None, notifier=None, rules_obj=None, clock=None, attempts=3):
    clock = clock or FixedClock(T0)
    engine = WorkflowEngine(repo or InMemoryRepository(), notifier or RecordingNotifier(),
                            rules_obj or load_rules(RULES_PATH), clock=clock,
                            retry_policy=RetryPolicy(attempts=attempts, base_delay_seconds=0),
                            sleep=lambda s: None)
    return engine, clock


def payload(base, **changes):
    p = copy.deepcopy(base)
    p.update(changes)
    return p

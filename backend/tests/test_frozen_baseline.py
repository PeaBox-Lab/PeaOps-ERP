"""Frozen-baseline guards: the 0001 snapshot stays a true v0.8.0 snapshot."""
import importlib.util
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FROZEN_PATH = BACKEND / "alembic" / "baseline_models_0001.py"
BASELINE_MIGRATION = BACKEND / "alembic" / "versions" / "20261116_0001_baseline.py"


def _load_frozen():
    spec = importlib.util.spec_from_file_location("baseline_models_0001", FROZEN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_frozen_baseline_is_v080_snapshot_subset_of_live():
    from app.domain import models as live

    frozen = _load_frozen()
    frozen_tables = set(frozen.Base.metadata.tables)
    live_tables = set(live.Base.metadata.tables)
    assert frozen_tables <= live_tables
    # v0.8.0 had 51 tables; the live schema has since grown (102 at freeze time).
    assert len(frozen_tables) == 51
    assert {"companies", "users", "invoices", "journal_entries"} <= frozen_tables


def test_frozen_baseline_uses_separate_metadata():
    from app.core.db import Base as live_base

    frozen = _load_frozen()
    assert frozen.Base.metadata is not live_base.metadata
    assert "companies" in frozen.Base.metadata.tables


def test_baseline_migration_uses_frozen_snapshot_not_live_models():
    text = BASELINE_MIGRATION.read_text(encoding="utf-8")
    assert "baseline_models_0001" in text
    assert "from app.domain import models" not in text
    assert FROZEN_PATH.exists()

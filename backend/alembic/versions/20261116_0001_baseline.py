"""PeaOps v0.8 production baseline schema.

Revision ID: 20261116_0001
Revises: None

Frozen 2026-12-13: this migration used to import the *live* models and
create_all() from them, so a fresh install's schema was whatever the code
happened to contain on upgrade day (later migrations were mostly guarded
no-ops on fresh DBs, masking migration bugs). It now creates the schema
from baseline_models_0001.py — a frozen snapshot of the v0.8.0 models —
and migrations _0002 onwards evolve it for real on fresh databases too.
Databases already past this revision are unaffected (already applied).
"""
import importlib.util
import sys
from pathlib import Path

from alembic import op

revision = '20261116_0001'
down_revision = None
branch_labels = None
depends_on = None


def _frozen_metadata():
    # Outside versions/ on purpose: alembic scans versions/*.py as revision
    # scripts and would load the snapshot under a synthetic module name.
    path = Path(__file__).parent.parent / 'baseline_models_0001.py'
    spec = importlib.util.spec_from_file_location('baseline_models_0001', path)
    module = importlib.util.module_from_spec(spec)
    # SQLAlchemy resolves Mapped annotations via sys.modules[cls.__module__].
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.Base.metadata


def upgrade():
    _frozen_metadata().create_all(bind=op.get_bind(), checkfirst=True)


def downgrade():
    _frozen_metadata().drop_all(bind=op.get_bind(), checkfirst=True)

"""Full-tree seed: Postgres for structured data, DATA_DIR/seed mirror for everything else."""

from app.seed.discover import classify, discover_seed_files
from app.seed.loaders import inspect_seed, load_all

__all__ = [
    "classify",
    "discover_seed_files",
    "inspect_seed",
    "load_all",
]

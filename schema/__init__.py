from pathlib import Path

SCHEMA_DIR = Path(__file__).resolve().parent
POSTGRES_SCHEMA = SCHEMA_DIR / "postgres.sql"
DRAFT_COLLABORATORS_SCHEMA = SCHEMA_DIR / "draft_collaborators.sql"
SEED_CARS = SCHEMA_DIR / "seed_cars.sql"

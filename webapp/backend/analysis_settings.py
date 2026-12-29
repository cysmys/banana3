"""Editable analysis instruction. Output rules stay in the shared message builder."""

from webapp.backend.database import Database
from webapp.backend.errors import ServiceError


def analysis_prompt(db: Database) -> str:
    from app.api.prompt_builder import DEFAULT_ANALYSIS_PROMPT

    with db.connection() as conn:
        row = conn.execute("SELECT template FROM analysis_prompt_settings WHERE id=1").fetchone()
    return row["template"] if row else DEFAULT_ANALYSIS_PROMPT


def save_analysis_prompt(db: Database, template: str) -> str:
    template = template.strip()
    if not template:
        raise ServiceError(422, "empty_prompt", "请填写智能分析提示词")
    with db.transaction() as conn:
        conn.execute("""INSERT INTO analysis_prompt_settings (id, template) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET template=excluded.template""", (template,))
    return template

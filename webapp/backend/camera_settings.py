"""Server-owned prompt for Web camera changes."""

from app.api.camera_prompt import DEFAULT_CAMERA_PROMPT, WEB_CAMERA_PROMPT
from webapp.backend.database import Database
from webapp.backend.errors import ServiceError


def camera_prompt(db: Database) -> str:
    with db.connection() as conn:
        row = conn.execute("SELECT template FROM camera_prompt_settings WHERE id=1").fetchone()
    if not row or row["template"] == DEFAULT_CAMERA_PROMPT:
        return WEB_CAMERA_PROMPT
    return row["template"]


def save_camera_prompt(db: Database, template: str) -> str:
    template = template.strip()
    if "{direction}" not in template or "{angle}" not in template:
        raise ServiceError(422, "camera_placeholders", "视角提示词必须保留 {direction} 和 {angle}。")
    with db.transaction() as conn:
        conn.execute("""INSERT INTO camera_prompt_settings (id, template) VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET template=excluded.template""", (template,))
    return template

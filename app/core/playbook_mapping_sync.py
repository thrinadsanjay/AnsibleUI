"""
Playbook classification sync helpers.

Option A behavior:
- Auto-create missing apps from ui_schema.yml metadata.
- Upsert server-scoped playbook mapping rows.
- Respect manual overrides created from UI.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import insert, select, update

from ..auth.models import App, SavedConnection, SessionLocal, playbook_apps, playbook_tags, playbook_mappings
from .settings_manager import settings_manager


def get_current_server_name() -> str:
    """Resolve current server scope name from UI settings."""
    ui_settings = settings_manager.get()

    if ui_settings.execution_mode == "remote":
        if ui_settings.remote_connection_id:
            with SessionLocal() as db:
                conn = db.query(SavedConnection).filter(SavedConnection.id == ui_settings.remote_connection_id).first()
                if conn and conn.name:
                    return conn.name
        host = (ui_settings.remote_host or "remote").strip() or "remote"
        port = ui_settings.remote_port or 22
        user = (ui_settings.remote_user or "ansible").strip() or "ansible"
        return f"{user}@{host}:{port}"

    return "local"


def _normalize_tags(tags: Any) -> List[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        items = [t.strip() for t in tags.split(",")]
    elif isinstance(tags, list):
        items = [str(t).strip() for t in tags]
    else:
        return []
    return sorted({t for t in items if t})


def sync_scanned_playbook_mappings(scanner: Any) -> Dict[str, int]:
    """
    Sync app/tag mapping from scanned playbook schema metadata.

    Expected scanner.playbooks[name] objects to expose:
    - name
    - schema_app_name (optional str)
    - schema_tags (optional list[str])
    """
    if scanner is None:
        return {"processed": 0, "created_apps": 0, "upserts": 0, "skipped_manual": 0, "legacy_backfilled": 0}

    server_name = get_current_server_name()
    created_apps = 0
    upserts = 0
    skipped_manual = 0
    processed = 0
    legacy_backfilled = 0

    with SessionLocal() as db:
        # One-time compatibility backfill: migrate legacy global mappings into current server scope.
        existing_count = db.execute(
            select(playbook_mappings.c.playbook_name).where(playbook_mappings.c.server_name == server_name)
        ).fetchall()
        if not existing_count:
            legacy_rows = db.execute(select(playbook_apps.c.playbook_name, playbook_apps.c.app_id)).fetchall()
            for playbook_name, app_id in legacy_rows:
                tags_rows = db.execute(
                    select(playbook_tags.c.tag).where(playbook_tags.c.playbook_name == playbook_name)
                ).fetchall()
                tags = sorted({str(r[0]).strip() for r in tags_rows if r[0] and str(r[0]).strip()})
                db.execute(
                    insert(playbook_mappings).values(
                        server_name=server_name,
                        playbook_name=playbook_name,
                        app_id=app_id,
                        tags=tags,
                        source='manual',
                        is_manual_override=True,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow(),
                    )
                )
                legacy_backfilled += 1
            if legacy_backfilled:
                db.commit()

        for playbook in scanner.playbooks.values():
            processed += 1
            playbook_name = str(getattr(playbook, "name", "") or "").strip()
            if not playbook_name:
                continue

            app_name = str(getattr(playbook, "schema_app_name", "") or "").strip()
            tags = _normalize_tags(getattr(playbook, "schema_tags", []))

            # Option A: only create/update from schema when app name is present.
            if not app_name:
                continue

            # Create app automatically if missing.
            app = db.query(App).filter(App.name == app_name).first()
            if app is None:
                app = App(
                    name=app_name,
                    display_name=app_name,
                    description="Auto-created from ui_schema.yml",
                    icon="bi-folder",
                    color="primary",
                    is_active=True,
                    created_by="schema-scan"
                )
                db.add(app)
                db.commit()
                db.refresh(app)
                created_apps += 1

            stmt = select(
                playbook_mappings.c.app_id,
                playbook_mappings.c.is_manual_override
            ).where(
                playbook_mappings.c.server_name == server_name,
                playbook_mappings.c.playbook_name == playbook_name
            )
            existing = db.execute(stmt).first()

            # Never overwrite a manual UI assignment during schema sync.
            if existing and existing[1]:
                skipped_manual += 1
                continue

            now = datetime.utcnow()
            if existing:
                db.execute(
                    update(playbook_mappings)
                    .where(
                        playbook_mappings.c.server_name == server_name,
                        playbook_mappings.c.playbook_name == playbook_name
                    )
                    .values(
                        app_id=app.id,
                        tags=tags,
                        source="schema",
                        updated_at=now
                    )
                )
            else:
                db.execute(
                    insert(playbook_mappings).values(
                        server_name=server_name,
                        playbook_name=playbook_name,
                        app_id=app.id,
                        tags=tags,
                        source="schema",
                        is_manual_override=False,
                        created_at=now,
                        updated_at=now
                    )
                )
            upserts += 1

        db.commit()

    return {
        "processed": processed,
        "created_apps": created_apps,
        "upserts": upserts,
        "skipped_manual": skipped_manual,
        "legacy_backfilled": legacy_backfilled,
        "server_name": server_name,
    }


def set_manual_playbook_mapping(server_name: str, playbook_name: str, app_id: int, tags: Optional[List[str]] = None) -> None:
    """Create or update one mapping row as a manual override."""
    normalized_tags = _normalize_tags(tags or [])
    now = datetime.utcnow()

    with SessionLocal() as db:
        existing = db.execute(
            select(playbook_mappings.c.playbook_name).where(
                playbook_mappings.c.server_name == server_name,
                playbook_mappings.c.playbook_name == playbook_name
            )
        ).first()

        if existing:
            db.execute(
                update(playbook_mappings)
                .where(
                    playbook_mappings.c.server_name == server_name,
                    playbook_mappings.c.playbook_name == playbook_name
                )
                .values(
                    app_id=app_id,
                    tags=normalized_tags,
                    source="manual",
                    is_manual_override=True,
                    updated_at=now,
                )
            )
        else:
            db.execute(
                insert(playbook_mappings).values(
                    server_name=server_name,
                    playbook_name=playbook_name,
                    app_id=app_id,
                    tags=normalized_tags,
                    source="manual",
                    is_manual_override=True,
                    created_at=now,
                    updated_at=now,
                )
            )

        db.commit()

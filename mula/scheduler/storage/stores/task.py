import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, exc, exists, func

from scheduler import models
from scheduler.storage import DBConn
from scheduler.storage.errors import StorageError, exception_handler
from scheduler.storage.filters import FilterRequest, apply_filter
from scheduler.storage.utils import retry

MAX_LIMIT = 500


class TaskStore:
    name: str = "task_store"

    def __init__(self, dbconn: DBConn) -> None:
        self.dbconn = dbconn

    @retry()
    @exception_handler
    def get_tasks(
        self,
        scheduler_id: str | None = None,
        organisation: str | None = None,
        task_type: str | None = None,
        status: str | None = None,
        min_created_at: datetime | None = None,
        max_created_at: datetime | None = None,
        filters: FilterRequest | None = None,
        offset: int = 0,
        limit: int = 100,
        max_pages: int = 6,
        allow_partial_count: bool = False,
    ) -> tuple[list[models.Task], int, bool]:
        offset = max(offset, 0)
        limit = min(max(limit, 0), MAX_LIMIT)
        is_partial_count = False

        with self.dbconn.session.begin() as session:
            query = session.query(models.TaskDB)

            if scheduler_id is not None:
                query = query.filter(models.TaskDB.scheduler_id == scheduler_id)

            if organisation is not None:
                query = query.filter(models.TaskDB.organisation == organisation)

            if task_type is not None:
                query = query.filter(models.TaskDB.type == task_type)

            if status is not None:
                query = query.filter(models.TaskDB.status == models.TaskStatus(status).name)

            if min_created_at is not None:
                query = query.filter(models.TaskDB.created_at >= min_created_at)

            if max_created_at is not None:
                query = query.filter(models.TaskDB.created_at <= max_created_at)

            if filters is not None:
                query = apply_filter(models.TaskDB, query, filters)

            try:
                # if limit == 0, we dont know the page size, and thus cannot perform a bounded query
                if limit == 0:
                    return [], query.count(), False

                if allow_partial_count:
                    max_pages = min(max(max_pages, 1), 20)
                    max_count = offset + (max_pages * limit) + 1

                    bounded_query = query.order_by(None).with_entities(models.TaskDB.id).limit(max_count)
                    count = session.query(func.count()).select_from(bounded_query.subquery()).scalar()
                    # When is_partial_count=True, count represents
                    # a lower bound sufficient for pagination UI generation,
                    # not the exact total number of matching records.
                    is_partial_count = count == max_count
                else:
                    count = query.count()
            except exc.ProgrammingError as e:
                raise StorageError(f"Could not produce count over query: {e}") from e

            try:
                tasks_orm = query.order_by(models.TaskDB.created_at.desc()).offset(offset).limit(limit).all()
            except exc.ProgrammingError as e:
                raise StorageError(f"Invalid filter: {e}") from e

            tasks = [models.Task.model_validate(task_orm) for task_orm in tasks_orm]
            return tasks, count, is_partial_count

    @retry()
    @exception_handler
    def get_task(self, task_id: str) -> models.Task | None:
        with self.dbconn.session.begin() as session:
            task_orm = session.query(models.TaskDB).filter(models.TaskDB.id == task_id).first()
            if task_orm is None:
                return None

            task = models.Task.model_validate(task_orm)

            return task

    @retry()
    @exception_handler
    def get_tasks_by_hash(self, task_hash: str, limit: int | None = None) -> list[models.Task] | None:
        with self.dbconn.session.begin() as session:
            query = session.query(models.TaskDB).filter(models.TaskDB.hash == task_hash)

            if limit is not None:
                query = query.limit(limit)

            tasks_orm = query.order_by(models.TaskDB.created_at.desc()).all()

            if tasks_orm is None:
                return None

            tasks = [models.Task.model_validate(task_orm) for task_orm in tasks_orm]

            return tasks

    @retry()
    @exception_handler
    def get_latest_task_by_hash(self, task_hash: str) -> models.Task | None:
        with self.dbconn.session.begin() as session:
            task_orm = (
                session.query(models.TaskDB)
                .filter(models.TaskDB.hash == task_hash)
                .order_by(models.TaskDB.created_at.desc())
                .first()
            )

            if task_orm is None:
                return None

            task = models.Task.model_validate(task_orm)

            return task

    @retry()
    @exception_handler
    def create_task(self, task: models.Task) -> models.Task | None:
        with self.dbconn.session.begin() as session:
            task_orm = models.TaskDB(**task.model_dump())
            session.add(task_orm)

            created_task = models.Task.model_validate(task_orm)

            return created_task

    @retry()
    @exception_handler
    def update_task(self, task_id: uuid.UUID, fields: dict[str, Any]) -> None:
        # Write only the given fields: writing back a previously read model
        # would also write values that changed concurrently, e.g. schedule_id
        # after its schedule was deleted (ON DELETE SET NULL), violating the
        # foreign key.
        fields = {k: v for k, v in fields.items() if k != "id"}
        if not fields:
            return

        with self.dbconn.session.begin() as session:
            stmt = session.query(models.TaskDB).filter(models.TaskDB.id == task_id)
            schedule_id = fields.get("schedule_id")
            if schedule_id is not None:
                # If the schedule was deleted after the caller resolved it,
                # skip the write instead of inserting a dangling reference.
                stmt = stmt.filter(exists().where(models.ScheduleDB.id == schedule_id))
            stmt.update(fields)

    @retry()
    @exception_handler
    def cancel_tasks(self, scheduler_id: str, task_ids: list[str]) -> None:
        with self.dbconn.session.begin() as session:
            session.query(models.TaskDB).filter(
                models.TaskDB.scheduler_id == scheduler_id, models.TaskDB.id.in_(task_ids)
            ).update({"status": models.TaskStatus.CANCELLED.name})

    @retry()
    @exception_handler
    def cancel_tasks_by_hash(self, task_hash: str) -> None:
        """Cancel all pending tasks for the given task hash in a single
        update (#5667). A task hash is unique per (input ooi, boefje,
        organisation), so this cannot cross organisations."""
        with self.dbconn.session.begin() as session:
            session.query(models.TaskDB).filter(
                models.TaskDB.hash == task_hash,
                models.TaskDB.status.in_([models.TaskStatus.PENDING, models.TaskStatus.QUEUED]),
            ).update({"status": models.TaskStatus.CANCELLED.name}, synchronize_session=False)

    @retry()
    @exception_handler
    def get_status_count_per_hour(
        self, scheduler_id: str | None = None, organisation_ids: list[str] | None = None
    ) -> dict[str, dict[str, int]] | None:
        with self.dbconn.session.begin() as session:
            query = (
                session.query(
                    func.DATE_TRUNC("hour", models.TaskDB.modified_at).label("hour"),
                    models.TaskDB.status,
                    func.count().label("count"),
                )
                .filter(models.TaskDB.modified_at >= datetime.now(UTC) - timedelta(hours=24))
                .group_by("hour", models.TaskDB.status)
                .order_by(desc("hour"), models.TaskDB.status)
            )

            if scheduler_id is not None:
                query = query.filter(models.TaskDB.scheduler_id == scheduler_id)

            if organisation_ids is not None:
                query = query.filter(models.TaskDB.organisation.in_(organisation_ids))

            results = query.all()

            # We rely on the dict insertion order
            response: dict[str, dict[str, int]] = {}
            for row in results:
                date, status, task_count = row
                response.setdefault(date.isoformat(), {k.value: 0 for k in models.TaskStatus}).update(
                    {status.value: task_count}
                )
                response[date.isoformat()].update({"total": response[date.isoformat()].get("total", 0) + task_count})

            return response

    @retry()
    @exception_handler
    def get_status_counts(
        self, scheduler_id: str | None = None, organisation_ids: list[str] | None = None
    ) -> dict[str, int] | None:
        with self.dbconn.session.begin() as session:
            query = (
                session.query(models.TaskDB.status, func.count(models.TaskDB.id).label("count"))
                .group_by(models.TaskDB.status)
                .order_by(models.TaskDB.status)
            )

            if scheduler_id is not None:
                query = query.filter(models.TaskDB.scheduler_id == scheduler_id)

            if organisation_ids is not None:
                query = query.filter(models.TaskDB.organisation.in_(organisation_ids))

            results = query.all()

            response = {k.value: 0 for k in models.TaskStatus}
            for row in results:
                status, task_count = row
                response[status.value] = task_count

            return response

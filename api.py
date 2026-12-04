import re
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path as PathParam, Query, Response
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field, ValidationInfo, field_validator

from tasks import PRIORITIES, PRIORITY_NAMES, connect

Operation = Literal["text_stats", "word_search", "sha256"]
Priority = Literal["low", "normal", "high"]
Status = Literal["queued", "running", "succeeded", "expired", "failed"]

app = FastAPI(title="Планировщик задач")
TASK_FIELDS = """
    t.id, t.operation, t.priority, t.deadline_at, t.created_at,
    t.status, t.result, t.finished_at, t.failure_reason,
    (SELECT count(*) FROM task_attempts WHERE task_id = t.id) AS attempt_count
"""


class TaskInput(BaseModel):
    operation: Operation
    priority: Priority
    input_text: str = Field(min_length=1, max_length=100_000)
    search_word: str | None = Field(default=None, max_length=100, validate_default=True)
    deadline_at: AwareDatetime

    @field_validator("input_text")
    @classmethod
    def validate_text(cls, text):
        if not text.strip() or "\x00" in text:
            raise ValueError("Введите непустой текст без нулевых символов")
        return text

    @field_validator("deadline_at", mode="before")
    @classmethod
    def validate_deadline_format(cls, value):
        if not isinstance(value, str):
            raise ValueError("Укажите дату и время с часовым поясом")
        return value

    @field_validator("search_word")
    @classmethod
    def validate_search(cls, word, info: ValidationInfo):
        operation = info.data.get("operation")
        if operation == "word_search":
            if not word or not re.fullmatch(r"\w+", word.strip()):
                raise ValueError("Укажите одно слово для поиска")
            return word.strip()
        if operation is not None and word is not None:
            raise ValueError("Поле поиска доступно только для операции поиска")
        return word


def serialize_task(task):
    task["priority"] = PRIORITY_NAMES[task["priority"]]
    return task


@app.post("/api/tasks", status_code=201)
def create_task(data: TaskInput, response: Response):
    with connect() as connection:
        task = connection.execute(
            """
            WITH timestamp AS (SELECT clock_timestamp() AS now)
            INSERT INTO tasks AS t (operation, input_text, search_word, priority, deadline_at, created_at)
            SELECT %s, %s, %s, %s, %s, now FROM timestamp WHERE %s > now
            RETURNING
            """ + TASK_FIELDS,
            (data.operation, data.input_text, data.search_word, PRIORITIES[data.priority],
             data.deadline_at, data.deadline_at),
        ).fetchone()
        if task is None:
            raise HTTPException(422, detail=[{
                "loc": ["body", "deadline_at"], "msg": "Укажите дедлайн в будущем",
            }])
    response.headers["Location"] = f"/api/tasks/{task['id']}"
    return serialize_task(task) | {"attempts": []}


@app.get("/api/tasks")
def list_tasks(
    status: Status | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
):
    with connect() as connection:
        tasks = connection.execute(
            "SELECT " + TASK_FIELDS + """
            FROM tasks AS t
            WHERE (%s::text IS NULL OR t.status = %s)
            ORDER BY t.created_at DESC, t.id DESC
            LIMIT %s OFFSET %s
            """,
            (status, status, limit, offset),
        ).fetchall()
    return {"items": [serialize_task(task) for task in tasks], "limit": limit, "offset": offset}


@app.get("/api/tasks/{task_id}")
def get_task(task_id: Annotated[int, PathParam(ge=1, le=2**63 - 1)]):
    with connect() as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        task = connection.execute(
            "SELECT " + TASK_FIELDS + " FROM tasks AS t WHERE t.id = %s", (task_id,)
        ).fetchone()
        if task is None:
            raise HTTPException(404, detail="Задача не найдена")
        attempts = connection.execute(
            """
            SELECT attempt_no, worker_id, started_at, finished_at, outcome
            FROM task_attempts WHERE task_id = %s ORDER BY attempt_no
            """,
            (task_id,),
        ).fetchall()
    return serialize_task(task) | {"attempts": attempts}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="web")
